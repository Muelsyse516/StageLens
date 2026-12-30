"""第 3 周的模型增强、回退、录像时间轴和离线导出验收。"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from openai import APIConnectionError, APITimeoutError
import pymupdf
import pytest

from member4.backend.member4_week1 import app
from member4.backend.routes import documents, review as review_routes
from member4.backend.routes.settings import AISettings, AISettingsFileError
from member4.core.scoring import advisor
from member4.core.scoring.evaluator import DIMENSION_LABELS


@pytest.fixture
def client():
    with TestClient(app) as browser:
        yield browser


def _payload(client, mode="presentation", *, external=False):
    return {"session": client.get(f"/api/week2/sample/{mode}").json(), "use_external": external}


@pytest.mark.parametrize("mode", ["presentation", "interview"])
def test_local_report_works_without_loading_settings(client, monkeypatch, mode):
    def fail_on_read():
        pytest.fail("默认流程只需要本地规则")

    monkeypatch.setattr(review_routes.settings_store, "read", fail_on_read)
    report = client.post("/api/week3/review", json=_payload(client, mode)).json()
    assert report["source"] == "local" and report["notice"] == ""
    assert report["score"]["mode"] == mode
    assert len(report["advice"]["questions"]) == 8
    assert report["dimension_labels"] == DIMENSION_LABELS
    assert [(event["time_s"], event["end_s"]) for event in report["timeline"]] == [
        (0, None), (8, None), (9.5, 13),
    ]


@pytest.mark.parametrize("condition", ["off", "corrupt", "offline", "timeout", "invalid"])
def test_request_falls_back_to_the_same_local_report(client, monkeypatch, condition):
    def settings():
        if condition == "corrupt":
            raise AISettingsFileError("测试配置损坏")
        return AISettings(enabled=condition != "off", model="test-model", api_key="synthetic-test-key")

    remote = MagicMock()
    completion = remote.return_value.__enter__.return_value.chat.completions.create
    if condition in {"timeout", "offline"}:
        error = APITimeoutError if condition == "timeout" else APIConnectionError
        completion.side_effect = error(request=SimpleNamespace(headers={}))
    content = "broken JSON" if condition == "invalid" else json.dumps({
        "questions": ["如何核对实验结论？"], "suggestions": [{"segment": 99, "action": "测试样例"}],
    })
    completion.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])
    monkeypatch.setattr(review_routes.settings_store, "read", settings)
    monkeypatch.setattr(advisor, "OpenAI", remote)

    payload = _payload(client)
    original = client.post("/api/week3/review", json=payload).json()
    response = client.post("/api/week3/review", json={**payload, "use_external": True})
    assert response.status_code == 200
    result = response.json()
    assert result["source"] == "local" and "已使用本地诊断" in result["notice"]
    assert result["advice"] == original["advice"] and result["score"] == original["score"]
    assert completion.call_count == (0 if condition in {"off", "corrupt"} else 1)


def test_sdk_uses_compatible_endpoint_and_sends_only_summary_data(client, monkeypatch):
    received = []

    class FakeProvider(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, self.headers.get("Authorization"), request))
            if "response_format" in request:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":{"message":"response_format not supported","param":"response_format"}}')
                return
            message = {"questions": ["在实验设计中如何控制混杂变量？"],
                       "suggestions": [{"segment": 2, "action": "在实验结论前准备一句过渡语。"}]}
            data = json.dumps({"choices": [{"index": 0, "message": {
                "role": "assistant", "content": "<think>分析</think>说明：\n```json\n"
                + json.dumps(message, ensure_ascii=False) + "\n```\n以上。",
            }, "finish_reason": "stop"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), FakeProvider) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            monkeypatch.setattr(review_routes.settings_store, "read", lambda: AISettings(
                enabled=True, model="test-model", api_key="synthetic-test-key",
                base_url=f"http://127.0.0.1:{server.server_port}/v1",
            ))
            payload = _payload(client, external=True)
            payload["session"]["segments"][1]["title"] = "private-title-marker"
            payload["session"]["resume_keywords"] = ["private-keyword-marker"]
            payload["external_context"] = {
                "keywords": ["RAG", "example@private.test", "联系１３８００１３８０００本人"],
                "topics": ["实验设计", "邮箱me@example.test联系", "密钥sk-testsecret123"],
            }
            response = client.post("/api/reports/review", json=payload)
        finally:
            server.shutdown()
            worker.join(timeout=5)

    assert response.status_code == 200
    report = response.json()
    assert report["source"] == "openai"
    assert report["advice"]["segments"][1]["diagnostics"][-1]["code"] == "external_practice_tip"
    assert report["advice"]["enhanced_questions"][0]["prompt"] == "在实验设计中如何控制混杂变量？"
    assert len(received) == 2 and received[0][2]["response_format"] == {"type": "json_object"}
    path, authorization, request = received[1]
    assert path == "/v1/chat/completions" and authorization == "Bearer synthetic-test-key"
    assert request["model"] == "test-model"
    summary = request["messages"][-1]["content"]
    assert "private-title-marker" not in summary and "private-keyword-marker" not in summary
    assert json.loads(summary)["approved_context"] == {"keywords": ["RAG"], "topics": ["实验设计"]}
    assert set(json.loads(summary)["segments"][0]) == {"segment", "scores", "coverage", "issues"}


def test_web_assets_and_report_exports_without_external_calls(client):
    page = client.get("/week3")
    assert page.status_code == 200 and "五维雷达" in page.text and "/vendor/echarts.min.js" in page.text
    assert client.get("/vendor/echarts.min.js").status_code == 200
    video = client.get("/review-assets/demo.webm", headers={"Range": "bytes=0-31"})
    assert video.status_code == 206 and video.content.startswith(bytes.fromhex("1a45dfa3"))

    payload = _payload(client)
    payload["events"] = [{"time_s": 4.2, "label": "测试 | <script>alert(1)</script>"}]
    report = client.post("/api/week3/review", json=payload).json()
    html = client.post("/api/week3/export/html", json=report)
    markdown = client.post("/api/week3/export/md", json=report)
    assert html.status_code == markdown.status_code == 200
    assert "attachment;" in html.headers["content-disposition"]
    for artifact in (html, markdown):
        assert "4.2 秒" in artifact.text and "9.5 秒" in artifact.text
        assert "<script>" not in artifact.text and "&lt;script&gt;" in artifact.text
    assert "测试 |" in markdown.text
    payload["events"][0]["time_s"] = 20
    assert client.post("/api/week3/review", json=payload).status_code == 422


def test_custom_question_order_revisits_and_punctuation_survive_export(client):
    prompts = ["请介绍 C# 与 A_B 项目 | 如何验证结果？", "你怎样确定回归范围？"]
    authored = client.post("/api/practice/questions", json={"category": "hr", "custom_questions": prompts})
    assert [item["id"] for item in authored.json()] == ["custom-1", "custom-2"]
    duplicate = client.post("/api/practice/questions", json={"custom_questions": ["  Same  ", "same"]})
    assert duplicate.status_code == 422
    blank = client.post("/api/practice/questions", json={"custom_questions": ["  "]})
    assert blank.status_code == 422

    payload = _payload(client, "interview")
    session = payload["session"]
    session["custom_questions"] = prompts
    session["segments"].append({"id": "repeat-2", "kind": "question", "index": 2, "start_s": 16, "end_s": 17})
    response = client.post("/api/reports/review", json=payload)
    assert response.status_code == 200
    report = response.json()
    assert [item["segment"]["question_id"] for item in report["score"]["segments"]] == ["custom-1", "custom-2", "custom-2"]
    assert [question["prompt"] for question in report["advice"]["practice_questions"]] == prompts
    markdown = client.post("/api/reports/export/md", json=report).text
    assert r"C# 与 A_B 项目 \|" in markdown and "C# 与 A_B 项目 |" in markdown
    payload["session"]["segments"][-1]["index"] = 3
    assert client.post("/api/reports/review", json=payload).status_code == 422


def test_page_and_capture_are_bound_to_the_actual_revisited_segment(client):
    payload = _payload(client)
    slides = payload["session"]["segments"]
    slides[0]["page_image_url"] = "/review-assets/demo-slide-1.png"
    slides[1]["page_image_url"] = "/review-assets/demo-slide-2.png"
    slides.append({**slides[0], "id": "revisit-slide-1", "start_s": 16, "end_s": 20})
    payload["events"] = [{"time_s": 18, "label": "抓拍", "snapshot_url": "/review-assets/demo-frame.png"}]
    report = client.post("/api/reports/review", json=payload).json()
    assert report["timeline"][-1]["segment_id"] == "revisit-slide-1"
    assert report["timeline"][-1]["snapshot_url"] == "/review-assets/demo-frame.png"
    assert report["score"]["segments"][-1]["segment"]["page_image_url"] == "/review-assets/demo-slide-1.png"
    payload["events"][0]["segment_id"] = "slide-1"
    assert client.post("/api/reports/review", json=payload).status_code == 422
    payload["events"][0].pop("segment_id")
    payload["events"][0]["snapshot_url"] = "//media.example.test/a.png"
    assert client.post("/api/reports/review", json=payload).status_code == 422


def test_approved_topics_can_generate_questions_without_camera_samples(client, monkeypatch):
    monkeypatch.setattr(review_routes.settings_store, "read", lambda: AISettings(
        enabled=True, model="test-model", api_key="synthetic-test-key",
    ))
    remote = MagicMock()
    completion = remote.return_value.__enter__.return_value.chat.completions.create
    completion.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content='{"questions":["如何证明对照组和实验组可比？"],"suggestions":[]}',
    ))])
    monkeypatch.setattr(advisor, "OpenAI", remote)
    payload = _payload(client, external=True)
    payload["session"]["samples"] = []
    payload["external_context"] = {"topics": ["对照实验"]}
    response = client.post("/api/reports/review", json=payload)
    assert response.status_code == 200 and response.json()["source"] == "openai"
    assert response.json()["score"]["overall_score"] is None
    assert len(response.json()["advice"]["enhanced_questions"]) == 1


def test_enhanced_questions_skip_custom_duplicates_without_sharing_them(client, monkeypatch):
    monkeypatch.setattr(review_routes.settings_store, "read", lambda: AISettings(
        enabled=True, model="test-model", api_key="synthetic-test-key",
    ))
    remote = MagicMock()
    completion = remote.return_value.__enter__.return_value.chat.completions.create
    completion.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content=json.dumps({"questions": ["请说明 C# 的错误恢复策略。", "如何检验恢复后的数据完整性？"]}),
    ))])
    monkeypatch.setattr(advisor, "OpenAI", remote)
    payload = _payload(client, "interview", external=True)
    payload["session"]["custom_questions"] = ["请说明 C# 的错误恢复策略？", "请说明接口兼容性。"]
    response = client.post("/api/reports/review", json=payload)
    assert response.status_code == 200
    report = response.json()
    assert [question["prompt"] for question in report["advice"]["enhanced_questions"]] == ["如何检验恢复后的数据完整性？"]
    assert [question["prompt"] for question in report["advice"]["practice_questions"]] == payload["session"]["custom_questions"]
    assert "错误恢复策略" not in completion.call_args.kwargs["messages"][-1]["content"]


@pytest.mark.parametrize("case", [
    "suggestions_only", "duplicate_with_tip", "question_without_valid_tip", "empty",
    "mixed", "null_questions", "invalid_suggestions", "overflow",
])
def test_ai_response_preserves_each_usable_part_independently(client, monkeypatch, case):
    remote = MagicMock()
    completion = remote.return_value.__enter__.return_value.chat.completions.create
    new_question = "如何比较两个实验结果的可靠性？"
    tip = {"segment": 2, "action": "重练第二段的开场句。"}
    content = {
        "mixed": {"questions": [None, "短", new_question], "suggestions": [None, {"segment": 0}, tip]},
        "null_questions": {"questions": None, "suggestions": [tip]},
        "invalid_suggestions": {"questions": [new_question], "suggestions": "格式错误"},
        "overflow": {"questions": [new_question] * 8 + [f"怎样验证第{i}次实验？" for i in range(10)]},
        "suggestions_only": {"suggestions": [tip]},
        "duplicate_with_tip": {"suggestions": [tip], "questions": ["请解释测试策略？"]},
        "question_without_valid_tip": {"suggestions": [{**tip, "segment": 99}], "questions": [new_question]},
        "empty": {"questions": [], "suggestions": []},
    }[case]
    completion.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(content)))])
    monkeypatch.setattr(advisor, "OpenAI", remote)
    monkeypatch.setattr(review_routes.settings_store, "read", lambda: AISettings(
        enabled=True, model="test-model", api_key="fake-test-key",
    ))
    payload = _payload(client, "interview", external=True)
    payload["session"]["custom_questions"] = ["请介绍项目。", "请解释测试策略。"]
    response = client.post("/api/reports/review", json=payload)
    assert response.status_code == 200
    report = response.json()
    assert len(report["advice"]["questions"]) == 8
    assert report["source"] == ("local" if case == "empty" else "openai")
    if case in {"suggestions_only", "duplicate_with_tip", "null_questions"}:
        assert "追问沿用本地" in report["notice"]
    if case in {"suggestions_only", "duplicate_with_tip", "null_questions", "mixed"}:
        assert report["advice"]["segments"][1]["diagnostics"][-1]["code"] == "external_practice_tip"
    if case in {"question_without_valid_tip", "mixed", "invalid_suggestions", "overflow"}:
        assert len(report["advice"]["enhanced_questions"]) == (6 if case == "overflow" else 1)
        assert report["advice"]["enhanced_questions"][0]["prompt"] == new_question
    else:
        assert report["advice"]["enhanced_questions"] == []


def test_recording_duration_allows_events_after_the_last_scored_segment(client):
    payload = _payload(client)
    payload["events"] = [{"time_s": 23, "end_s": 25, "label": "录制收尾"}]
    assert client.post("/api/reports/review", json=payload).status_code == 422
    payload["recording_duration_s"] = 30
    result = client.post("/api/reports/review", json=payload)
    assert result.status_code == 200
    snapshot = result.json()
    assert snapshot["recording_duration_s"] == 30
    assert snapshot["timeline"][-1]["segment_id"] is None
    assert snapshot["timeline"][-1]["label"] == "录制收尾"
    payload["recording_duration_s"] = 15
    assert client.post("/api/reports/review", json=payload).status_code == 422


def test_export_embeds_local_images_once_and_keeps_unavailable_image_links(client, tmp_path, monkeypatch):
    monkeypatch.setattr(documents, "_RUNTIME", tmp_path)
    monkeypatch.setattr(documents, "_PREVIEW_ROOT", tmp_path / "cached")
    with pymupdf.open() as document:
        document.new_page().insert_text((72, 72), "Example slide")
        blob = document.tobytes()
    preview = client.post("/api/documents/courseware", files={"file": ("deck.pdf", blob)}).json()
    page_url = preview["pages"][0]["image_url"]
    payload = _payload(client)
    for segment in payload["session"]["segments"]:
        segment["page_image_url"] = page_url
    payload["events"] = [
        {"time_s": 9.5, "label": "合成抓拍", "snapshot_url": "/review-assets/demo-frame.png"},
        {"time_s": 10, "label": "待接入的抓拍", "snapshot_url": "/api/sessions/demo/keyframe.png"},
    ]
    snapshot = client.post("/api/reports/review", json=payload).json()
    html = client.post("/api/reports/export/html", json=snapshot).text
    markdown = client.post("/api/reports/export/md", json=snapshot).text
    assert html.count("data:image/png;base64,") == 2 and html.count("<figure id=") == 3
    assert "事件抓拍" in html and "对应课件页" in html
    assert "需连接运行中的 StageLens" in html
    assert "http://testserver/api/sessions/demo/keyframe.png" in html
    assert f"[对应课件页](<http://testserver{page_url}>)" in markdown
    assert "[事件抓拍](<http://testserver/review-assets/demo-frame.png>)" in markdown
