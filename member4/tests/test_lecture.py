import numpy as np

from member4.backend.routes.review import ReportRequest, create_report
from member4.core.scoring.lecture import blocks, is_commentary
from member4.core.vision.projection import transitions


def test_teacher_guidance_excluded_from_score_and_coverage():
    parts = blocks([], 12, [0, 3, 9], ["首次陈述", "点评", "重新陈述"], "speech")
    parts[1]["split_method"] = "commentary"
    req = ReportRequest(session=dict(
        mode="interview", segments=parts, sample_period_s=1,
        samples=[dict(timestamp_s=t, gaze_away=3 <= t < 9, speaking=True) for t in range(12)]))
    result = create_report(req)
    assert result.score.segments[1].overall_score is None
    assert result.score.dimensions["gaze"].score == 73
    assert result.score.dimensions["gaze"].observed_s == 6
    assert result.score.dimensions["gaze"].coverage == 1
    assert not result.advice.segments[1].diagnostics


def test_only_feedback():
    lines = [(i,i+1,"我觉得你的文章不错，语言清晰") for i in range(8)]
    assert is_commentary(lines)
    assert not is_commentary([(0,1,"你的内容不错")])
    parts = blocks(lines, 8, [0], ["教师点评"], "commentary")
    req = ReportRequest(session=dict(mode="interview", segments=parts,
                        samples=[dict(timestamp_s=1, gaze_away=True)]))
    assert create_report(req).score.overall_score is None


def test_projection_assignment_and_no_screen():
    frames = [(i/2, np.zeros((180,320), np.uint8)) for i in range(60)]
    assert transitions(frames) == []
    parts = blocks([(1.9, 7, "项目设计")], 8, [0,2], ["第一页","第二页"], "projection")
    assert not parts[0]["answer_text"]
    assert parts[1]["answer_text"] == "项目设计"
    assert parts[1]["kind"] == "slide"
