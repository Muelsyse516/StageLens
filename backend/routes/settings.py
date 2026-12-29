import logging
from threading import RLock

from fastapi import APIRouter, HTTPException

from backend.schemas import DATA, Settings
from core.scoring.advisor import OpenAIAdvisor

router = APIRouter(prefix="/api/settings/ai")
file = DATA / "ai_settings.json"
lock = RLock()


def read():
    with lock:
        return (
            Settings.model_validate_json(file.read_bytes())
            if file.exists()
            else Settings()
        )


@router.get("")
def get():
    s = read()
    return dict(
        **s.model_dump(exclude={"api_key"}), has_key=bool(s.api_key.get_secret_value())
    )


@router.post("")
def save(s: Settings):
    with lock:
        if "api_key" not in s.model_fields_set and s.base_url == read().base_url:
            s.api_key = read().api_key
        key = s.api_key.get_secret_value()
        if s.enabled and not key:
            raise HTTPException(422, "请填写 API Key")
        DATA.mkdir(exist_ok=True)
        tmp = file.with_suffix(".tmp")
        import json

        tmp.write_text(
            json.dumps(
                dict(**s.model_dump(mode="json", exclude={"api_key"}), api_key=key)
            ),
            encoding="utf8",
        )
        tmp.replace(file)
        return get()


@router.post("/test")
def test(s: Settings):
    try:
        if not s.api_key.get_secret_value():
            raise ValueError
        OpenAIAdvisor(s).generate("test", {})
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001 - isolate optional provider failures
        logging.getLogger(__name__).warning("组件调用失败 %s", type(exc).__name__)
        return {"ok": False, "message": "请检查地址、密钥、模型及网络。"}
