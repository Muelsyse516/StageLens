import numpy as np
import pytest

from member4.core.audio.speakers import classify
from member4.core.audio.transcript import voice_boundaries
from member4.core.scoring.evaluator import ScoringSession, evaluate_session


def test_single_speaker_and_dialogue():
    lines = [(0, 2, "请你介绍经历"), (3, 6, "我叫小明"), (7, 9, "我负责开发")]
    assert not classify(lines, np.array([[1., 0.]] * 3))
    assert classify(lines, np.array([[1., 0.], [0., 1.], [0., 1.]])) == ["提问方", "考生", "考生"]


def test_short_turn_change(monkeypatch):
    mask = np.ones(40000, dtype=bool)
    mask[16000:20800] = False
    monkeypatch.setattr("member4.core.audio.speakers.embeddings", lambda *_: np.eye(2))
    assert voice_boundaries(mask, mask) == [(0, 16000), (20800, 40000)]
    monkeypatch.setattr("member4.core.audio.speakers.embeddings", lambda *_: np.ones((2, 1)))
    assert voice_boundaries(mask, mask) == [(0, 40000)]


def test_speaker_score_only_uses_answer_windows():
    turns = [dict(start_s=a, end_s=b, role=role) for a,b,role in
             [(0,4,"提问方"),(5,7,"考生"),(10,12,"考生"),(12,16,"提问方"),(16,19,"考生")]]
    part = dict(id="a", kind="question", time_window=True, index=1, start_s=0, end_s=20,
                speaker_turns=turns)
    def result(other):
        samples = [dict(timestamp_s=i/10, speaking=(i < 70 or i >= 100) if 50 <= i < 120 or
                        160 <= i < 190 else other, gaze_away=False) for i in range(200)]
        return evaluate_session(ScoringSession(mode="interview", segments=[part], samples=samples))
    score = result(True)
    assert score.dimensions["speech"] == result(False).dimensions["speech"]
    assert score.dimensions["speech"].observed_s == pytest.approx(10)
    assert score.dimensions["gaze"].observed_s == pytest.approx(20)
    assert score.segments[0].metrics["speaking"].value == pytest.approx(.7)
    assert len(score.segments[0].pauses) == 1
    turns[1]["role"] = "待核对"
    assert result(True).dimensions["speech"].observed_s == pytest.approx(5)
    turns[2]["role"] = turns[4]["role"] = "提问方"
    assert result(True).dimensions["speech"].score is None
