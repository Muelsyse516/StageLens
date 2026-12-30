"""验证从主服务到复盘、导出的跨模块契约，无需摄像头。"""

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.routes import session, settings
from backend.ws_manager import Session


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(session, "DATA", tmp_path)
    monkeypatch.setattr(settings, "file", tmp_path / "settings.json")
    monkeypatch.setattr(session, "sessions", {})
    monkeypatch.setattr(Session, "capture", lambda s: s.stop.wait())
    with TestClient(app) as c:
        yield c


def test_unified_pages(client):
    for path in (
        "/",
        "/studio/js/stage.js",
        "/week3",
        "/documents",
        "/week2",
        "/js/report.js",
        "/review-assets/demo.webm",
        "/vendor/echarts.min.js",
    ):
        assert client.get(path).status_code == 200, path


@pytest.mark.parametrize("mode", ["interview", "presentation"])
def test_live_to_review(client, mode, tmp_path, monkeypatch):
    import pymupdf

    files = {}
    if mode == "presentation":
        with pymupdf.open() as doc:
            for title in ("A", "B"):
                doc.new_page().insert_text((40, 40), title)
            files["file"] = ("slides.pdf", doc.tobytes())
    init = client.post(
        "/api/session/init", data={"mode": mode, "questions": "A\nB"}, files=files
    )
    sid = init.json()["session_id"]
    base = "/api/session/" + sid
    now = 0
    monkeypatch.setattr("backend.ws_manager.monotonic", lambda: now)
    with client.websocket_connect("/ws/session/" + sid) as ws:
        ws.send_json({"action": "start_session"})
        assert ws.receive_json()["phase"] == "running"
        s = session.lookup(sid)
        for index in (0, 1, 0):
            if now:
                ws.send_json({"action": "switch_segment", "segment_index": index})
                while ws.receive_json()["segment_index"] != index:
                    pass
            for _ in range(20):
                with s.lock:
                    s.observe(
                        {
                            "person_detected": True,
                            "metrics": {
                                "gaze_state": "looking_camera",
                                "posture_tilt_deg": 1,
                                "tension_score": 0.2,
                                "smile_score": 0.4,
                                "face_touch_detected": False,
                            },
                        },
                        None,
                    )
                    s.audio_callback(np.ones(1600))
                now = round(now + 0.1, 2)
        assert client.post(base + "/finish").status_code == 200
    session.sessions.clear()
    payload = client.get(base + "/review").json()
    assert [s["index"] for s in payload["session"]["segments"]] == [1, 2, 1]
    result = client.post("/api/reports/review", json=payload)
    assert result.status_code == 200, result.text[:500]
    report = result.json()
    assert report["score"]["scored_dimensions"] == 5
    for fmt in ("md", "html"):
        exported = client.post("/api/reports/export/" + fmt, json=report)
        assert exported.status_code == 200 and "StageLens" in exported.text
