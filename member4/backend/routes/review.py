"""处理本地复盘、可选 API 增强及报告导出。"""

from bisect import bisect_right
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from member4.backend.routes.documents import resolve_courseware_image
from member4.backend.routes.settings import AISettingsFileError, settings_store
from member4.core.scoring.advisor import AdviceReport, Advisor, AdvisorUnavailable, ExternalReviewContext, LocalRuleAdvisor, OpenAIAdvisor
from member4.core.scoring.evaluator import DIMENSION_LABELS, Dimension, ScoringSession, SessionScore, evaluate_session
from member4.core.scoring.exporter import Jpeg, ReportSnapshot, TimelineEvent, export_html, export_markdown
from member4.core.scoring.recording import TOUCH_NAMES
from member4.core.scoring.question_bank import CustomQuestions, Question, QuestionCategory, build_question_set, custom_question_set


class ReviewRequest(ScoringSession):
    category: QuestionCategory | None = None
    resume_keywords: list[Annotated[str, Field(max_length=80)]] = Field(default_factory=list, max_length=24)


class ReviewResult(BaseModel):
    dimension_labels: dict[Dimension, str]
    score: SessionScore
    advice: AdviceReport


class ReportRequest(BaseModel):
    captures: dict[str, Jpeg] = Field(default_factory=dict, max_length=60)
    session: ReviewRequest
    use_external: bool = False
    events: list[TimelineEvent] = Field(default_factory=list)
    external_context: ExternalReviewContext | None = None
    recording_duration_s: Annotated[float, Field(gt=0, allow_inf_nan=False)] | None = None


router = APIRouter(tags=["排练复盘"])
practice_router = APIRouter(prefix="/api/practice", tags=["练习题单"])
_LOCAL: Advisor = LocalRuleAdvisor()


class QuestionRequest(BaseModel):
    category: QuestionCategory = QuestionCategory.TECHNICAL
    keywords: list[Annotated[str, Field(max_length=80)]] = Field(default_factory=list, max_length=24)
    custom_questions: CustomQuestions = Field(default_factory=list)


@practice_router.post("/questions", summary="校验自填题单或生成本地练习题")
def create_questions(request: QuestionRequest) -> list[Question]:
    if request.custom_questions:
        if request.category == QuestionCategory.DEFENSE:
            raise HTTPException(status_code=422, detail="自填题单用于模拟面试。")
        return custom_question_set(request.custom_questions)
    return build_question_set(request.category, request.keywords)


def review_session(session: ReviewRequest) -> ReviewResult:
    score = evaluate_session(session)
    try:
        advice = _LOCAL.review(score, category=session.category, resume_keywords=session.resume_keywords)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    advice.practice_questions = custom_question_set(session.custom_questions)
    if all(s.time_window for s in session.segments):
        advice.questions = []
    _remove_practiced(advice)
    return ReviewResult(dimension_labels=DIMENSION_LABELS, score=score, advice=advice)


def _remove_practiced(advice: AdviceReport) -> None:
    practiced = {item.prompt for item in advice.practice_questions}
    advice.questions = [q for q in advice.questions if q.prompt not in practiced]


def capture_key(event):
    return f"{event.segment_id}-{round(event.time_s*1000)}-{round(event.end_s*1000)}"


@router.post("/review", summary="生成复盘，必要时降级至本地建议")
def create_report(request: ReportRequest) -> ReportSnapshot:
    review = review_session(request.session)
    last_segment_end = review.score.segments[-1].segment.end_s
    if request.recording_duration_s is not None and request.recording_duration_s < last_segment_end:
        raise HTTPException(status_code=422, detail="录像时长不能短于最后一个分段的结束时间。")
    duration = request.recording_duration_s if request.recording_duration_s is not None else last_segment_end
    if any((event.end_s if event.end_s is not None else event.time_s) > duration for event in request.events):
        raise HTTPException(status_code=422, detail="时间轴事件超出录像时长或末段结束时间。")

    segments = [result.segment for result in review.score.segments]
    offsets = [segment.start_s for segment in segments]
    timeline = []
    for event in request.events:
        index = bisect_right(offsets, event.time_s) - 1
        segment_id = segments[index].id if index >= 0 and event.time_s < segments[index].end_s else None
        if event.segment_id and event.segment_id != segment_id:
            raise HTTPException(status_code=422, detail="事件时间与所关联分段不一致。")
        timeline.append(event.model_copy(update={"segment_id": segment_id}))

    for segment in segments:
        unit = "段" if segment.time_window else "页" if segment.kind == "slide" else "题"
        label = f"开始第 {segment.index} {unit}"
        if segment.split_method in {"projection", "commentary", "defense"}:
            label = segment.title[:180] or label
        timeline.append(TimelineEvent(time_s=segment.start_s, label=label, segment_id=segment.id,
                        end_s=segment.end_s if segment.split_method == "projection" else None))
    for result in review.score.segments:
        for event in result.contacts:
            timeline.append(TimelineEvent(
                time_s=event.start_s, end_s=event.end_s, segment_id=result.segment.id,
                label=f"{TOUCH_NAMES[event.kind]} · {event.end_s - event.start_s:.2f} 秒",
            ))
    for block in review.advice.segments:
        for item in block.diagnostics:
            if item.time_range is not None:
                timeline.append(TimelineEvent(
                    time_s=item.time_range.start_s, end_s=item.time_range.end_s, label=item.evidence,
                    pause_key=str(round(item.time_range.start_s*1000)) if item.code == "voice_gap" else None,
                    segment_id=block.segment_id,
                ))

    for event in timeline:
        if event.end_s is not None:
            key = capture_key(event)
            if key in request.captures:
                event.snapshot_jpeg = request.captures[key]
    snapshot = ReportSnapshot(
        score=review.score, advice=review.advice, timeline=sorted(timeline, key=lambda event: event.time_s),
        dimension_labels=review.dimension_labels, recording_duration_s=request.recording_duration_s,
    )
    if not request.use_external:
        return snapshot

    try:
        settings = settings_store.read()
    except AISettingsFileError:
        snapshot.notice = "本地 AI 配置无法读取，已使用本地诊断。"
        return snapshot
    if not settings.enabled or settings.api_key is None or not settings.model:
        snapshot.notice = "外部 AI 尚未启用或配置不完整，已使用本地诊断。"
        return snapshot

    advisor: Advisor = OpenAIAdvisor(
        base_url=settings.base_url, api_key=settings.api_key.get_secret_value(), model=settings.model,
        local=_LOCAL, context=request.external_context, practice_questions=review.advice.practice_questions,
    )
    try:
        snapshot.advice = advisor.review(
            review.score, category=request.session.category, resume_keywords=request.session.resume_keywords,
        )
    except AdvisorUnavailable as error:
        snapshot.notice = str(error)
        return snapshot

    _remove_practiced(snapshot.advice)
    has_external_tips = any(
        item.code == "external_practice_tip" for block in snapshot.advice.segments for item in block.diagnostics
    )
    if snapshot.advice.enhanced_questions or has_external_tips:
        snapshot.source = "openai"
        if not snapshot.advice.enhanced_questions:
            snapshot.notice = "已保留外部练习建议，追问沿用本地题单。"
    else:
        snapshot.notice = "外部模型已响应，本次沿用本地规则和题单。"
    return snapshot


@router.post("/export/{format}", summary="导出当前复盘快照")
def download_report(format: Literal["html", "md"], snapshot: ReportSnapshot, request: Request) -> Response:
    # 导出已展示的结果，无需重新评分或再次访问模型服务。
    base_url = str(request.base_url)
    if format == "html":
        images = getattr(request.app.state, "report_export_images", {})

        def resolve_image(url: str) -> Path | None:
            return resolve_courseware_image(url) or images.get(urlsplit(url).path)

        content, mime_type = export_html(snapshot, base_url=base_url, resolve_image=resolve_image), "text/html"
    else:
        content, mime_type = export_markdown(snapshot, base_url=base_url), "text/markdown"
    return Response(content, media_type=mime_type, headers={
        "Content-Disposition": f'attachment; filename="StageLens-review.{format}"',
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })
