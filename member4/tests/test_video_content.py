"""录像本地转写、分段和视线估计回归。"""
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from member4.backend.member4_week1 import app
from member4.core import video_review
from member4.core.audio import transcript
from member4.core.scoring.content import feedback, split_video
from member4.core.vision.video_face import iris_direction


def test_two_prompts_and_continuation():
    parts = split_video([(0, 3, "请你介绍毕业设计"), (4, 5, "和技术方向"),
                         (6, 18, "我毕业设计采用了不同方案"), (21, 23, "下一项自我介绍"),
                         (25, 31, "我在学校负责项目")], 32)
    assert [s["start_s"] for s in parts] == [0, 21]
    assert parts[0]["prompt_text"] == "请你介绍毕业设计，和技术方向"
    assert parts[0]["answer_text"].startswith("我毕业设计")
    assert "毕业" in feedback(parts[0]["prompt_text"], parts[0]["answer_text"])[0]
    assert "经历" in feedback(parts[1]["prompt_text"], parts[1]["answer_text"])[0]


def test_procedural_prompts():
    parts = split_video([(0, 3, "第一项请你手持身份证"), (4, 6, "好的"),
                         (22, 23, "下一项抽取题目")], 26)
    assert "核验" in parts[0]["title"]
    assert "待核对" in parts[1]["title"]
    assert "回放" in feedback(parts[1]["prompt_text"], "")[0]


def test_fallback_bounds():
    assert [s["end_s"] for s in split_video([], 121)] == [60, 120, 121]
    parts = split_video([(1, 5, "开场"), (58, 62, "内容")], 100)
    assert parts[0]["end_s"] == parts[1]["start_s"] == 58
    assert parts[1]["answer_text"] == "内容"
    assert parts[1]["split_method"] == "speech"


def test_missing_asr_preserves_voice(monkeypatch):
    track = np.ones(16000)
    monkeypatch.setattr(video_review, "read_track", lambda *_: track)
    monkeypatch.setattr(video_review, "speech_mask", lambda x: x > 0)
    def missing(*_):
        raise FileNotFoundError()
    monkeypatch.setattr(transcript, "transcribe", missing)
    audio, mask, lines, note = video_review.analyze_voice("clip.mp4", 1)
    assert audio is track and mask.all() and not lines and "转写不可用" in note


def test_iris_agreement():
    points = [SimpleNamespace(x=0., y=0.) for _ in range(478)]
    for index in (133, 263):
        points[index].x = 1
    for index in (468, 473):
        points[index].x = .62
    for index in (145, 374):
        points[index].y = .4
    assert iris_direction(points, 1.5) == pytest.approx(.12)
    points[473].x = .25
    assert iris_direction(points, 1.5) is None
    points[473].x = .62
    points[145].y = 0
    assert iris_direction(points, 1.5) is None


def test_transcript_export_and_scoring():
    parts = split_video([(0, 1, "请你介绍项目经历"), (2, 6, "我负责项目<script>")], 8)
    payload = dict(session=dict(mode="interview", segments=parts,
                   samples=[dict(timestamp_s=i/10, speaking=True) for i in range(80)]))
    with TestClient(app) as client:
        def review():
            res = client.post("/api/reports/review", json=payload)
            res.raise_for_status()
            return res.json()
        obj = review()
        for fmt in ("html", "md"):
            res = client.post("/api/reports/export/"+fmt, json=obj)
            res.raise_for_status()
            assert "候选题干" in res.text and "我负责项目&lt;script&gt;" in res.text
        parts[0]["answer_text"] = "不同内容"
        assert review()["score"]["overall_score"] == obj["score"]["overall_score"]
