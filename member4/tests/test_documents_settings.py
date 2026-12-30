"""成员四第 1 周的三个模块可独立验收。"""

from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from io import BytesIO
import os
from threading import Barrier, Event, Thread
from time import time
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi import Response, UploadFile
from fastapi.testclient import TestClient
from openai import APITimeoutError
from pptx import Presentation
from pptx.dml.color import RGBColor

from member4.backend.routes import documents, settings
from member4.backend.routes import week1_preview
from member4.backend.member4_week1 import app as week1_app
from member4.core.documents.parser import DocumentParseError, SlidePreview, _SECTION, extract_resume, find_libreoffice, render_courseware
from member4.core.scoring.question_bank import QuestionCategory, build_question_set


def test_pdf_page_order_and_resume_keywords(tmp_path):
    source = tmp_path / "简历.pdf"
    with pymupdf.open() as document:
        first = document.new_page()
        first.insert_text((72, 72), "Python, Postgres, C++17, NoSQL")
        second = document.new_page()
        second.insert_text((72, 72), "Python, Docker")
        second.insert_text((72, 100), "机器学习", fontname="china-s")
        document.save(source)

    previews = render_courseware(source, dpi=72)
    assert [preview.page_number for preview in previews] == [1, 2]
    assert all(preview.png.startswith(b"\x89PNG\r\n\x1a\n") for preview in previews)
    assert previews[0].png != previews[1].png

    resume = extract_resume(source)
    assert "NoSQL" in resume.text and "机器学习" in resume.text
    assert resume.keywords == ("Python", "PostgreSQL", "C++", "Docker", "机器学习")
    assert extract_resume(source, max_keywords=2).keywords == ("Python", "PostgreSQL")
    assert extract_resume(source, max_keywords=0).keywords == ()


def test_resume_without_text_layer_and_missing_pdf(tmp_path):
    source = tmp_path / "scanned.pdf"
    with pymupdf.open() as document:
        document.new_page()
        document.save(source)
    with pytest.raises(DocumentParseError, match="没有文字层"):
        extract_resume(source)
    with pytest.raises(DocumentParseError, match="无法读取 PDF"):
        render_courseware(tmp_path / "missing.pdf")


def test_resume_does_not_treat_english_go_as_a_programming_language(tmp_path):
    source = tmp_path / "resume.pdf"
    with pymupdf.open() as document:
        document.new_page().insert_text((72, 72), "Prepared go-to-market plans. Used Python.")
        document.save(source)
    assert extract_resume(source).keywords == ("Python",)


def test_research_and_project_evidence_ranks_ahead_of_early_general_tools(tmp_path):
    source = tmp_path / "research.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((65, 70), "Skills\nExcel, Git, SQL, Java, Python, Linux, Docker, Redis, Tailwind CSS")
        page.insert_text((65, 145), "2. Experience\nRAG and Transformer project using Node.js and Next.js.")
        page.insert_text((65, 190), "论文 数学建模 挑战杯 大创", fontname="china-s")
        document.save(source)

    assert extract_resume(source, max_keywords=4).keywords == ("RAG", "Transformer", "Node.js", "Next.js")
    assert {"论文", "数学建模", "挑战杯", "大创"} <= set(extract_resume(source).keywords)


@pytest.mark.parametrize("heading", ["工作经历", "项目经验", "实习经验", "校园经历", "获奖经历", "Experience",
                                     "二、项目经历", "• 科研成果", "(III) Projects", "# 工作经历 / Work Experience"])
def test_evidence_header_accepts_resume_variants(heading):
    assert _SECTION.match(heading).group("evidence")
    assert _SECTION.match("二、专业技能").group("evidence") is None


@pytest.fixture
def preview_client(tmp_path, monkeypatch):
    monkeypatch.setattr(week1_preview, "_RUNTIME", tmp_path / "uploads")
    with TestClient(week1_app) as client:
        yield client


def test_preview_workbench_renders_pages_and_connects_resume_to_questions(preview_client, tmp_path):
    with pymupdf.open() as document:
        document.new_page(width=2100, height=1200).insert_text((72, 72), "Python, Go, PostgreSQL")
        document.new_page().insert_text((72, 72), "Docker")
        upload = document.tobytes()
    file = {"file": ("测试.PDF", upload, "application/pdf")}

    home = preview_client.get("/")
    assert home.status_code == 200 and "简历与本地题单" in home.text
    assert preview_client.get("/week1/preview.js").status_code == 200
    assert preview_client.get("/docs").status_code == 200

    preview = preview_client.post("/api/week1/courseware", files=file)
    assert preview.status_code == 200 and preview.headers["cache-control"] == "no-store"
    pages = preview.json()
    assert [page["page_number"] for page in pages] == [1, 2]
    first_image = pymupdf.Pixmap(b64decode(pages[0]["png_base64"]))
    assert max(first_image.width, first_image.height) == 1600

    resume = preview_client.post("/api/week1/resume", files=file)
    assert resume.status_code == 200
    assert resume.json()["keywords"] == ["Python", "Go", "PostgreSQL", "Docker"]
    questions = preview_client.post("/api/week1/questions", json={
        "category": "technical", "keywords": resume.json()["keywords"],
    })
    assert questions.status_code == 200
    assert len(questions.json()) == 8 and "Python" in questions.json()[0]["prompt"]
    assert not list((tmp_path / "uploads").iterdir())


def test_preview_rejects_wrong_empty_and_oversized_uploads(preview_client, monkeypatch):
    monkeypatch.setattr(week1_preview, "_MAX_UPLOAD", 16)
    for name, data, expected_status in (
        ("notes.txt", b"notes", 422),
        ("empty.pdf", b"", 422),
        ("oversize.pdf", b"0" * 17, 413),
        ("broken.pdf", b"broken", 422),
    ):
        result = preview_client.post("/api/week1/courseware", files={"file": (name, data)})
        assert result.status_code == expected_status
        assert isinstance(result.json()["detail"], str)


def test_formal_courseware_preview_returns_small_urls_and_expires(preview_client, tmp_path, monkeypatch):
    monkeypatch.setattr(documents, "_RUNTIME", tmp_path)
    monkeypatch.setattr(documents, "_PREVIEW_ROOT", tmp_path / "cached")
    with pymupdf.open() as document:
        for _ in range(4):
            document.new_page()
        content = document.tobytes()
    response = preview_client.post("/api/documents/courseware", files={"file": ("deck.pdf", content)})
    assert response.status_code == 200
    preview = response.json()
    assert len(response.content) < 800 and [page["page_number"] for page in preview["pages"]] == [1, 2, 3, 4]
    for page in preview["pages"]:
        image = preview_client.get(page["image_url"])
        assert image.status_code == 200 and image.content.startswith(b"\x89PNG")
    folder = documents._PREVIEW_ROOT / UUID(preview["id"]).hex
    expired = time() - documents._TTL_SECONDS - 2
    os.utime(folder, (expired, expired))
    assert preview_client.get(preview["pages"][0]["image_url"]).status_code == 404
    assert preview_client.post("/api/documents/courseware", files={"file": ("again.pdf", content)}).status_code == 200
    assert not folder.exists()


def test_cache_lifespan_cleans_on_startup_and_during_idle_periods(tmp_path, monkeypatch):
    monkeypatch.setattr(documents, "_PREVIEW_ROOT", tmp_path)
    monkeypatch.setattr(documents, "_RUNTIME", tmp_path)
    monkeypatch.setattr(documents, "_CLEANUP_INTERVAL_SECONDS", 0.02)
    expired = time() - documents._TTL_SECONDS - 2

    def create_cache(name):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "1.png").write_bytes(b"content")
        os.utime(folder, (expired, expired))
        return folder

    old = create_cache("1" * 32)
    pending = create_cache("pending-abcdef12")
    orphan_upload = create_cache("document-upload-abcdef12")
    outside = create_cache("misc")
    with TestClient(week1_app):
        assert not old.exists() and not pending.exists() and not orphan_upload.exists()
        idle = create_cache("2" * 32)
        delay = Event()
        for _ in range(50):
            if not idle.exists():
                break
            delay.wait(0.02)
        assert not idle.exists()
    assert outside.exists()


def test_parallel_conversions_do_not_hold_the_cache_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(documents, "_RUNTIME", tmp_path)
    monkeypatch.setattr(documents, "_PREVIEW_ROOT", tmp_path / "cached")
    both_started = Barrier(2, timeout=5)

    def simulated_conversion(source, **_):
        os.utime(source.parent, (1, 1))
        both_started.wait()
        documents._cleanup_cached_pages()
        assert source.read_bytes() == b"fake PPTX"
        yield SlidePreview(1, b"sample PNG")

    monkeypatch.setattr(documents, "iter_courseware", simulated_conversion)
    with ThreadPoolExecutor(max_workers=2) as workers:
        def upload(filename):
            with BytesIO(b"fake PPTX") as source:
                return documents.cache_courseware(UploadFile(source, filename=filename), Response())

        uploads = list(workers.map(upload, ["deck-a.pptx", "deck-b.pptx"]))
    assert uploads[0].id != uploads[1].id
    assert all((documents._PREVIEW_ROOT / upload.id.hex / "1.png").is_file() for upload in uploads)


@pytest.mark.skipif(find_libreoffice() is None, reason="本机未安装 LibreOffice，跳过 PPTX 转换集成测试。")
def test_pptx_preview_preserves_hidden_slide_position(tmp_path):
    source = tmp_path / "中文 课件.pptx"
    deck = Presentation()
    for color in ((255, 0, 0), (0, 0, 255)):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = RGBColor(*color)
    deck.slides[1]._element.set("show", "0")
    deck.save(source)

    previews = render_courseware(source, dpi=72)
    assert [preview.page_number for preview in previews] == [1, 2]
    assert [pymupdf.Pixmap(preview.png).pixel(30, 30) for preview in previews] == [
        (255, 0, 0), (0, 0, 255),
    ]


@pytest.mark.parametrize("category", list(QuestionCategory))
def test_each_question_category_works_without_resume(category):
    questions = build_question_set(category)
    assert len(questions) == len({question.id for question in questions}) == 6
    assert all(question.prompt.endswith("？") or question.prompt.endswith("。") for question in questions)


def test_resume_questions_are_deduplicated_and_relevant_questions_rank_first():
    questions = build_question_set("technical", [" python ", "Python", "PostgreSQL"], limit=4)
    assert questions[0].keywords == ("python",)
    assert questions[1].keywords == ("PostgreSQL",)
    assert [question.id for question in questions[2:]] == ["tech-03", "tech-04"]
    assert build_question_set("hr", limit=0) == []


def test_scenario_filters_followups_and_retains_the_six_base_questions():
    terms = ["C++", "Python", "项目管理", "团队协作"]
    questions = build_question_set("hr", terms)
    assert len(questions) == 8
    assert [item.keywords for item in questions[:2]] == [("项目管理",), ("团队协作",)]
    assert set(item.id for item in questions[2:]) == {f"hr-0{index}" for index in range(1, 7)}
    assert build_question_set("hr", ["C++"]) == build_question_set("hr")


@pytest.fixture
def settings_client(tmp_path):
    store = settings.AISettingsStore(tmp_path / "settings.json")
    app = FastAPI()
    app.include_router(settings.create_settings_router(store))
    with TestClient(app) as client:
        yield client, store


def test_settings_persist_mask_and_keep_key_for_same_url(settings_client):
    client, store = settings_client
    endpoint = "/api/settings/ai"
    assert client.get(endpoint).json() == {
        "enabled": False, "base_url": "https://api.openai.com/v1", "model": "", "has_api_key": False,
    }

    body = {"enabled": True, "base_url": "https://models.example/v1/", "model": "demo-model"}
    assert client.put(endpoint, json=body).status_code == 422
    saved = client.put(endpoint, json={**body, "api_key": "fake-key"})
    assert saved.status_code == 200
    assert saved.json() == {**body, "base_url": "https://models.example/v1", "has_api_key": True}
    assert "fake-key" not in saved.text
    assert saved.headers["cache-control"] == "no-store"
    assert settings.AISettingsStore(store.path).read().api_key.get_secret_value() == "fake-key"
    assert client.put(endpoint, json=body).json()["has_api_key"] is True
    assert client.get(endpoint).json() == saved.json()


def test_settings_never_reuse_key_after_api_address_changes(settings_client):
    client, store = settings_client
    endpoint = "/api/settings/ai"
    assert client.put(endpoint, json={"model": "demo-model", "api_key": "fake-key"}).status_code == 200
    changed = client.put(endpoint, json={"base_url": "https://other.example/v1", "model": "demo-model"})
    assert changed.json()["has_api_key"] is False
    assert store.read().api_key is None
    assert client.put(endpoint, json={"base_url": "file:///somewhere"}).status_code == 422


def test_settings_validation_removes_invalid_secret_from_response(settings_client):
    client, _ = settings_client
    result = client.put("/api/settings/ai", json={"api_key": {"key": "demo-secret-value"}})
    assert result.status_code == 422
    assert "demo-secret-value" not in result.text
    assert result.json()["detail"][0]["loc"] == ["body", "api_key"]


def test_corrupt_settings_are_reported_without_leaking_file_contents(settings_client):
    client, store = settings_client
    old_content = '{"api_key":"demo-secret-value"'
    store.path.write_text(old_content, encoding="utf-8")
    for method, path in (
        ("GET", "/api/settings/ai"), ("PUT", "/api/settings/ai"), ("POST", "/api/settings/ai/test"),
    ):
        response = client.request(method, path, json={} if method == "PUT" else None)
        assert response.status_code == 409
        assert "无法读取 AI 配置文件" in response.json()["detail"]
        assert "demo-secret-value" not in response.text
    assert store.path.read_text(encoding="utf-8") == old_content


@pytest.mark.parametrize(
    ("result", "probe_error", "ok", "message"),
    [
        (SimpleNamespace(data=[SimpleNamespace(id="demo-model")]), None, True, "连接成功"),
        (SimpleNamespace(data=[SimpleNamespace(id="other-model")]), None, True, "最小对话请求"),
        ("unexpected HTML", None, True, "最小对话请求"),
        (APITimeoutError(request=SimpleNamespace(headers={})), APITimeoutError(request=SimpleNamespace(headers={})), False, "请求超时"),
    ],
)
def test_connection_result_uses_configured_endpoint(settings_client, monkeypatch, result, probe_error, ok, message):
    client, _ = settings_client
    probe = Mock(return_value=SimpleNamespace(choices=[object()]), side_effect=probe_error)

    class MockModelClient:
        def __init__(self, **options):
            assert options["base_url"] == "https://models.example/v1"
            assert options["api_key"] == "fake-key"
            assert options["max_retries"] == 0
            self.models = SimpleNamespace(list=self.list_models)
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=probe))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def list_models(self):
            if isinstance(result, Exception):
                raise result
            return result

    monkeypatch.setattr(settings, "OpenAI", MockModelClient)
    endpoint = "/api/settings/ai"
    assert client.post(f"{endpoint}/test").json()["ok"] is False
    assert client.put(endpoint, json={
        "base_url": "https://models.example/v1", "model": "demo-model", "api_key": "fake-key",
    }).status_code == 200

    checked = client.post(f"{endpoint}/test")
    assert checked.status_code == 200
    assert checked.json()["ok"] is ok and message in checked.json()["message"]
    assert "fake-key" not in checked.text
    if "最小" in message:
        assert probe.call_args.kwargs["max_completion_tokens"] == 16
    if "连接成功" in message:
        probe.assert_not_called()


@pytest.mark.parametrize("gateway", ["modern", "legacy", "unauthorized"])
def test_probe_uses_compatible_limits_and_does_not_retry_authentication(gateway):
    requests = []

    class TestGateway(BaseHTTPRequestHandler):
        def reply(self, status, payload):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.reply(401 if gateway == "unauthorized" else 404, {"error": {"message": "list unavailable"}})

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(request)
            if gateway == "legacy" and "max_completion_tokens" in request:
                self.reply(400, {"error": {"message": "Unsupported max_completion_tokens parameter"}})
            else:
                self.reply(200, {"choices": [{"message": {"role": "assistant", "content": "OK"}}]})

    with ThreadingHTTPServer(("127.0.0.1", 0), TestGateway) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            result = settings.check_ai_connection(settings.AISettings(
                base_url=f"http://127.0.0.1:{server.server_port}/v1", model="model", api_key="fake-key",
            ))
        finally:
            server.shutdown()
            worker.join(timeout=5)

    assert result.ok == (gateway != "unauthorized")
    if gateway == "modern":
        assert len(requests) == 1 and requests[0]["max_completion_tokens"] == 16
    elif gateway == "legacy":
        assert [item.get("max_completion_tokens") for item in requests] == [16, None]
        assert requests[1]["max_tokens"] == 16
    else:
        assert not requests
