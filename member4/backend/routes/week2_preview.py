"""成员四第 2 周的本地评分验收接口及双场景样例。"""

from fastapi import APIRouter

from member4.backend.routes.review import ReviewRequest, review_session
from member4.core.scoring.evaluator import BehaviorSample, Segment, SegmentKind, SessionMode

router = APIRouter(prefix="/api/week2", tags=["第 2 周验收"])
router.add_api_route("/evaluate", review_session, methods=["POST"], summary="计算五维评分和本地诊断")


@router.get("/sample/{mode}", summary="获取双场景合成样例")
def load_sample(mode: SessionMode) -> ReviewRequest:
    presentation = mode == SessionMode.PRESENTATION
    kind = SegmentKind.SLIDE if presentation else SegmentKind.QUESTION
    titles = ("项目概况", "实验与对比结果") if presentation else ("自我介绍", "介绍一次项目排障")
    segments = [
        Segment(id=f"{kind.value}-{index}", kind=kind, index=index, start_s=start, end_s=start + 8, title=title)
        for index, (start, title) in enumerate(zip((0, 8), titles), start=1)
    ]
    samples = []
    for frame in range(64):
        seconds = frame / 4
        second_segment = seconds >= 8
        samples.append(BehaviorSample(
            timestamp_s=seconds,
            gaze_away=9 <= seconds < 12.5,
            reading_down=second_segment if presentation else None,
            facial_tension=0.58 if second_segment else 0.12,
            posture_unstable=10 <= seconds < 12.5,
            fidgeting=12 <= seconds < 14,
            speaking=frame % 8 != 7 if not second_segment else not 9.5 <= seconds < 13,
        ))
    keywords = ["MediaPipe", "数据分析"] if presentation else ["Python", "PostgreSQL", "项目管理", "论文"]
    return ReviewRequest(mode=mode, segments=segments, samples=samples, sample_period_s=0.25, resume_keywords=keywords)
