"""本地录像分析。仅保存进行中的进度，不持久化原片或报告。"""
import logging
from threading import Lock
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response, UploadFile

from member4.backend.routes.documents import local_upload, _RUNTIME, _cached_page
from member4.backend.routes.review import ReportRequest, capture_key, create_report
from member4.core.video_review import analyze_recording

router = APIRouter(prefix="/api/reports/video", tags=["录像分析"])
_busy = Lock()
_progress = {}


def capture_events(source, payload):
    """按事件中心取帧，优先保留手脸动作。缩略图随响应返回，不另存原片。"""
    import av
    import cv2
    import base64
    events = [e for e in create_report(payload).timeline if e.end_s is not None]
    if not events:
        return 0
    fmt = "matroska" if source.suffix.lower() in {".webm",".mkv"} else "mov"
    budget = 6 * 1024**2
    with av.open(str(source), format=fmt, options={"protocol_whitelist":"file,pipe"}) as container:
        stream = container.streams.video[0]
        origin = (container.start_time or 0)/av.time_base
        for event in sorted(events, key=lambda e: e.pause_key is not None)[:60]:
            target = origin + (event.time_s+event.end_s)/2
            try:
                container.seek(int(target / stream.time_base), stream=stream)
                for frame in container.decode(stream):
                    if frame.pts is None or frame.time < target-.015:
                        continue
                    if frame.time >= origin+event.end_s:
                        break
                    image = frame.to_ndarray(format="bgr24")
                    angle = int(getattr(frame,"rotation",0))%360
                    if angle:
                        import numpy as np
                        image = np.rot90(image, angle//90)
                    scale = min(1, 720/max(image.shape[:2]))
                    image = cv2.resize(image,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
                    ok, jpg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 77])
                    if ok and len(jpg) <= min(135000,budget):
                        payload.captures[capture_key(event)] = base64.b64encode(jpg).decode("ascii")
                        budget -= len(jpg)
                    break
            except (av.FFmpegError, cv2.error, ValueError):
                continue
    return len(events)-len(payload.captures)


def align_courseware(payload, preview_id):
    import base64
    import numpy as np
    import cv2
    from member4.core.vision.projection import page_vector, match_page
    parts = [s for s in payload.session.segments if s.split_method == "projection"]
    if not parts:
        return "未识别到稳定投影区域，未关联课件页。"
    pages = {}
    for page in range(1, 501):
        path = _cached_page(preview_id, page)
        if path is None:
            break
        image = cv2.imdecode(np.frombuffer(path.read_bytes(),np.uint8),cv2.IMREAD_GRAYSCALE)
        if image is not None and (v:=page_vector(image)) is not None:
            pages[page] = v
    count = 0
    for part in parts:
        key = f"{part.id}-{round(part.start_s*1000)}-{round(part.end_s*1000)}"
        if key not in payload.captures:
            continue
        buf = np.frombuffer(base64.b64decode(payload.captures[key]),np.uint8)
        shot = cv2.imdecode(buf,cv2.IMREAD_GRAYSCALE)
        if shot is not None and (page:=match_page(shot,pages)) is not None:
            part.page_image_url = f"/api/documents/courseware/{preview_id}/{page}.png"
            part.title += f" · 疑似课件第 {page} 页"
            count += 1
    return f"课件匹配 {count}/{len(parts)} 段，未确认的片段保留原录像截图。"


@router.get("/{job}")
def progress(job: UUID, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return _progress.get(job, {"percent": 0, "message": "正在向本机传输录像"})


@router.post("/{job}")
def analyze(job: UUID, file: UploadFile, response: Response, courseware: UUID | None = None):
    if not _busy.acquire(blocking=False):
        raise HTTPException(409, "本机正在分析另一段录像，请稍后再试。")
    try:
        response.headers["Cache-Control"] = "no-store"
        def update(percent, message):
            _progress[job] = dict(percent=percent, message=message)
        with local_upload(file, {".mp4", ".mov", ".webm", ".mkv", ".m4v"},
                          workspace=_RUNTIME, max_bytes=1024**3) as source:
            data, notes = analyze_recording(source, update)
            payload = ReportRequest.model_validate(data)
            update(99, "正在提取事件抓拍")
            missed = capture_events(source, payload)
            if courseware:
                try:
                    notes.append(align_courseware(payload, courseware))
                except (OSError, ValueError, RuntimeError):
                    notes.append("课件暂不可用，已保留录像分析。")
            if missed:
                notes.append(f"{missed} 个事件未能抓拍，请用原录像回放。")
            return dict(payload=payload.model_dump(exclude_none=True), notes=notes)
    except HTTPException:
        raise
    except (ImportError, FileNotFoundError) as exc:
        raise HTTPException(503, "缺少本地模型或录像分析依赖，请检查模型目录及录像分析依赖。") from exc
    except (ValueError, OSError, RuntimeError) as exc:
        logging.getLogger(__name__).warning("录像分析未完成 (%s)", type(exc).__name__)
        reason = str(exc) if type(exc) is ValueError and str(exc).startswith(("视频", "单次", "文件", "未读")) else "解码或分析失败，请检查录像是否完整，或转换为 MP4 后重试。"
        raise HTTPException(422, reason) from exc
    finally:
        _progress.pop(job, None)
        _busy.release()
