import numpy as np
import pytest

from member4.core.audio.prosody import measure_voice
from member4.core.scoring.evaluator import ScoringSession, evaluate_session
from member4.core.scoring.rubric import WEIGHTS, weighted


def example(**changes):
    part=dict(kind="question",index=1,id="s",start_s=0,end_s=20,split_method="prompt",
              time_window=True,prompt_text="介绍项目",answer_text="我参与项目并负责它的设计"*6,
              speaker_turns=[dict(start_s=0,end_s=20,role="考生")])
    part.update(changes)
    return evaluate_session(ScoringSession(mode="interview",
        segments=[part],sample_period_s=.1,
        samples=[dict(timestamp_s=i/10,speaking=True,reading_down=False,gaze_away=False,
                      facial_tension=0,fidgeting=False,posture_unstable=False) for i in range(200)]))


def test_pitch_and_gain():
    wave=np.sin(np.arange(1600)*2*np.pi*200/16000)
    a,b=measure_voice(wave),measure_voice(.1*wave)
    assert a["pitch_hz"]==b["pitch_hz"]==pytest.approx(200,abs=3)
    assert a["level_db"]-b["level_db"]==pytest.approx(20,abs=.1)
    assert not measure_voice(np.zeros(1600))
    assert not measure_voice(np.full(1600,np.nan))


def test_stillness_and_no_pause_do_not_award_full_credit():
    new=example()
    assert new.overall_score < 100
    assert new.dimensions["movement"].score==80
    assert "汉字/分钟" in new.segments[0].breakdown["speech"]
    assert new.overall_score==weighted(new.dimensions,WEIGHTS["interview"])
    assert new.overall_score!=weighted(new.dimensions,WEIGHTS["presentation"])
    assert "reference_score" not in new.model_dump()


def test_content_is_not_behavior():
    result=example(content_ratings=[100,80,60,40,20])
    assert result.segments[0].content_score==70
    assert result.overall_score==example().overall_score
    with pytest.raises(ValueError):
        example(content_ratings=[101]*5)


def test_defense_and_missing_data():
    panel=example(split_method="defense")
    assert panel.weights==WEIGHTS["presentation"]
    assert panel.subject_pending and panel.overall_score is None
    assert example(speaker_turns=[]).overall_score is None
    assert example(split_method="commentary").overall_score is None


@pytest.mark.parametrize("obsolete", [{"scoring_version": "v12"}, {"member2": {}}])
def test_removed_session_inputs_are_not_silently_accepted(obsolete):
    from pydantic import ValidationError

    with pytest.raises(ValidationError) as exc:
        ScoringSession(mode="interview", segments=[dict(
            kind="question", index=1, id="s", start_s=0, end_s=10
        )], **obsolete)
    assert exc.value.errors()[0]["type"] == "extra_forbidden"
