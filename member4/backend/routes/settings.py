"""保存本地 AI 设置，并按用户请求检查模型服务连通性。"""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    DefaultHttpxClient,
    OpenAI,
    OpenAIError,
)
from pydantic import BaseModel, SecretStr, ValidationError, field_validator


class AISettings(BaseModel):
    enabled: bool = False
    base_url: str = "https://api.openai.com/v1"
    model: str = ""
    api_key: SecretStr | None = None

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parts = urlsplit(value)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or "?" in value
            or "#" in value
            or "\\" in value
            or any(character.isspace() or ord(character) < 32 for character in value)
        ):
            raise ValueError("Base URL 须为有效的 HTTP 或 HTTPS API 地址。")
        # 读取 port 会拒绝非数字或超出端口范围的值。
        _ = parts.port
        return value

    @field_validator("model")
    @classmethod
    def normalize_model(cls, value: str) -> str:
        return value.strip()

    @field_validator("api_key")
    @classmethod
    def normalize_key(cls, value: SecretStr | None) -> SecretStr | None:
        key = value.get_secret_value().strip() if value is not None else ""
        return SecretStr(key) if key else None


class PublicAISettings(BaseModel):
    enabled: bool
    base_url: str
    model: str
    has_api_key: bool


class ConnectionResult(BaseModel):
    ok: bool
    message: str


class IncompleteAISettings(ValueError):
    """外部 AI 已开启，但缺少模型或凭据。"""


class AISettingsFileError(ValueError):
    """已保存的配置文件无法读取。"""


class AISettingsRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError as error:
                details = [
                    {field: item[field] for field in ("loc", "msg", "type")}
                    for item in error.errors()
                ]
                raise HTTPException(status_code=422, detail=details) from error
            except AISettingsFileError as error:
                raise HTTPException(status_code=409, detail=str(error)) from error

        return handle


class AISettingsStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = RLock()

    def read(self) -> AISettings:
        with self._lock:
            try:
                content = self.path.read_text(encoding="utf-8")
                return AISettings.model_validate_json(content)
            except FileNotFoundError:
                return AISettings()
            except (OSError, UnicodeError, ValidationError) as error:
                raise AISettingsFileError("无法读取 AI 配置文件，请检查 .stagecoach/ai-settings.json。") from error

    def write(self, settings: AISettings) -> AISettings:
        with self._lock:
            current = self.read()
            if "api_key" not in settings.model_fields_set and settings.base_url == current.base_url:
                settings = settings.model_copy(update={"api_key": current.api_key})
            if settings.enabled and (not settings.model or settings.api_key is None):
                raise IncompleteAISettings("启用 AI 增强前，请填写 Model 和 API Key。")

            payload = settings.model_dump(mode="json", exclude={"api_key"})
            payload["api_key"] = settings.api_key.get_secret_value() if settings.api_key else None
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = None
            try:
                with NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=self.path.parent, prefix="ai-settings-", delete=False,
                ) as temporary:
                    temporary_path = Path(temporary.name)
                    json.dump(payload, temporary, ensure_ascii=False, indent=2)
                    temporary.write("\n")
                temporary_path.replace(self.path)
            finally:
                if temporary_path is not None:
                    temporary_path.unlink(missing_ok=True)
            return settings


def _public_settings(settings: AISettings) -> PublicAISettings:
    return PublicAISettings(
        enabled=settings.enabled,
        base_url=settings.base_url,
        model=settings.model,
        has_api_key=settings.api_key is not None,
    )


def _model_list_contains(client: OpenAI, model_name: str) -> bool:
    try:
        models = getattr(client.models.list(), "data", None)
    except APIStatusError as error:
        if error.status_code in {401, 403}:
            raise
        return False
    except (OpenAIError, json.JSONDecodeError):
        return False
    return isinstance(models, list) and any(getattr(model, "id", None) == model_name for model in models)


def _probe_chat(client: OpenAI, model: str):
    messages = [{"role": "user", "content": "Reply with OK only."}]
    try:
        return client.chat.completions.create(model=model, messages=messages, max_completion_tokens=16)
    except APIStatusError as error:
        details = f"{getattr(error, 'param', '')} {error}".lower()
        if error.status_code not in {400, 422} or not any(
            parameter in details for parameter in ("max_completion_tokens", "max_tokens")
        ):
            raise
        return client.chat.completions.create(model=model, messages=messages, max_tokens=16)


def check_ai_connection(settings: AISettings) -> ConnectionResult:
    """优先检查模型列表，兼容未实现列表接口的模型服务。"""
    if not settings.model or settings.api_key is None:
        return ConnectionResult(ok=False, message="请先保存 Model 和 API Key。")

    try:
        with DefaultHttpxClient(follow_redirects=False, timeout=12.0) as http_client:
            with OpenAI(
                base_url=settings.base_url,
                api_key=settings.api_key.get_secret_value(),
                http_client=http_client,
                timeout=12.0,
                max_retries=0,
            ) as client:
                if _model_list_contains(client, settings.model):
                    return ConnectionResult(ok=True, message="模型服务连接成功，已在列表中找到配置的 Model。")
                response = _probe_chat(client, settings.model)
                if getattr(response, "choices", None):
                    return ConnectionResult(ok=True, message="模型列表不可用或未列出该模型，已通过最小对话请求验证。")
                return ConnectionResult(ok=False, message="模型服务未返回可用的对话响应。")
    except APITimeoutError:
        return ConnectionResult(ok=False, message="模型服务请求超时。")
    except APIConnectionError:
        return ConnectionResult(ok=False, message="无法连接模型服务，请检查网络和 Base URL。")
    except APIStatusError as error:
        if error.status_code in {401, 403}:
            return ConnectionResult(ok=False, message="模型服务拒绝了凭据，请检查 API Key 和访问权限。")
        return ConnectionResult(ok=False, message=f"模型服务返回 HTTP {error.status_code}。")
    except (OpenAIError, json.JSONDecodeError):
        return ConnectionResult(ok=False, message="模型服务响应格式不兼容。")



def create_settings_router(store: AISettingsStore) -> APIRouter:
    router = APIRouter(prefix="/api/settings/ai", tags=["AI 设置"], route_class=AISettingsRoute)

    @router.get("", summary="读取 AI 设置")
    def get_ai_settings(response: Response) -> PublicAISettings:
        response.headers["Cache-Control"] = "no-store"
        return _public_settings(store.read())

    @router.put("", summary="保存 AI 设置")
    def save_ai_settings(settings: AISettings, response: Response) -> PublicAISettings:
        try:
            saved = store.write(settings)
        except IncompleteAISettings as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        response.headers["Cache-Control"] = "no-store"
        return _public_settings(saved)

    @router.post("/test", summary="测试已保存的模型服务")
    def test_ai_connection() -> ConnectionResult:
        return check_ai_connection(store.read())

    return router


_SETTINGS_PATH = Path(__file__).resolve().parents[2] / ".stagecoach" / "ai-settings.json"
settings_store = AISettingsStore(_SETTINGS_PATH)
router = create_settings_router(settings_store)
