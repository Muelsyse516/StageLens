"""自动录像链路和语音、接触过滤回归，不依赖个人录像。"""
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import numpy as np
import pytest

from member4.backend.member4_week1 import app
from member4.backend.routes import video
from member4.core.audio.video_voice import speech_mask, read_track, RATE
from member4.core.scoring.recording import Body, Frame
from member4.core.vision.video_face import smooth_contacts, confirm_contact
from member4.core.vision.video_face import FaceAnchor


def test_no_speech():
    rng = np.random.default_rng(57)
    noise = rng.normal(0, .002, RATE*2).astype("f")
    assert not speech_mask(np.zeros(RATE)).any()
    assert not speech_mask(noise).any()
    assert np.array_equal(speech_mask(noise), speech_mask(noise*8))


def sample(i, kind=None):
    return Frame(session_id="s", segment_id="a", timestamp_ms=i*100,
                 body=Body(face_touch_type=kind, face_touch_detected=bool(kind)))


def test_duration_and_merge():
    frames = [sample(i, "face_touch" if i in (0, 1, 3, 4, 10) else None) for i in range(11)]
    smooth_contacts(frames)
    assert [i for i,f in enumerate(frames) if f.body.face_touch_detected] == list(range(5))
    chin = [sample(i, "chin_rest") for i in range(4)]
    smooth_contacts(chin)
    assert not any(f.body.face_touch_detected for f in chin)


def test_perspective_and_occlusion():
    face = FaceAnchor(nose=(.5,.4), mouth=(.5,.5), chin=(.5,.6), width=.2)
    hand = [SimpleNamespace(x=.5, y=.52) for _ in range(21)]
    detection = SimpleNamespace(hand_landmarks=[hand])
    frame = sample(0,"chin_rest")
    hand[0].y = .9
    confirm_contact(frame, detection, face, 1)
    assert frame.body.face_touch_detected is None
    hand[0].y = .65
    confirm_contact(frame, detection, face, 1)
    assert frame.body.face_touch_type == "face_touch"
    confirm_contact(frame, detection, None, 1)
    assert frame.body.face_touch_detected is None


def test_upload_invalid_and_cleanup(monkeypatch, tmp_path):
    monkeypatch.setattr(video, "_RUNTIME", tmp_path)
    with TestClient(app) as client:
        for filename in ("bad.mp4", "bad.txt"):
            url = "/api/reports/video/" + str(uuid4())
            result = client.post(url, files={"file": (filename,b"bad")})
            assert result.status_code == 422
            assert not list(tmp_path.iterdir())
            assert not video._busy.locked()


def test_no_audio():
    demo = Path(__file__).resolve().parents[1] / "frontend/member4_week3/demo.webm"
    assert read_track(str(demo), 16) is None


def test_video_route(monkeypatch, tmp_path):
    def analyze(source, update):
        assert source.read_bytes() == b"fixture"
        update(50, "测试")
        return {"session":{"mode":"interview","segments":[dict(id="a",kind="question",index=1,
                time_window=True,start_s=0,end_s=1)]}}, []
    monkeypatch.setattr(video, "_RUNTIME", tmp_path)
    monkeypatch.setattr(video, "analyze_recording", analyze)
    with TestClient(app) as client:
        url = "/api/reports/video/" + str(uuid4())
        r = client.post(url, files={"file": ("example.MP4", b"fixture")})
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        assert not list(tmp_path.iterdir())
        result = client.post("/api/reports/review", json=r.json()["payload"]).json()
        assert result["timeline"][0]["label"] == "开始第 1 段"
        assert result["advice"]["questions"] == []
        for fmt in ("html","md"):
            response = client.post("/api/reports/export/"+fmt, json=result)
            assert "录像按分钟分段" in response.text


def test_pause_review_and_snapshot():
    from member4.backend.routes.review import ReportRequest, create_report, capture_key
    from member4.core.scoring.exporter import export_html
    from member4.core.scoring.evaluator import Dimension
    req = ReportRequest(session=dict(mode="interview",
        segments=[dict(id="a",kind="question",index=1,time_window=True,start_s=0,end_s=8)],
        samples=[dict(timestamp_s=i/10,speaking=i<20 or i>=60) for i in range(80)]))
    report = create_report(req)
    gap = next(e for e in report.timeline if e.pause_key)
    assert gap.pause_key == "2000" and "可能为发言中断" in gap.label
    req.captures[capture_key(gap)] = "/9j/2Q=="
    scores = {}
    for role in ["倾听","思考","发言中断"]:
        req.session.segments[0].pause_roles = {"2000":role}
        updated = create_report(req)
        assert "已确认"+role in updated.timeline[-1].label
        assert "data:image/jpeg;base64,/9j/2Q==" in export_html(updated)
        scores[role] = updated.score.dimensions[Dimension.SPEECH].score
    assert scores["思考"] == scores["倾听"] > scores["发言中断"]


def test_camera_calibration_and_brief_glances():
    from member4.core.vision.video_face import VideoAnchor, calibrate_gaze
    from member4.core.scoring.recording import Face
    frames = [sample(i) for i in range(60)]
    for frame in frames:
        frame.face = Face(gaze_away=False, reading_down=False)
    anchors = [VideoAnchor(yaw=.1)]*30 + [VideoAnchor(yaw=.36)]*8 + [VideoAnchor(yaw=.52)]*5
    anchors += [VideoAnchor(yaw=.1)]*5 + [VideoAnchor(yaw=.52)]*11 + [VideoAnchor(yaw=.7)]
    calibrate_gaze(frames,anchors)
    assert not any(f.face.gaze_away for f in frames[:48])
    assert all(f.face.gaze_away for f in frames[48:59])
    assert frames[-1].face.gaze_away is None


def test_contact_window_boundaries():
    from member4.core.vision.video_face import merge_confirmed
    frames = [sample(i, "fist_rest" if i in (0,4,8) else None) for i in range(9)]
    frames[-1].segment_id = "next"
    merge_confirmed(frames)
    assert all(f.body.face_touch_detected for f in frames[:5])
    assert not any(f.body.face_touch_detected for f in frames[5:8])


def test_low_session_coverage_excluded_but_segment_kept():
    from member4.core.scoring.evaluator import ScoringSession, Dimension, evaluate_session
    data = ScoringSession(mode="interview", sample_period_s=1,
        segments=[dict(id=str(i), kind="question", index=i+1, start_s=i*4, end_s=(i+1)*4)
                  for i in range(3)],
        samples=[dict(timestamp_s=i, gaze_away=False if i<4 else None, fidgeting=True)
                 for i in range(12)])
    score = evaluate_session(data)
    assert score.segments[0].dimensions[Dimension.GAZE].score == 100
    assert score.dimensions[Dimension.GAZE].score is None
    assert score.scored_dimensions == 1 and score.overall_score == 0


def test_long_pause_needs_confirmation_for_exemption():
    from member4.backend.routes.review import ReportRequest, create_report
    req = ReportRequest(session=dict(mode="interview", sample_period_s=1,
        segments=[dict(id="a",kind="question",index=1,time_window=True,start_s=0,end_s=12)],
        samples=[dict(timestamp_s=i,speaking=i<2 or i>=10) for i in range(12)]))
    report = create_report(req)
    assert "可能为发言中断" in report.timeline[-1].label
    req.session.segments[0].pause_roles["2000"] = "倾听"
    updated = create_report(req)
    assert updated.score.overall_score is None and report.score.overall_score is None
    assert updated.score.dimensions["speech"].score > report.score.dimensions["speech"].score
