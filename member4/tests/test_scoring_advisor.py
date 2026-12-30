"""成员四第 2 周验收，覆盖分段评分、本地诊断和双场景入口。"""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from member4.backend.member4_week1 import app
from member4.core.scoring.advisor import LocalRuleAdvisor
from member4.core.scoring.evaluator import BehaviorSample, Dimension, ScoringSession, Segment, evaluate_session


def _session(*, boundaries=((0, 4),), samples=()):
    segments = [
        Segment(id=f"slide-{index}", kind="slide", index=index, start_s=start, end_s=end)
        for index, (start, end) in enumerate(boundaries, start=1)
    ]
    return ScoringSession(mode="presentation", segments=segments, samples=list(samples), sample_period_s=1)


def test_forward_and_backward_page_visits_keep_their_own_timeline():
    session = _session(boundaries=((1.5, 3), (0, 1.5)), samples=[
        BehaviorSample(timestamp_s=2),
        BehaviorSample(timestamp_s=1, gaze_away=True),
        BehaviorSample(timestamp_s=0, gaze_away=False),
    ])
    # 同一页可重访，不同的分段 ID 保留各自的表现。
    session.segments[1].index = 1
    result = evaluate_session(session)
    first, second = result.segments
    assert [first.segment.id, second.segment.id] == ["slide-2", "slide-1"]
    assert first.segment.index == second.segment.index == 1
    assert first.metrics["gaze_away"].value == pytest.approx(1 / 3)
    assert first.dimensions[Dimension.GAZE].score == 66.67
    assert second.metrics["gaze_away"].observed_s == 0.5
    assert second.dimensions[Dimension.GAZE].score is None
    assert result.scored_dimensions == 1


def test_session_axis_weights_observed_time_and_exposes_partial_score():
    session = _session(boundaries=((0, 3), (3, 4)), samples=[
        BehaviorSample(timestamp_s=second, fidgeting=second == 3) for second in range(4)
    ])
    result = evaluate_session(session)
    assert result.dimensions[Dimension.MOVEMENT].score == 75
    assert result.dimensions[Dimension.MOVEMENT].coverage == 1.0
    assert result.overall_score == 75 and result.scored_dimensions == 1
    assert result.dimensions[Dimension.GAZE].score is None


def test_five_healthy_signals_produce_complete_score_and_local_questions():
    session = _session(samples=[
        BehaviorSample(timestamp_s=second, gaze_away=False, reading_down=False, facial_tension=0,
                       posture_unstable=False, fidgeting=False, speaking=True)
        for second in range(4)
    ])
    result = evaluate_session(session)
    assert result.overall_score == 100 and result.scored_dimensions == 5
    advice = LocalRuleAdvisor().review(result, resume_keywords=["MediaPipe"])
    assert [diagnostic.code for diagnostic in advice.segments[0].diagnostics] == ["steady"]
    assert len(advice.questions) == 7 and "MediaPipe" in advice.questions[0].prompt


def test_final_sampling_window_uses_the_same_upper_limit_and_clips_at_segment_end():
    session = _session(boundaries=((0, 1.4), (600, 601.5)), samples=[
        BehaviorSample(timestamp_s=0, gaze_away=False), BehaviorSample(timestamp_s=600, gaze_away=False),
    ])
    score = evaluate_session(session)
    assert [result.metrics["gaze_away"].observed_s for result in score.segments] == pytest.approx([1.4, 1.5])
    assert score.dimensions[Dimension.GAZE].observed_s == pytest.approx(2.9)
    assert score.dimensions[Dimension.GAZE].coverage == 1.0


def test_dropout_is_not_counted_as_a_continuous_pause():
    session = _session(boundaries=((0, 6),), samples=[
        BehaviorSample(timestamp_s=timestamp, speaking=timestamp in {0, 5}) for timestamp in (0, 1, 4, 5)
    ])
    result = evaluate_session(session).segments[0]
    assert result.metrics["speaking"].observed_s == 4.5
    assert result.longest_pause is None


def test_short_audio_dropout_is_bridged_without_becoming_valid_coverage():
    base = _session(boundaries=((0, 6),)).model_dump(mode="json")
    base["sample_period_s"] = 0.1
    for missing_ticks, expected in (({20, 21, 22}, (1.0, 4.0)), ({20, 21, 22, 23}, None)):
        base["samples"] = [{
            "timestamp_s": tick / 10,
            "speaking": tick < 10 or tick >= 40 if tick not in missing_ticks else None,
        } for tick in range(60)]
        result = evaluate_session(ScoringSession.model_validate(base)).segments[0]
        assert result.metrics["speaking"].observed_s == pytest.approx(6 - len(missing_ticks) / 10)
        if expected:
            assert (result.longest_pause.start_s, result.longest_pause.end_s) == expected
        else:
            assert result.longest_pause is None


def test_expression_scores_neutral_faces_without_low_smile_diagnostics():
    for smile, score in ((None, 80), (0.0, 80), (0.4, 80), (0.8, 83), (1.0, 85)):
        result = evaluate_session(_session(samples=[
            BehaviorSample(timestamp_s=second, facial_tension=0.2, smile_affinity=smile) for second in range(4)
        ]))
        expression = result.dimensions[Dimension.EXPRESSION]
        assert expression.score == score
        assert ("smile_affinity" in expression.signals) == (smile is not None and smile > 0.5)
        assert "smile_affinity" not in {item.code for item in LocalRuleAdvisor().review(result).segments[0].diagnostics}

    smile_only = evaluate_session(_session(samples=[
        BehaviorSample(timestamp_s=second, smile_affinity=0.8) for second in range(4)
    ]))
    assert smile_only.dimensions[Dimension.EXPRESSION].score is None


def test_long_pause_evidence_has_recording_times_and_ignores_start_end_silence():
    session = _session(boundaries=((0, 9),), samples=[
        BehaviorSample(timestamp_s=timestamp, speaking=timestamp in {1, 2, 6}) for timestamp in range(9)
    ])
    result = evaluate_session(session)
    segment = result.segments[0]
    assert segment.longest_pause.model_dump() == {"start_s": 3.0, "end_s": 6.0}
    assert segment.metrics["speaking"].value == pytest.approx(1 / 3)
    diagnostics = {item.code: item for item in LocalRuleAdvisor().review(result).segments[0].diagnostics}
    assert diagnostics["long_pause"].time_range == segment.longest_pause
    assert "3.0 秒" in diagnostics["long_pause"].evidence


def test_observed_silence_and_missing_audio_yield_different_diagnostics():
    for speaking, expected in ((False, "no_speech"), (None, "insufficient_coverage")):
        session = _session(samples=[BehaviorSample(timestamp_s=second, speaking=speaking) for second in range(4)])
        score = evaluate_session(session)
        assert score.overall_score is None
        assert score.segments[0].dimensions[Dimension.SPEECH].score is None
        diagnostics = LocalRuleAdvisor().review(score).segments[0].diagnostics
        assert diagnostics[0].code == expected


@pytest.mark.parametrize("broken", ["overlap", "wrong_mode", "duplicate_sample", "duplicate_segment"])
def test_invalid_timeline_inputs_are_rejected(broken):
    payload = _session(boundaries=((0, 1), (1, 2))).model_dump(mode="json")
    if broken == "overlap":
        payload["segments"][1]["start_s"] = 0.5
    elif broken == "wrong_mode":
        payload["mode"] = "interview"
    elif broken == "duplicate_segment":
        payload["segments"][1]["id"] = payload["segments"][0]["id"]
    else:
        payload["samples"] = [{"timestamp_s": 1}, {"timestamp_s": 1}]
    with pytest.raises(ValidationError):
        ScoringSession.model_validate(payload)


@pytest.mark.parametrize(("mode", "kind", "category"), [
    ("presentation", "slide", "defense"), ("interview", "question", "technical"),
    ("interview", "question", "hr"), ("interview", "question", "postgraduate"),
])
def test_workbench_scores_each_scene_and_returns_appropriate_questions(mode, kind, category):
    with TestClient(app) as client:
        page = client.get("/week2")
        assert page.status_code == 200 and "<title>StageLens 采样评分</title>" in page.text
        sample = client.get(f"/api/week2/sample/{mode}").json()
        sample["category"] = category
        response = client.post("/api/week2/evaluate", json=sample)
        assert response.status_code == 200
        result = response.json()
        assert [item["segment"]["kind"] for item in result["score"]["segments"]] == [kind, kind]
        assert result["score"]["scored_dimensions"] == 5
        assert result["advice"]["questions"][0]["id"] == f"{category}-resume-1"
        codes = [item["code"] for item in result["advice"]["segments"][1]["diagnostics"]]
        assert "long_pause" in codes
