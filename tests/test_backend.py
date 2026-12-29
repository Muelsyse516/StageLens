import sys
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pymupdf
import pytest
import sounddevice
from fastapi.testclient import TestClient
from pptx import Presentation

from backend.app import app
from backend.routes import session, settings
from core.audio.session_rhythm import Rhythm
from core.documents.parser import parse
from core.scoring import advisor


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(session, "DATA", tmp_path)
    monkeypatch.setattr(settings, "DATA", tmp_path)
    monkeypatch.setattr(settings, "file", tmp_path / "ai_settings.json")
    monkeypatch.setattr(session, "sessions", {})
    with TestClient(app) as c:
        yield c


def pdf():
    with pymupdf.open() as doc:
        for t in ["Python", "FastAPI project results"]:
            doc.new_page().insert_text((50, 50), t)
        return doc.tobytes()


def test_rhythm():
    r = Rhythm()
    r.feed(np.ones(1600), 16000)
    for _ in range(30):
        r.feed(np.zeros(1600), 16000)
    for _ in range(9):
        r.feed(np.ones(1600), 16000)
    assert r.count == 1 and r.stats()["voice_ratio"] == 0.25


@pytest.mark.parametrize("kind", ["tech", "hr", "grad"])
def test_resume(client, kind):
    r = client.post(
        "/api/session/init",
        data={"mode": "interview", "interview_type": kind},
        files={"file": ("cv.pdf", pdf())},
    ).json()
    assert "Python" in r["segments"][1]["text"]


def test_settings(client, monkeypatch):
    url = "/api/settings/ai"
    assert not client.get(url).json()["enabled"]
    assert (
        "secret"
        not in client.post(url, json={"enabled": True, "api_key": "secret"}).text
    )

    def fail(*args):
        raise TimeoutError

    monkeypatch.setattr(advisor, "OpenAIAdvisor", fail)
    monkeypatch.setattr(settings, "OpenAIAdvisor", fail)
    r = client.post("/api/session/init", data={"mode": "interview"}).json()
    assert r["notice"] and r["segments"]
    assert not client.post(url + "/test", json={"api_key": "secret"}).json()["ok"]
    assert client.get("/media/ai_settings.json").status_code == 404


def test_flow(client, monkeypatch):
    class Fake:
        def __init__(self, *a, **kw):
            pass

        def read(self):
            return True, np.zeros((120, 160, 3), np.uint8)

        def process(self, *a, **kw):
            return {
                "person_detected": True,
                "metrics": {
                    "gaze_state": "looking_camera",
                    "posture_tilt_deg": 2,
                    "tension_score": 0.2,
                    "face_touch_detected": True,
                },
            }

        def start(self):
            pass

        def close(self):
            pass

        def release(self):
            pass

    monkeypatch.setitem(sys.modules, "backend.tracker", SimpleNamespace(Tracker=Fake))
    monkeypatch.setattr(sounddevice, "InputStream", Fake)
    monkeypatch.setattr(cv2, "VideoCapture", Fake)
    r = client.post(
        "/api/session/init",
        data={"mode": "presentation"},
        files={"file": ("a.pdf", pdf())},
    ).json()
    assert client.get(r["segments"][0]["image_url"]).content.startswith(b"\x89PNG")
    sid = r["session_id"]
    url = "/api/session/" + sid
    with client.websocket_connect("/ws/session/" + sid) as ws:
        ws.send_json({"action": "start_session"})
        assert ws.receive_json()["phase"] == "running"
        time.sleep(0.25)
        assert session.lookup(sid).preview
        assert "P2" not in [
            i["label"] for i in client.post(url + "/qa").json()["segments"]
        ]
        ws.send_json({"action": "switch_segment", "segment_index": 1})
        while ws.receive_json()["segment_index"] != 1:
            pass
        time.sleep(0.1)
        report = client.post(url + "/finish").json()
    assert len(report["timeline"]) == 2 and report["scores"]["gaze"] == 100
    assert len(report["events"]) == 1
    assert client.get(report["events"][0]["image_url"]).status_code == 200
    assert client.get(report["video_url"]).content[4:8] == b"ftyp"
    assert report == client.post(url + "/finish").json()
    for fmt in ("html", "md"):
        assert "P1" in client.get(url + "/export?format=" + fmt).text


def test_disconnect(client, monkeypatch):
    monkeypatch.setattr(session.Session, "capture", lambda s: s.stop.wait())
    r = client.post(
        "/api/session/init", data={"mode": "interview", "questions": "A\nB"}
    ).json()
    assert len(r["segments"]) == 2
    sid = r["session_id"]
    with client.websocket_connect("/ws/session/" + sid) as ws:
        ws.send_json({"action": "start_session"})
        ws.receive_json()
    assert (
        client.post("/api/session/" + sid + "/finish").json()["scores"]["gaze"] is None
    )


@pytest.mark.skipif(
    "--office" not in sys.argv and not __import__("os").getenv("TEST_OFFICE"),
    reason="可选 Office 集成",
)
def test_pptx(tmp_path):
    ppt = Presentation()
    ppt.slides.add_slide(ppt.slide_layouts[0]).shapes.title.text = "StageLens"
    src = tmp_path / "input.pptx"
    ppt.save(str(src))
    assert "StageLens" in parse(src, tmp_path)[0]
    assert (tmp_path / "0.png").exists()


def test_preview_and_monitor(tmp_path, monkeypatch):
    from backend.schemas import Segment
    from backend.ws_manager import FacePreview, Session

    monkeypatch.setattr(
        cv2, "data", SimpleNamespace(haarcascades=str(tmp_path)), raising=False
    )
    with pytest.raises(FileNotFoundError):
        FacePreview(tmp_path)
    import os

    if os.getenv("TEST_CASCADE_DIR"):
        from pathlib import Path

        preview = FacePreview(Path(os.environ["TEST_CASCADE_DIR"]))
        assert not preview.process(np.zeros((480, 640, 3), dtype=np.uint8))[
            "person_detected"
        ]
    s = Session(tmp_path, "interview", [Segment(index=0, label="Q1", text="A")])
    s.phase = "calibrating"
    s.until = time.monotonic() + 3
    s.audio_callback(np.ones(1600, dtype=np.float32))
    assert s.state()["audio"]["rms"] == 1
    assert s.stats[0].audio.stats()["voice_ratio"] is None


def test_segment_audio_and_missing_posture(tmp_path):
    from backend.schemas import Command, Segment
    from backend.ws_manager import Session

    s = Session(
        tmp_path,
        "interview",
        [Segment(index=i, label=f"Q{i + 1}", text="test") for i in range(2)],
    )
    s.phase = "running"
    s.started = time.monotonic()
    s.timeline = [{"start": 0, "segment_index": 0}]
    s.audio_callback(np.ones(1600))
    s.audio_callback(np.zeros(32000))
    assert s.state()["audio"]["long_pause_count"] == 1
    s.command(Command(action="switch_segment", segment_index=1))
    s.audio_callback(np.ones(1600))
    assert s.state()["audio"]["long_pause_count"] == 0
    assert s.state()["segment_id"] == "s2"
    s.observe({"person_detected": True, "metrics": {"posture_tilt_deg": None}}, None)
    assert s.stats[1].row(s.segments[1], 30)["upright"] is None
    assert s.stats[0].audio.count == 1
    row = s.stats[0].row(s.segments[0], 30)
    assert row["long_pause_count"] == 1
    assert row["speech_ratio"] == row["voice_ratio"] > 0


def test_wait_for_calibration_result(tmp_path, monkeypatch):
    from backend.schemas import Command, Segment
    from backend.ws_manager import Session

    s = Session(tmp_path, "interview", [Segment(index=0, label="Q1", text="A")])
    s.thread = object()  # 不启动采集线程
    now = 0
    monkeypatch.setattr("backend.ws_manager.monotonic", lambda: now)
    s.command(Command(action="start_calibrate"))
    now = 3.5
    assert s.state()["phase"] == "calibrating"
    with pytest.raises(ValueError):
        s.command(Command(action="start_session"))
    s.observe({"calibration": {"status": "completed", "valid_samples": 25}}, None)
    assert s.state()["phase"] == "ready"
    assert s.state()["calibration"]["valid_samples"] == 25
    s.command(Command(action="start_calibrate"))
    now = 15
    assert s.state()["calibration"]["status"] == "failed"
    assert s.state()["phase"] == "ready"


def test_shared_frame_and_missing_landmarks(monkeypatch):
    from contextlib import nullcontext

    from backend import tracker
    from core.vision.body_hand_engine import BodyHandFrame
    from core.vision.face_engine import FaceFrame

    stamps = []

    def engine(kind):
        def detect(frame, ts):
            stamps.append(ts)
            return kind(ts)

        return nullcontext(SimpleNamespace(detect=detect))

    monkeypatch.setattr(tracker, "FaceEngine", lambda: engine(FaceFrame))
    monkeypatch.setattr(tracker, "BodyHandEngine", lambda: engine(BodyHandFrame))
    t = tracker.Tracker()
    try:
        for calibrating in (True, False):
            r = t.process(np.zeros((120, 160, 3), np.uint8), calibrating=calibrating)
            assert r["body"]["posture_tilt_deg"] is None
            assert not r["face"]["face_detected"]
        assert stamps[0] == stamps[1] < stamps[2] == stamps[3]
    finally:
        t.close()
