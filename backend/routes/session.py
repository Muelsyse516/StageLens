import asyncio
import json
import re
import shutil
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from typing import Annotated
from uuid import uuid4

from fastapi import (
    APIRouter,
    Form,
    HTTPException,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, Response, StreamingResponse

from backend.routes.settings import read
from backend.schemas import DATA, Command, Kind, Mode, Segment
from backend.ws_manager import Session
from core.documents.parser import keywords, parse
from core.scoring.advisor import advise
from core.scoring.evaluator import Stats, scores

router = APIRouter()
sessions = {}
gate = RLock()


def lookup(sid):
    if sid not in sessions:
        raise HTTPException(404, "未知会话")
    return sessions[sid]


@router.post("/api/session/init")
def init(
    mode: Annotated[Mode, Form()],
    interview_type: Annotated[Kind, Form()] = "tech",
    role: str = Form("", max_length=100),
    questions: str = Form("", max_length=5000),
    file: UploadFile | None = None,
):
    sid = uuid4().hex
    folder = DATA / sid
    ppt = mode == "presentation"
    if ppt and not file:
        raise HTTPException(422, "请上传 PDF 或 PPTX")
    folder.mkdir(parents=True)
    pages = []
    notice = None
    try:
        if file:
            ext = Path(file.filename or "").suffix.lower()
            if ext not in ((".pdf", ".pptx") if ppt else (".pdf",)):
                raise HTTPException(415, "文件类型不支持")
            raw = file.file.read(30_000_001)
            if len(raw) > 30_000_000:
                raise HTTPException(413, "文件超过30MB")
            with TemporaryDirectory() as temp:
                source = Path(temp) / ("input" + ext)
                source.write_bytes(raw)
                pages = parse(source, folder, not ppt)
        if ppt:
            segments = [
                Segment(
                    index=i,
                    label=f"P{i + 1}",
                    text=t,
                    keywords=keywords(t),
                    image_url=f"/media/{sid}/{i}.png",
                )
                for i, t in enumerate(pages)
            ]
        else:
            items = [q.strip() for q in questions.splitlines() if q.strip()]
            if len(items) > 50:
                raise HTTPException(422, "最多50题")
            if not items:
                items, notice = advise(
                    read(),
                    "interview",
                    {
                        "kind": interview_type,
                        "role": role,
                        "keywords": keywords(" ".join(pages)),
                    },
                )
            segments = [
                Segment(index=i, label=f"Q{i + 1}", text=t) for i, t in enumerate(items)
            ]
    except Exception as e:
        shutil.rmtree(folder, ignore_errors=True)
        if isinstance(e, HTTPException):
            raise
        raise HTTPException(
            422, "解析失败，请检查文件、页数和 Office 环境，或另存为 PDF 上传"
        ) from e
    s = Session(folder, mode, segments)
    s.category = (
        "defense"
        if ppt
        else {"tech": "technical", "grad": "postgraduate", "hr": "hr"}[interview_type]
    )
    s.operations = RLock()
    s.base = len(segments)
    with gate:
        sessions[sid] = s
    return {"session_id": sid, "segments": segments, "notice": notice}


@router.post("/api/session/{sid}/qa")
def qa(sid: str):
    s = lookup(sid)
    with s.operations:
        if s.mode != "presentation" or s.phase != "running":
            raise HTTPException(409, "请先开始汇报")
        if not s.qa:
            with s.lock:

                def priority(i):
                    seconds = s.stats[i].seconds + (
                        s.elapsed() - s.timeline[-1]["start"] if i == s.index else 0
                    )
                    return max(0, seconds - s.target / s.base), len(s.segments[i].text)

                page = max(range(s.base), key=priority)
                topic = s.segments[page].text.strip()[:80] or "本页图示"
            items, s.qa_notice = advise(
                read(), "qa", {"page": page + 1, "topic": topic}
            )
            with s.lock:
                for i, t in enumerate(items):
                    seg = Segment(index=s.base + i, label=f"QA{i + 1}", text=t)
                    s.qa.append(seg)
                    s.segments.append(seg)
                    s.stats.append(Stats())
        return {"segments": s.qa, "notice": s.qa_notice}


@router.post("/api/session/{sid}/finish")
def finish(sid: str):
    s = lookup(sid)
    with s.operations:
        if s.report:
            return s.report
        with s.lock:
            if s.phase not in ("running", "stopped", "finishing"):
                raise HTTPException(409, "尚未开始")
            if s.phase == "running":
                s.mark()
            s.phase = "finishing"
            s.stop.set()
        while s.thread.is_alive() and not s.media_closed.wait(0.1):
            pass
        for i, interval in enumerate(s.timeline, 1):
            interval["segment_id"] = f"s{i}"
        rows = [
            stat.row(seg, s.target / s.base if i < s.base else 60)
            for i, (seg, stat) in enumerate(zip(s.segments, s.stats))
        ]
        notice = None
        if len(rows) <= 20:
            tips, notice = advise(read(), "report", {"rows": rows, "mode": s.mode})
            for r, tip in zip(rows, tips):
                if tip != r["advice"]:
                    r["advice"] += " " + tip
        video = s.folder / "video.mp4"
        report = {
            "session_id": sid,
            "mode": s.mode,
            "scores": scores(rows),
            "segments": rows,
            "timeline": s.timeline,
            "events": s.events,
            "video_url": f"/media/{sid}/video.mp4"
            if video.exists() and video.stat().st_size
            else None,
            "warnings": sorted(s.warnings),
            "notice": notice,
        }
        save_review(s, report)
        (s.folder / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
        )
        s.report = report
        s.phase = "finished"
        return report


def save_review(s, report):
    """保留每次作答的时间区间，包括返回同一题的情况。"""
    segments = []
    for interval in s.timeline:
        seg = s.segments[interval["segment_index"]]
        if interval["end"] <= interval["start"]:
            continue
        segments.append(
            {
                "id": interval["segment_id"],
                "index": seg.index + 1,
                "kind": "slide" if s.mode == "presentation" else "question",
                "title": f"{seg.label} · {seg.text[:160]}",
                "page_image_url": seg.image_url,
                "start_s": interval["start"],
                "end_s": interval["end"],
            }
        )
    duration = s.timeline[-1]["end"]
    payload = {
        "session": {
            "mode": s.mode,
            "category": s.category,
            "segments": segments,
            "samples": s.samples,
            "sample_period_s": 0.1,
        },
        "events": [
            {
                "time_s": min(event["timestamp"], duration),
                "label": event["message"],
                "snapshot_url": event["image_url"],
            }
            for event in s.events
        ],
        "recording_duration_s": duration,
        "video_url": report["video_url"],
        "warnings": report["warnings"],
        "rows": report["segments"],
    }
    temp = s.folder / "review.tmp"
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf8"
    )
    temp.replace(s.folder / "review.json")
    s.samples.clear()


@router.get("/api/session/{sid}/review")
def saved_review(sid: str):
    if not re.fullmatch("[0-9a-f]{32}", sid):
        raise HTTPException(404, "无效的练习编号")
    path = DATA / sid / "review.json"
    if not path.is_file():
        raise HTTPException(404, "复盘数据不存在或尚未生成")
    return FileResponse(
        path, media_type="application/json", headers={"Cache-Control": "no-store"}
    )


@router.get("/api/session/{sid}/export")
def export(sid: str, format: str = "md"):
    if format not in ("md", "html"):
        raise HTTPException(422, "仅支持 md 或 html")
    r = lookup(sid).report
    if not r:
        raise HTTPException(409, "请先结束演练")
    lines = ["# StageLens 演练复盘", r["mode"], "## 五维评分"]
    lines.extend(
        f"- {k}  {v if v is not None else '未采集'}" for k, v in r["scores"].items()
    )
    lines.append("## 分段建议")
    lines.extend("- " + x["advice"] for x in r["segments"])
    lines.append("## 事件时间轴")
    lines.extend(
        f"- {x['timestamp']} 秒  {r['segments'][x['segment_index']]['label']}  {x['message']}"
        for x in r["events"]
    )
    body = escape("\n\n".join(lines))
    if format == "html":
        body = (
            '<meta charset="utf-8"><title>StageLens</title><pre style="white-space:pre-wrap;font:18px/1.6 sans-serif">'
            + body
            + "</pre>"
        )
    return Response(
        body,
        media_type="text/html" if format == "html" else "text/markdown",
        headers={"Content-Disposition": f"attachment; filename=report.{format}"},
    )


@router.get("/media/{sid}/{name}")
def media(sid: str, name: str):
    if (
        not re.fullmatch("[0-9a-f]{32}", sid)
        or not re.fullmatch(r"(?:[0-9]+\.png|event-[0-9]+\.jpg|video\.mp4)", name)
        or not (DATA / sid / name).is_file()
    ):
        raise HTTPException(404)
    return FileResponse(DATA / sid / name)


def current():
    with gate:
        return next(
            (
                s
                for s in sessions.values()
                if s.thread and s.thread.is_alive() and not s.media_closed.is_set()
            ),
            None,
        )


@router.get("/api/video/feed")
async def feed(overlay: bool = True):
    s = current()
    if not s:
        raise HTTPException(409, "请先校准或开始排练")

    async def stream():
        while not s.stop.is_set():
            frame = s.overlay if overlay else s.preview
            if frame:
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
            await asyncio.sleep(0.05)

    return StreamingResponse(
        stream(), media_type="multipart/x-mixed-replace; boundary=frame"
    )


@router.websocket("/ws/session/{sid}")
async def live(ws: WebSocket, sid: str):
    s = sessions.get(sid)
    if not s or ws.headers.get("origin", "").split("://")[-1] not in (
        "",
        ws.headers.get("host"),
    ):
        await ws.close(code=1008)
        return
    await ws.accept()
    s.clients += 1
    try:
        while s.phase != "finished":
            try:
                cmd = Command.model_validate_json(
                    await asyncio.wait_for(ws.receive_text(), 0.1)
                )
                with gate:
                    if current() not in (None, s):
                        raise ValueError("设备正被其他会话使用")
                    s.command(cmd)
            except TimeoutError:
                pass
            except ValueError as e:
                await ws.send_json({"error": str(e)[:160]})
            await ws.send_json(s.state())
    except WebSocketDisconnect:
        pass
    finally:
        s.clients -= 1
        with s.lock:
            if not s.clients and s.phase in ("ready", "calibrating", "running"):
                if s.phase == "running":
                    s.mark()
                    s.phase = "stopped"
                else:
                    s.phase = "finished"
                s.stop.set()
