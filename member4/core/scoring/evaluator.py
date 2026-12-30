"""按课件页或面试题聚合本地行为信号，并输出五维练习评分。"""

from enum import Enum
import re
from math import fsum
from typing import Annotated, Literal
from urllib.parse import unquote, urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from member4.core.scoring.question_bank import CustomQuestions, custom_question_set
from member4.core.scoring.recording import AudioSummary, RecordingInput, Touch


class SessionMode(str, Enum):
    PRESENTATION = "presentation"
    INTERVIEW = "interview"


class SegmentKind(str, Enum):
    SLIDE = "slide"
    QUESTION = "question"


class Dimension(str, Enum):
    GAZE = "gaze"
    EXPRESSION = "expression"
    POSTURE = "posture"
    MOVEMENT = "movement"
    SPEECH = "speech"


DIMENSION_LABELS = {
    Dimension.GAZE: "视线交流",
    Dimension.EXPRESSION: "表情自然度",
    Dimension.POSTURE: "体态稳定",
    Dimension.MOVEMENT: "小动作控制",
    Dimension.SPEECH: "语音节奏",
}
MIN_COVERAGE = 0.5
_TIME_EPSILON = 1e-7
_SIGNALS = ("gaze_away", "reading_down", "facial_tension", "smile_affinity", "posture_unstable", "fidgeting", "speaking")
_MAX_AUDIO_GAP_S = 0.3
_BODY_SIGNALS = ("tilted", "slouched", "swaying", "gesture_energy", "gesture_active")
PAUSE_PENALTY_S = 1.5
PAUSE_NOTICE_S = 2.0

Seconds = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Ratio = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _validate_local_image(url: str) -> str:
    path = unquote(urlsplit(url).path)
    if (not url.startswith("/") or url.startswith("//") or path.startswith("//") or "\\" in path
            or any(part in {"..", "."} for part in path.split("/"))
            or any(ord(character) < 32 for character in url + path)):
        raise ValueError("图片须使用本站的绝对路径，例如 /api/documents/courseware/…/1.png。")
    return url


LocalImageURL = Annotated[str, StringConstraints(max_length=1000), AfterValidator(_validate_local_image)]


class SpeakerTurn(BaseModel):
    lip_evidence: Literal["口型与语音同步", "口部活动较少", "证据不足"] | None = None
    lip_coverage: Ratio | None = None
    text: str | None = Field(default=None, max_length=2000)
    speaker_id: int | None = Field(default=None, ge=1, le=12)
    start_s: Seconds
    end_s: Seconds
    role: Literal["提问方", "考生", "待核对"]


class Segment(BaseModel):
    content_ratings: list[Annotated[int,Field(strict=True,ge=0,le=100)]] | None = Field(default=None,min_length=5,max_length=5)
    model_config = ConfigDict(extra="forbid")

    id: Identifier
    kind: SegmentKind
    index: int = Field(ge=1)
    start_s: Seconds
    end_s: Seconds
    title: str = ""
    time_window: bool = False
    speaker_turns: list[SpeakerTurn] | None = Field(default=None, max_length=5000)
    subject_confirmed: bool = False

    @property
    def needs_subject_check(self):
        return (self.answer_only and not self.subject_confirmed and not self.insufficient_answer
                and (self.split_method == "defense" or
                     len({t.speaker_id for t in self.speaker_turns if t.speaker_id}) >= 3))

    def answer_windows(self):
        """同一轮考生发言之间保留停顿，跨人切换不计入回答时间。"""
        if self.speaker_turns is None:
            return [(self.start_s, self.end_s)]
        windows = []
        continuing = False
        for turn in self.speaker_turns:
            if turn.role == "考生":
                if continuing:
                    windows[-1] = (windows[-1][0], turn.end_s)
                else:
                    windows.append((turn.start_s, turn.end_s))
            continuing = turn.role == "考生"
        return windows

    @property
    def answer_duration(self):
        return fsum(end - start for start, end in self.answer_windows())

    @property
    def answer_only(self):
        return self.time_window and self.split_method is not None and self.speaker_turns is not None

    @property
    def evaluation_duration(self):
        return self.answer_duration if self.answer_only else self.end_s - self.start_s

    @property
    def insufficient_answer(self):
        # 保留同一回答内的停顿计入节奏，但不能用停顿凑满作答时长。
        return self.answer_only and fsum(t.end_s-t.start_s for t in self.speaker_turns
                                         if t.role == "考生") < 3 - _TIME_EPSILON

    split_method: Literal["prompt", "speech", "projection", "commentary", "defense"] | None = None
    prompt_text: str = Field(default="",max_length=2000)
    answer_text: str = Field(default="",max_length=100000)
    pause_roles: dict[str, Literal["倾听", "思考", "发言中断"]] = Field(default_factory=dict, max_length=120)
    question_id: Identifier | None = None
    page_image_url: LocalImageURL | None = None

    @model_validator(mode="after")
    def validate_duration(self):
        if self.speaker_turns is not None:
            if not self.time_window:
                raise ValueError("说话人时间仅适用于录像分段。")
            previous = self.start_s
            for turn in self.speaker_turns:
                if not previous <= turn.start_s < turn.end_s <= self.end_s:
                    raise ValueError("发言时间应按顺序排列，并处于分段内。")
                previous = turn.end_s
        if self.end_s <= self.start_s:
            raise ValueError("分段结束时间须晚于开始时间。")
        if self.kind == SegmentKind.SLIDE and self.question_id is not None:
            raise ValueError("课件分段不能设置面试题 ID。")
        if self.kind == SegmentKind.QUESTION and self.page_image_url is not None:
            raise ValueError("课件页图须关联到课件分段。")
        return self


class BehaviorSample(BaseModel):
    """已校准和防抖的一帧状态。None 表示对应信号不可用。"""

    model_config = ConfigDict(extra="forbid")

    timestamp_s: Seconds
    gaze_away: bool | None = None
    reading_down: bool | None = None
    facial_tension: Ratio | None = None
    smile_affinity: Ratio | None = None
    posture_unstable: bool | None = None
    fidgeting: bool | None = None
    speaking: bool | None = None


class _AdaptedSample(BehaviorSample):
    pitch_hz: float | None = None
    level_db: float | None = None
    contact: Touch | None
    tilted: bool | None
    slouched: bool | None
    swaying: bool | None
    gesture_energy: Ratio | None
    gesture_active: bool | None


class ScoringSession(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: SessionMode
    segments: list[Segment] = Field(min_length=1)
    samples: list[BehaviorSample] = Field(default_factory=list)
    recording: RecordingInput | None = None
    sample_period_s: float = Field(default=0.1, gt=0, le=1, allow_inf_nan=False)
    custom_questions: CustomQuestions = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_timeline(self):
        kind = SegmentKind.SLIDE if self.mode == SessionMode.PRESENTATION else SegmentKind.QUESTION
        if any(segment.kind != kind for segment in self.segments):
            raise ValueError("PPT 排练须使用 slide 分段，面试须使用 question 分段。")
        if len({segment.id for segment in self.segments}) != len(self.segments):
            raise ValueError("同一场练习的分段 ID 须唯一。")
        segments = sorted(self.segments, key=lambda segment: segment.start_s)
        if any(left.end_s > right.start_s for left, right in zip(segments, segments[1:])):
            raise ValueError("同一场练习的分段时间不能重叠。")
        if len({sample.timestamp_s for sample in self.samples}) != len(self.samples):
            raise ValueError("同一时间点只能提供一条行为采样。")
        if self.recording:
            if self.samples:
                raise ValueError("录像数据与已转换采样只能提交一种。")
            by_id = {s.id: s for s in segments}
            for frame in self.recording.frames:
                target = by_id.get(frame.segment_id)
                if target is None or not target.start_s <= frame.timestamp_ms / 1000 < target.end_s:
                    raise ValueError("录像采样的时间与分段 ID 不匹配。")
            for key, audio in self.recording.audio_summaries.items():
                target = by_id.get(key)
                if target is None or abs(audio.duration_sec - (target.end_s - target.start_s)) > 0.021:
                    raise ValueError("音频终值必须来自对应分段的完整录音，切题时请重建分析器。")
                if audio.longest_pause_sec > audio.duration_sec:
                    raise ValueError("停顿不能超过该段录音时长。")
        if self.custom_questions:
            if self.mode != SessionMode.INTERVIEW:
                raise ValueError("自填题单用于模拟面试。")
            questions = custom_question_set(self.custom_questions)
            aligned = []
            for segment in self.segments:
                if segment.index > len(questions):
                    raise ValueError(f"第 {segment.index} 题超出自填题单范围。")
                question = questions[segment.index - 1]
                if segment.question_id and segment.question_id != question.id:
                    raise ValueError(f"第 {segment.index} 题的题号与题目 ID 不一致。")
                aligned.append(segment.model_copy(update={"question_id": question.id, "title": question.prompt}))
            self.segments = aligned
        return self


class TimeRange(BaseModel):
    start_s: float
    end_s: float


class Metric(BaseModel):
    value: float | None
    observed_s: float
    coverage: float


class DimensionScore(BaseModel):
    score: float | None
    observed_s: float
    coverage: float
    signals: tuple[str, ...]
    confidence: str = ""


class ScoreSummary(BaseModel):
    subject_pending: bool = False
    dimensions: dict[Dimension, DimensionScore]
    overall_score: float | None
    scored_dimensions: int
    confidence: str = ""


class ContactEvent(TimeRange):
    kind: Touch


class PauseEvent(TimeRange):
    role: str
    confirmed: bool


class SegmentScore(ScoreSummary):
    content_score: float | None = None
    breakdown: dict[str,str] = Field(default_factory=dict)
    content_checks: list[str] = Field(default_factory=list)
    segment: Segment
    metrics: dict[str, Metric]
    longest_pause: TimeRange | None
    pauses: list[PauseEvent] = Field(default_factory=list)
    contacts: list[ContactEvent] = Field(default_factory=list)
    audio_summary: AudioSummary | None = None


class SessionScore(ScoreSummary):
    scoring_version: Literal["v13"] = "v13"
    weights: dict[str,int] = Field(default_factory=dict)
    mode: SessionMode
    segments: list[SegmentScore]


class _Observations:
    def __init__(self, adapted=False):
        signals = _SIGNALS + _BODY_SIGNALS if adapted else _SIGNALS
        self.duration = dict.fromkeys(signals, 0.0)
        self.weighted = dict.fromkeys(signals, 0.0)
        self.contacts: list[ContactEvent] = []
        self.longest_pause: TimeRange | None = None
        self.gaps = []
        self.voice_windows = []
        self._audio_end: float | None = None
        self._pause_start: float | None = None
        self._heard_voice = False
        self.tensions, self.smiles, self.voice = [], [], []
        self.focus_run = self.clean_run = self.steady_run = self.focus_returns = 0
        self.runs = {}
        self.previous_end = None
        self.away_start = None

    def add(self, sample: BehaviorSample, start_s: float, end_s: float) -> None:
        duration = end_s - start_s
        if self.previous_end is None or start_s-self.previous_end > _TIME_EPSILON:
            self.runs.clear()
            self.away_start = None
        self.previous_end = end_s
        if sample.facial_tension is not None:
            self.tensions.append(sample.facial_tension)
        if sample.smile_affinity is not None:
            self.smiles.append(sample.smile_affinity)
        if sample.speaking:
            self.voice.append((getattr(sample,"pitch_hz",None),getattr(sample,"level_db",None)))
        focused = sample.gaze_away is False and sample.reading_down is False
        if sample.gaze_away or sample.reading_down:
            if self.away_start is None:
                self.away_start = start_s
        else:
            if focused and self.away_start is not None and .5<=start_s-self.away_start<=2:
                self.focus_returns += 1
            self.away_start = None
        for attr,yes in (("focus_run",focused),("clean_run",sample.fidgeting is False),
                         ("steady_run",sample.posture_unstable is False)):
            self.runs[attr]=self.runs.get(attr,0)+duration if yes else 0
            setattr(self,attr,max(getattr(self,attr),self.runs[attr]))
        if isinstance(sample, _AdaptedSample) and sample.contact:
            last = self.contacts[-1] if self.contacts else None
            if last and last.kind == sample.contact and abs(last.end_s - start_s) <= _TIME_EPSILON:
                last.end_s = end_s
            else:
                self.contacts.append(ContactEvent(kind=sample.contact, start_s=start_s, end_s=end_s))
        for name in self.duration:
            value = getattr(sample, name)
            if value is not None:
                self.duration[name] += duration
                self.weighted[name] += float(value) * duration

        if sample.speaking is None:
            return
        if self._audio_end is None or start_s - self._audio_end > _MAX_AUDIO_GAP_S + _TIME_EPSILON:
            self._heard_voice = False
            self._pause_start = None
        self._audio_end = end_s

        if sample.speaking:
            self.voice_windows.append((start_s,end_s))
            if self._pause_start is not None:
                if start_s-self._pause_start >= PAUSE_NOTICE_S-1e-7:
                    self.gaps.append((self._pause_start,start_s))
                longest = self.longest_pause
                if longest is None or start_s - self._pause_start > longest.end_s - longest.start_s:
                    self.longest_pause = TimeRange(start_s=self._pause_start, end_s=start_s)
            self._heard_voice = True
            self._pause_start = None
        elif sample.speaking is False and self._heard_voice and self._pause_start is None:
            self._pause_start = start_s


def _coverage(observed_s: float, duration_s: float) -> float:
    return round(min(1.0, observed_s / duration_s), 9) if duration_s > 0 else 0.


def _dimension(metrics: dict[str, Metric], *components: tuple[str, float, float]) -> DimensionScore:
    usable = [component for component in components if metrics[component[0]].coverage >= MIN_COVERAGE]
    if not usable:
        observed = max((metrics[name] for name, _, _ in components), key=lambda metric: metric.observed_s)
        return DimensionScore(score=None, observed_s=observed.observed_s, coverage=observed.coverage, signals=())

    observed = min((metrics[name] for name, _, _ in usable), key=lambda metric: metric.observed_s)
    score = fsum(weight * quality for _, weight, quality in usable) / fsum(weight for _, weight, _ in usable)
    return DimensionScore(
        score=round(100 * score, 2), observed_s=observed.observed_s, coverage=observed.coverage,
        signals=tuple(name for name, _, _ in usable),
    )


def _sample_score(dimensions, video):
    scores = [d.score for d in dimensions.values() if d.score is not None]
    # 手工录入的单项练习允许独立计分，录像总分仅由行为量表计算。
    return (None if video or not scores else round(fsum(scores) / len(scores), 2)), len(scores)


def calibrated_rhythm(quality, text, seconds):
    """将流畅度和填充词代理值映射到公开演讲评分尺度，仅用于足量录像。"""
    if seconds < 15 or len(re.findall(r"[一-龥]", text)) < 30:
        return None
    # 仅统计明确的语气填充，不匹配“那个、就是”等有实际语义的词。
    count = len(re.findall(r"[呃嗯唔]+", text))
    filler_quality = max(0., 1 - count * 5 / seconds)
    estimate = .91598426 * quality + .03800525 * filler_quality - .03066005
    # 代理量不能直接视作人工 MOS，限制其对本地行为评分的影响，不为静音加分。
    return max(0., min(quality, (estimate + quality) / 2))


def evidence_level(dimensions, parts):
    """以观测时长、覆盖和角色不确定性标记数据充分程度。"""
    turns = [turn for part in parts for turn in part.speaker_turns or []]
    uncertain = sum(t.end_s-t.start_s for t in turns if t.role == "待核对")
    total = sum(t.end_s-t.start_s for t in turns)
    mixed = any(p.time_window and p.speaker_turns is None for p in parts)
    for key, axis in dimensions.items():
        if axis.score is None:
            axis.confidence = "缺测"
        elif axis.observed_s < 5 or axis.coverage < .65:
            axis.confidence = "低"
        elif axis.observed_s < 20 or axis.coverage < .85:
            axis.confidence = "中"
        else:
            axis.confidence = "高"
        if key == Dimension.SPEECH and axis.score is not None:
            if total and uncertain / total > .2:
                axis.confidence = "低"
            elif (mixed or uncertain > .05 * total) and axis.confidence == "高":
                axis.confidence = "中"
    usable = [v.confidence for v in dimensions.values() if v.score is not None]
    if not usable:
        return "缺测"
    if len(usable) < 4 or usable.count("低") >= 2:
        return "低"
    return "高" if len(usable) == 5 and usable.count("高") >= 4 and "低" not in usable else "中"


def classify_pauses(segment, observations):
    def voiced(a,b):
        return fsum(max(0., min(y,b)-max(x,a)) for x,y in observations.voice_windows)
    for start,end in observations.gaps:
        role = segment.pause_roles.get(str(round(start*1000)))
        confirmed = bool(role)
        if not confirmed:
            if end-start <= 2.5:
                role = "思考"
            elif min(voiced(start-2,start), voiced(end,end+2)) >= 1.2-1e-7:
                role = "发言中断"
            else:
                role = "待核对"
        yield PauseEvent(start_s=start, end_s=end, role=role, confirmed=confirmed)


def _score_segment(segment: Segment, observations: _Observations, audio: AudioSummary | None = None) -> SegmentScore:
    duration = segment.evaluation_duration
    answer_duration = segment.answer_duration
    metrics = {}
    for name, observed_s in observations.duration.items():
        value = observations.weighted[name] / observed_s if observed_s else None
        eligible = answer_duration if name == "speaking" else duration
        metrics[name] = Metric(value=value, observed_s=observed_s,
                               coverage=_coverage(observed_s, eligible) if eligible else 0)

    pause = observations.longest_pause
    pause_seconds = pause.end_s - pause.start_s if pause else 0.0
    speaking = metrics["speaking"]
    metrics["longest_pause_s"] = speaking.model_copy(update={
        "value": pause_seconds if speaking.value else None,
    })
    if audio:
        speaking = metrics["speaking"] = Metric(value=audio.speech_ratio, observed_s=duration, coverage=1)
    voice_quality = min(1.0, (speaking.value or 0.0) / 0.6)
    pauses = list(classify_pauses(segment, observations)) if segment.time_window else []
    if segment.time_window:
        # 仅人工确认的倾听和思考可从评分分母剔除，原始发声率始终保留。
        neutral = fsum(p.end_s-p.start_s for p in pauses if p.confirmed and p.role != "发言中断")
        active = max(.001, speaking.observed_s-neutral)
        ratio = min(1., (speaking.value or 0.) * speaking.observed_s / active)
        # 60% 发声率得该项 85%，至 80% 逐渐饱和。
        voice_quality = min(1., .85 * ratio / .6, .85 + .75 * (ratio - .6))
        interruptions = [max(0., p.end_s-p.start_s-PAUSE_PENALTY_S) * (1 if p.confirmed else .5)
                         for p in pauses if p.role == "发言中断"]
        longest = max(interruptions, default=0.)
        extra = (fsum(interruptions)-longest) * min(.5, 30 / active)
        pause_seconds = PAUSE_PENALTY_S + longest + extra
    pause_quality = max(0.0, 1.0 - max(0.0, pause_seconds - PAUSE_PENALTY_S) / 3.5)
    # 仅有整段汇总时无法区分末尾静音与句中停顿，不凭空给停顿满分。
    pause_metric = metrics["longest_pause_s"]
    quality = (0.6 * voice_quality + 0.4 * pause_quality
               if pause_metric.value is not None and pause_metric.coverage >= MIN_COVERAGE else voice_quality)
    speech = _dimension(metrics, ("speaking", 1, quality))
    if segment.time_window and speech.score is not None and segment.split_method != "commentary":
        mapped = calibrated_rhythm(quality, segment.answer_text, speaking.observed_s)
        if mapped is not None:
            speech.score = round(mapped * 100, 2)
            speech.signals = (*speech.signals, "rhythm_proxy")
    if not speaking.value or (segment.speaker_turns is not None and speaking.observed_s < 3):
        speech = speech.model_copy(update={"score": None, "signals": ()})

    expression = _dimension(metrics, ("facial_tension", 1, 1 - (metrics["facial_tension"].value or 0)))
    smile = metrics["smile_affinity"]
    # 表情张力提供基准分，已观测到的自然微笑只提供有限加分。
    if expression.score is not None and smile.coverage >= MIN_COVERAGE and smile.value is not None:
        bonus = 10 * max(0.0, smile.value - 0.5)
        enhanced = round(min(100.0, expression.score + bonus), 2)
        if enhanced > expression.score:
            expression = expression.model_copy(update={"score": enhanced, "signals": (*expression.signals, "smile_affinity")})

    dimensions = {
        Dimension.GAZE: _dimension(
            metrics, ("gaze_away", 0.65, 1 - (metrics["gaze_away"].value or 0)),
            ("reading_down", 0.35, 1 - (metrics["reading_down"].value or 0)),
        ),
        Dimension.EXPRESSION: expression,
        Dimension.POSTURE: _dimension(metrics, ("posture_unstable", 1, 1 - (metrics["posture_unstable"].value or 0))),
        Dimension.MOVEMENT: _dimension(metrics, ("fidgeting", 1, 1 - (metrics["fidgeting"].value or 0))),
        Dimension.SPEECH: speech,
    }
    if segment.time_window:
        movement = dimensions[Dimension.MOVEMENT]
        if movement.score is not None and observations.contacts:
            # 原有时长占比保留，叠加每分钟反复发生及持续超过两秒的接触。
            excess = fsum(max(0., e.end_s-e.start_s-2) for e in observations.contacts)
            minutes = max(.5, movement.observed_s/60)
            penalty = min(15., (1.5 * max(0, len(observations.contacts)-1) + .5 * excess) / minutes)
            movement.score = round(max(0., movement.score-penalty), 2)
    overall, count = _sample_score(dimensions, segment.time_window)
    if segment.needs_subject_check or (segment.answer_only and count < 3):
        overall = None
    return SegmentScore(
        subject_pending=segment.needs_subject_check,
        confidence=evidence_level(dimensions, [segment]),
        segment=segment, metrics=metrics, dimensions=dimensions, longest_pause=pause,
        contacts=observations.contacts, audio_summary=audio, pauses=pauses,
        overall_score=overall, scored_dimensions=count,
    )


def evaluate_session(session: ScoringSession) -> SessionScore:
    """将采样窗口与分段求交，并按有效时长汇总每段及整场评分。"""
    from member4.core.scoring import rubric
    period = session.sample_period_s
    profile = "presentation" if session.mode == SessionMode.PRESENTATION or any(
        s.split_method=="defense" for s in session.segments) else "interview"
    if session.recording:
        ends = {s.id: s.end_s for s in session.segments}
        stream = ((_AdaptedSample(**data), ends[key]) for key, data in session.recording.observations(period))
    else:
        stream = ((sample, float("inf")) for sample in sorted(session.samples, key=lambda s: s.timestamp_s))
    windows = []
    for sample, end in stream:
        if windows:
            prev, limit = windows[-1]
            windows[-1] = (prev, min(limit, sample.timestamp_s))
        windows.append((sample, min(end, sample.timestamp_s + 1.5 * period)))

    segments = []
    first = 0
    for segment in sorted(session.segments, key=lambda item: item.start_s):
        while first < len(windows) and windows[first][1] <= segment.start_s:
            first += 1
        observations = _Observations(adapted=session.recording is not None)
        if segment.split_method == "commentary" or segment.insufficient_answer:
            segments.append(_score_segment(segment, observations))
            continue
        answers = segment.answer_windows()
        window_index = 0
        cursor = first
        while cursor < len(windows) and windows[cursor][0].timestamp_s < segment.end_s:
            sample, end_s = windows[cursor]
            start = max(segment.start_s, sample.timestamp_s)
            end = min(segment.end_s, end_s)
            if segment.speaker_turns is not None:
                while window_index < len(answers) and answers[window_index][1] <= start:
                    window_index += 1
                # 同一个采样可能横跨多个发言边界。手工分段仍保留全程视觉。
                i = window_index
                while i < len(answers) and answers[i][0] < end:
                    left, right = answers[i]
                    if start < left and not segment.answer_only:
                        observations.add(sample.model_copy(update={"speaking": None}), start, left)
                    observations.add(sample, max(start, left), min(end, right))
                    start = min(end, right)
                    i += 1
                if start < end and not segment.answer_only:
                    observations.add(sample.model_copy(update={"speaking": None}), start, end)
            else:
                observations.add(sample, start, end)
            cursor += 1
        audio = session.recording.audio_summaries.get(segment.id) if session.recording else None
        segments.append(_score_segment(segment, observations, audio if segment.speaker_turns is None else None))
        if segment.time_window:
            rubric.apply(segments[-1],observations,profile)

    # 只汇总被评估的分段，未纳入评分的录像空隙不参与覆盖率分母。
    rated = [s for s in segments if s.segment.split_method != "commentary"]
    duration = fsum(score.segment.evaluation_duration for score in rated)
    dimensions = {}
    for key in Dimension:
        separate = [segment.dimensions[key] for segment in rated]
        usable = [axis for axis in separate if axis.score is not None]
        observed = fsum(axis.observed_s for axis in usable)
        eligible = fsum(s.segment.answer_duration for s in rated) if key == Dimension.SPEECH else duration
        if observed and eligible and _coverage(observed, eligible) >= MIN_COVERAGE:
            score = round(fsum(axis.score * axis.observed_s for axis in usable) / observed, 2)
        else:
            score = None
            if not usable:
                observed = fsum(axis.observed_s for axis in separate)
            usable = []
        dimensions[key] = DimensionScore(
            score=score, observed_s=observed, coverage=_coverage(observed, eligible) if eligible else 0,
            signals=tuple(dict.fromkeys(signal for axis in usable for signal in axis.signals)),
        )
    video = any(s.segment.time_window for s in rated)
    overall, count = _sample_score(dimensions, video)
    if video:
        overall = rubric.weighted(dimensions,rubric.WEIGHTS[profile])
    # 局部维度仍逐项展示，自动分析录像不足三维时不发布整场总分。
    pending = any(s.subject_pending for s in rated)
    if pending:
        overall = None
    return SessionScore(mode=session.mode, segments=segments, dimensions=dimensions, subject_pending=pending,
                        weights=rubric.WEIGHTS[profile] if video else {},
                        confidence=evidence_level(dimensions, [s.segment for s in rated]),
                        overall_score=overall, scored_dimensions=count)
