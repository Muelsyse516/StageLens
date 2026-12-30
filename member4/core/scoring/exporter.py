"""将已生成的复盘结果导出为可离线阅读的 HTML 或 Markdown。"""

from base64 import b64encode
from collections.abc import Callable
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote, urljoin

from pydantic import BaseModel, Field, model_validator

from member4.core.scoring.advisor import AdviceReport
from member4.core.scoring.evaluator import DIMENSION_LABELS, Dimension, Identifier, LocalImageURL, Seconds, Segment, SegmentKind, SessionMode, SessionScore


Jpeg = Annotated[str, Field(pattern=r"^/9j/[A-Za-z0-9+/]*={0,2}$", max_length=180000)]


class TimelineEvent(BaseModel):
    time_s: Seconds
    end_s: Seconds | None = None
    label: str = Field(min_length=1, max_length=200)
    segment_id: Identifier | None = None
    snapshot_url: LocalImageURL | None = None
    snapshot_jpeg: Jpeg | None = None
    pause_key: str | None = None

    @model_validator(mode="after")
    def validate_end(self):
        if self.end_s is not None and self.end_s < self.time_s:
            raise ValueError("事件结束时间不能早于开始时间。")
        return self


class ReportSnapshot(BaseModel):
    score: SessionScore
    advice: AdviceReport
    timeline: list[TimelineEvent]
    source: Literal["local", "openai"] = "local"
    notice: str = ""
    dimension_labels: dict[Dimension, str] = Field(default_factory=DIMENSION_LABELS.copy)
    recording_duration_s: Seconds | None = None


@dataclass(frozen=True)
class _ImageReference:
    label: str
    url: str


@dataclass(frozen=True)
class _ReportLine:
    text: str
    image: _ImageReference | None = None


_MAX_IMAGE_BYTES = 4 * 1024 * 1024
_MAX_EXPORT_IMAGE_BYTES = 24 * 1024 * 1024


def _segment_name(segment: Segment) -> str:
    unit = "段" if segment.time_window else "页" if segment.kind == SegmentKind.SLIDE else "题"
    return f"第 {segment.index} {unit}" + (f" · {segment.title}" if segment.title else "")


def _points(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}"


def _table(snapshot: ReportSnapshot) -> list[list[str]]:
    rows = [["分段", "综合分", *snapshot.dimension_labels.values()]]
    for name, summary in [("整场", snapshot.score), *[
        (_segment_name(segment.segment), segment) for segment in snapshot.score.segments
    ]]:
        parts = snapshot.score.segments if summary is snapshot.score else [summary]
        if parts and all(part.segment.split_method == "commentary" for part in parts):
            rows.append([name, "点评不计分", *(["—"] * len(snapshot.dimension_labels))])
            continue
        values = []
        for key in snapshot.dimension_labels:
            axis = summary.dimensions.get(key)
            values.append(f"{_points(axis.score)} ({axis.coverage:.0%})" + (f" · {axis.confidence}" if axis.confidence else "") if axis is not None else "—")
        rating = f" · {summary.confidence}" if summary.confidence else ""
        value = _points(summary.overall_score)
        rows.append([name, value + rating, *values])
    return rows


def _sections(snapshot: ReportSnapshot) -> list[tuple[str, list[_ReportLine]]]:
    timeline = []
    for event in snapshot.timeline:
        interval = f"{event.time_s:.1f} 秒" + (f"至 {event.end_s:.1f} 秒" if event.end_s is not None else "")
        image = _ImageReference("事件抓拍", event.snapshot_url) if event.snapshot_url else None
        if event.snapshot_jpeg:
            image = _ImageReference("事件抓拍", "data:image/jpeg;base64," + event.snapshot_jpeg)
        timeline.append(_ReportLine(f"{interval} · {event.label}", image))
    sections = [("录像时间轴", timeline)]

    advice_by_segment = {block.segment_id: block for block in snapshot.advice.segments}
    for result in snapshot.score.segments:
        segment = result.segment
        lines = []
        for key,detail in result.breakdown.items():
            lines.append(_ReportLine(snapshot.dimension_labels[key]+" · "+detail))
        for check in result.content_checks:
            lines.append(_ReportLine("内容核对 · "+check))
        if segment.insufficient_answer:
            lines.append(_ReportLine("考生实际发言不足 3 秒，不计算本段行为评分。"))
        if segment.prompt_text:
            lines.append(_ReportLine("候选题干 · " + segment.prompt_text))
        if segment.answer_text:
            label = "考生转写" if segment.speaker_turns is not None else "语音转写"
            lines.append(_ReportLine(label + " · " + segment.answer_text))
        if segment.speaker_turns:
            lines.append(_ReportLine("角色估计 · " + "，".join(
                f"{t.start_s:.1f}–{t.end_s:.1f} 秒 {t.role}" + (f"（声音 {t.speaker_id}）" if t.speaker_id else "")
                + (f"〔{t.lip_evidence}〕" if t.lip_evidence else "")
                for t in segment.speaker_turns)))
        if segment.page_image_url:
            lines.append(_ReportLine("课件页图", _ImageReference("对应课件页", segment.page_image_url)))
        block = advice_by_segment.pop(segment.id, None)
        if block is not None:
            lines.extend(_ReportLine(line) for line in block.observations)
            lines.extend(_ReportLine(f"{item.evidence} {item.action}") for item in block.diagnostics)
        if lines:
            sections.append((_segment_name(segment), lines))
    sections.extend((block.segment_id, [
        _ReportLine(f"{item.evidence} {item.action}") for item in block.diagnostics
    ]) for block in advice_by_segment.values())
    if snapshot.advice.questions:
        sections.append(("本地追问题单", [_ReportLine(question.prompt) for question in snapshot.advice.questions]))
    if snapshot.advice.practice_questions:
        sections.append(("本次练习题单", [_ReportLine(question.prompt) for question in snapshot.advice.practice_questions]))
    if snapshot.advice.enhanced_questions:
        sections.append(("外部模型补充追问", [_ReportLine(question.prompt) for question in snapshot.advice.enhanced_questions]))
    return sections


def _metadata(snapshot: ReportSnapshot) -> str:
    mode = "PPT 汇报与答辩" if snapshot.score.mode == SessionMode.PRESENTATION else "模拟面试"
    source = "本地规则与外部补充建议" if snapshot.source == "openai" else "本地规则"
    if all(s.segment.time_window for s in snapshot.score.segments):
        methods = {s.segment.split_method for s in snapshot.score.segments}
        mode = "录像按分钟分段"
        if "projection" in methods:
            mode = "投影画面变化分段 · 序号按录像出现顺序排列，页内动画也可能切段。远景或多人画面请核对识别对象。"
        elif "defense" in methods:
            mode = "现场答辩 · 按评委提问和学生回答分段，角色由本机估计"
        elif "commentary" in methods:
            mode = "教师点评参考 · 点评段仅保留转写，不计入学生评分"
        elif "prompt" in methods or "speech" in methods:
            mode = "录像按候选题分段" if "prompt" in methods else "录像按时间及语音边界分段"
            if any(s.segment.speaker_turns is not None for s in snapshot.score.segments):
                mode += " · 角色按声音与问答线索估计"
            else:
                mode += " · 语音使用混合音轨"
            mode += " · 内容提示仅依据词语和表达线索，不计分"
        mode += " · 视线和表情仅为动作估计，语音检测可能受背景声影响"
        if snapshot.score.weights:
            mode += " · V13 行为分，基础 70 分，按观测扣分，积极证据最多加 30 分。场景权重为" + "、".join(
                f"{snapshot.dimension_labels[k]} {v}%" for k,v in snapshot.score.weights.items())
            mode += "，按有效覆盖率调整权重。内容线索仅供核对"
        if any(t.lip_evidence for s in snapshot.score.segments for t in s.segment.speaker_turns or []):
            mode += " · 口型提示仅用于核对，不认定说话人身份或直接扣分"
        if any(s.segment.answer_only for s in snapshot.score.segments):
            mode += " · 已分离角色的自动分段仅统计考生回答区间，回答不足 3 秒不评分。行为分不代表回答正确性"
        if snapshot.score.scored_dimensions:
            mode += " · 高分表示检测到的行为问题较少，不代表答案质量、说服力或教师成绩"
            mode += " · 录像按有效覆盖率加权"
            if snapshot.score.subject_pending:
                mode += " · 多人录像的画面主体待核对，暂不计算个人总分"
            if snapshot.score.overall_score is None and snapshot.score.scored_dimensions < 3:
                mode += " · 有效维度不足三项，保留分项结果"
            if "rhythm_proxy" in snapshot.score.dimensions["speech"].signals:
                mode += " · 语音节奏参考公开演讲评分校准，非教师成绩"
    return f"{mode} · {source} · {snapshot.score.scored_dimensions}/5 维有评分"


def _markdown_text(text: str, *, table: bool = False) -> str:
    safe = escape(" ".join(text.split()), quote=False)
    safe = safe.replace("[", "&#91;").replace("]", "&#93;")
    return safe.replace("\\", "&#92;").replace("|", r"\|") if table else safe


def _reference_url(base_url: str, text: str) -> str:
    if text.startswith("data:image/jpeg;base64,"):
        return text
    return quote(urljoin(base_url, text), safe="/:?&=#%+-._~[]")


def _markdown_line(line: _ReportLine, base_url: str) -> str:
    text = _markdown_text(line.text)
    if line.image is not None:
        text += f" · [{line.image.label}](<{_reference_url(base_url, line.image.url)}>)"
    return f"- {text}"


def export_markdown(snapshot: ReportSnapshot, *, base_url: str = "") -> str:
    rows = _table(snapshot)
    rows.insert(1, ["---"] * len(rows[0]))
    lines = ["# StageLens 复盘报告", "", _markdown_text(_metadata(snapshot)), ""]
    if snapshot.notice:
        lines.extend([_markdown_text(snapshot.notice), ""])
    lines.extend("| " + " | ".join(_markdown_text(cell, table=True) for cell in row) + " |" for row in rows)
    lines.extend(["", _COVERAGE_NOTE, ""])
    for title, items in _sections(snapshot):
        lines.extend([f"## {_markdown_text(title)}", "", *(_markdown_line(item, base_url) for item in items), ""])
    return "\n".join(lines)


def _read_image(path: Path | None, limit: int) -> tuple[str, bytes] | None:
    if path is None or limit <= 0:
        return None
    try:
        with path.open("rb") as file:
            content = file.read(limit + 1)
    except OSError:
        return None
    if len(content) > limit:
        return None
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", content
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", content
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "image/webp", content
    return None


def _html_sections(
    snapshot: ReportSnapshot, base_url: str, resolve_image: Callable[[str], Path | None] | None,
) -> str:
    references: dict[str, tuple[int, str]] = {}
    backlinks: dict[int, list[str]] = {}
    sections = []
    for title, items in _sections(snapshot):
        rows = []
        for item in items:
            link = ""
            if item.image is not None:
                number, _ = references.setdefault(item.image.url, (len(references) + 1, item.image.label))
                targets = backlinks.setdefault(number, [])
                anchor = f"jump-{number}-{len(targets)+1}"
                targets.append(anchor)
                link = f" · <a id='{anchor}' href='#media-{number}'>{escape(item.image.label)} {number}</a>"
            rows.append(f"<li>{escape(item.text)}{link}</li>")
        sections.append(f"<section><h2>{escape(title)}</h2><ul>{''.join(rows)}</ul></section>")

    if references:
        budget = _MAX_EXPORT_IMAGE_BYTES
        figures = []
        for url, (number, label) in references.items():
            if url.startswith("data:image/jpeg;base64,"):
                returns = " · ".join(f"<a href='#{anchor}'>返回时间轴 {i}</a>"
                                     for i, anchor in enumerate(backlinks[number], 1))
                figures.append(f"<figure id='media-{number}'><figcaption>事件抓拍 {number}</figcaption>"
                               f"<img src='{url}' alt='事件抓拍 {number}'>"
                               f"{returns}</figure>")
                continue
            image = _read_image(resolve_image(url), min(_MAX_IMAGE_BYTES, budget)) if resolve_image else None
            if image is None:
                visual = f"<a href='{escape(_reference_url(base_url, url), quote=True)}'>打开原图</a>（需连接运行中的 StageLens）"
            else:
                media, content = image
                budget -= len(content)
                data_url = f"data:{media};base64,{b64encode(content).decode('ascii')}"
                visual = f"<img src='{data_url}' alt='{escape(label, quote=True)} {number}'>"
            figures.append(f"<figure id='media-{number}'><figcaption>{escape(label)} {number}</figcaption>{visual}</figure>")
        sections.append(f"<section><h2>关联图片</h2>{''.join(figures)}</section>")
    return "".join(sections)


_COVERAGE_NOTE = "括号内为有效覆盖率，分段间的空隙不计入。有效评分覆盖不足 50% 的维度不参与整场综合分。高、中、低表示评分依据的充分程度，综合考虑有效时长、覆盖率和角色区分情况。"


def export_html(
    snapshot: ReportSnapshot, *, base_url: str = "", resolve_image: Callable[[str], Path | None] | None = None,
) -> str:
    header, *rows = _table(snapshot)
    thead = "".join(f"<th scope='col'>{escape(cell)}</th>" for cell in header)
    tbody = "".join(
        f"<tr><th scope='row'>{escape(row[0])}</th>"
        + "".join(f"<td>{escape(cell)}</td>" for cell in row[1:]) + "</tr>" for row in rows
    )
    sections = _html_sections(snapshot, base_url, resolve_image)
    notice = f"<p>{escape(snapshot.notice)}</p>" if snapshot.notice else ""
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>StageLens 复盘报告</title>
<style>
body{{max-width:65rem;margin:2rem auto;padding:0 1rem;color:#17273e;font:1rem/1.65 system-ui,sans-serif}}
table{{width:100%;border-collapse:collapse}}th,td{{border:1px solid #d5dfea;padding:.45rem;text-align:left}}
thead{{background:#edf4fb}}h2{{margin-top:1.5rem}}.table{{overflow:auto}}
figure{{margin:1rem 0}}figcaption{{font-weight:650}}figure img{{display:block;max-width:100%;height:auto;margin-top:.4rem}}
</style></head><body><main><h1>StageLens 复盘报告</h1>
<p>{escape(_metadata(snapshot))}</p>{notice}
<div class="table"><table><thead><tr>{thead}</tr></thead><tbody>{tbody}</tbody></table></div>
<p>{_COVERAGE_NOTE}</p>{sections}</main></body></html>"""
