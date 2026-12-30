import numpy as np
import pytest
from member4.core.audio.speakers import classify, speaker_groups
from member4.core.audio.transcript import rerank
from member4.core.scoring.evaluator import ScoringSession, evaluate_session


def score(turns):
    return evaluate_session(ScoringSession(mode="interview",sample_period_s=1,
        segments=[dict(kind="question",index=1,id="s",start_s=0,end_s=12,
                       time_window=True,split_method="prompt",speaker_turns=[
                       dict(start_s=a,end_s=b,role=role) for a,b,role in turns])],
        samples=[dict(timestamp_s=i,speaking=True,gaze_away=i<6,
                      fidgeting=i<6,posture_unstable=i<6) for i in range(12)]))


def test_interviewer_visual_not_counted():
    result=score([(0,6,"提问方"),(6,12,"考生")])
    assert result.overall_score == 71.76
    assert result.dimensions["gaze"].observed_s==6
    assert result.dimensions["speech"].coverage==1


@pytest.mark.parametrize("turns", [[], [(0,12,"提问方")], [(0,1,"考生"),(10,11,"考生")]])
def test_short_answer_cannot_become_perfect_by_listening(turns):
    result=score(turns)
    assert result.overall_score is None
    assert result.segments[0].overall_score is None


def test_candidate_question_does_not_relabel_voice():
    lines=[(0,2,"请你介绍经历"),(3,6,"我叫小明"),(7,10,"我负责开发"),(11,14,"请问团队有多少人")]
    vectors=np.array([[1.,0.],[0.,1.],[0.,1.],[0.,1.]])
    assert classify(lines,vectors,[1,2,2,2])==["提问方","考生","考生","考生"]


def test_panel_video_personal_score_needs_subject_check():
    session=ScoringSession(mode="interview",sample_period_s=1,
        segments=[dict(kind="question",index=1,id="s",start_s=0,end_s=8,
                       time_window=True,split_method="defense",speaker_turns=[
                       dict(start_s=0,end_s=8,role="考生")])],
        samples=[dict(timestamp_s=i,speaking=True,gaze_away=False,fidgeting=False) for i in range(8)])
    pending=evaluate_session(session)
    assert pending.subject_pending and pending.overall_score is None
    assert pending.segments[0].overall_score is None
    session.segments[0].subject_confirmed=True
    confirmed=evaluate_session(session)
    assert not confirmed.subject_pending and confirmed.overall_score == 74.27


def test_less_language_bias():
    assert rerank([(0,1,4),(1,2,.7)],["甲","乙","丙"],{2:300})==[0,1]


def test_similar_speakers_keep_separate_centres():
    lines=[(3*i,3*i+2,"") for i in range(6)]
    vectors=np.array([[1.,0.],[.54,np.sqrt(1-.54**2)]]*3)
    assert speaker_groups(lines,vectors)==[1,2,1,2,1,2]
