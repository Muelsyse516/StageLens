import numpy as np

from member4.core.audio.speakers import speaker_groups
from member4.core.audio.transcript import rerank
from member4.core.scoring.evaluator import ScoringSession, evaluate_session


def test_clusters_repeat_speakers_without_extra_short_ids():
    lines = [(3*i, 3*i+2, "") for i in range(6)] + [(18, 18.3, "")]
    vectors = np.vstack((np.eye(3), np.eye(3), np.zeros(3)))
    assert speaker_groups(lines, vectors) == [1, 2, 3, 1, 2, 3, None]


def test_context_respects_clear_tokens():
    vocab = ["甲", "乙", "丙"]
    assert rerank([(0, 1, 5), (1, 2, .1)], vocab, {2: 30}) == [0, 2]
    assert rerank([(0, 1, 5), (1, 2, 3)], vocab, {2: 300}) == [0, 1]


def test_repeated_interruptions_and_evidence():
    def score(gaps):
        return evaluate_session(ScoringSession(
            mode="interview", sample_period_s=1,
            segments=[dict(id="a", kind="question", time_window=True, index=1,
                           start_s=0, end_s=30)],
            samples=[dict(timestamp_s=i, speaking=i not in gaps, gaze_away=False,
                          fidgeting=False if i < 3 else None) for i in range(30)]))
    once = score({5, 6, 7})
    twice = score({5, 6, 7, 15, 16, 17})
    assert twice.dimensions["speech"].score < once.dimensions["speech"].score
    assert once.dimensions["speech"].confidence == "中"
    assert once.dimensions["gaze"].confidence == "高"
    assert once.dimensions["movement"].confidence == "缺测"
    assert once.confidence == "低"
