"""按实际解码时间分析录像。仅使用本地模型，不调用外部服务。"""

from pathlib import Path
from uuid import uuid4
from contextlib import ExitStack
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from member4.core.audio.video_voice import RATE, read_track, speech_mask

from member4.core.audio.prosody import measure_voice
from member4.core.scoring.recording import Frame, AudioFrame
from member4.core.scoring.content import split_video
from member4.core.vision.recording_pose import RecordingPose, Motion

from member4.core.vision.video_face import create_detector, measure, confirm_contact, smooth_contacts, calibrate_gaze

MAX_SECONDS = 1800


def attach_audio(frames, segments, track, voiced=None):
    if track is None:
        return {}
    valid = np.isfinite(track)
    if voiced is None:
        voiced = speech_mask(np.nan_to_num(track))
    summaries = {}
    for frame in frames:
        start = frame.timestamp_ms*16
        right = min(len(track), start+1600)
        seen = valid[start:right]
        if seen.size and seen.mean() >= .8:
            speaking = bool(voiced[start:right][seen].mean() >= .35)
            voice = measure_voice(track[start:right]) if speaking else {}
            frame.audio = AudioFrame(speaking=speaking, **voice)
    return summaries


def analyze_voice(path, seconds):
    track = read_track(str(path),seconds)
    if track is None:
        return None,None,[],None
    mask = speech_mask(np.nan_to_num(track))
    try:
        from member4.core.audio.transcript import transcribe
        return track,mask,transcribe(track,mask),None
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning("离线转写不可用 (%s)",type(exc).__name__)
        return track,mask,[],"中文转写不可用，请检查本地 Paraformer 模型。已保留语音节奏和行为评分。"


def active_picture(image):
    """录屏中的竖屏视频常有对称黑边，忽略上下播放器浮层。"""
    height, width = image.shape[:2]
    if width <= height:
        return image
    strip = image[height//5:4*height//5:8, ::4]
    active = np.flatnonzero((strip.max(axis=2) > 18).mean(axis=0) > .12)
    if not active.size:
        return image
    left = int(active[0])*4
    right = width - (int(active[-1])+1)*4
    if min(left, right) < .14*width or abs(left-right) > .035*width:
        return image
    border = min(left, right) // 16 * 16
    if width-2*border < .32*height:
        return image
    return np.ascontiguousarray(image[:, border:width-border])


def analyze_recording(path, progress=lambda *_: None, detector_factory=RecordingPose):
    import av
    import cv2

    path = Path(path)
    session_id = uuid4().hex
    frames = []
    anchors = []
    previews = []
    notes = []
    progress(1, "正在检查音视频轨道")
    with ExitStack() as stack:
        container = stack.enter_context(av.open(str(path), options={"protocol_whitelist":"file,pipe"},
                                                format="matroska" if path.suffix.lower() in {".webm",".mkv"} else "mov"))
        if not container.streams.video:
            raise ValueError("文件没有可分析的视频轨道。")
        stream = container.streams.video[0]
        origin = (container.start_time or 0)/av.time_base
        duration = (container.duration or 0)/av.time_base
        if duration > MAX_SECONDS or stream.width*stream.height > 4096*2160:
            raise ValueError("单次最多分析 30 分钟、4096 × 2160 像素的录像。")
        detector = stack.enter_context(detector_factory())
        face_model = stack.enter_context(create_detector())
        workers = stack.enter_context(ThreadPoolExecutor(max_workers=3))
        audio_job = workers.submit(analyze_voice,path,duration) if duration >= .2 else None
        stream.thread_type = "AUTO"
        analyzer = Motion()
        next_ms = count = 0
        last_end = 0
        for raw in container.decode(video=0):
            t = float(raw.time)-origin if raw.pts is not None else count/float(stream.average_rate or 30)
            count += 1
            if t > MAX_SECONDS or raw.width*raw.height > 4096*2160:
                raise ValueError("视频超出分析范围，请缩短或降低分辨率。")
            last_end = t + (float(raw.duration * raw.time_base) if raw.duration else 1/float(stream.average_rate or 30))
            ms = round(t*1000)
            if ms < next_ms:
                continue
            next_ms = (ms//100+1)*100
            image = raw.to_ndarray(format="bgr24")
            if max(image.shape[:2]) > 1280:
                scale = 1280/max(image.shape[:2])
                image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            rotation = int(getattr(raw, "rotation", 0)) % 360
            if rotation:
                image = np.ascontiguousarray(np.rot90(image, rotation//90))
            if not previews or ms//500 > previews[-1][0]*2:
                thumb = cv2.resize(image, (320, 180), interpolation=cv2.INTER_AREA)
                previews.append((ms//500 / 2, cv2.cvtColor(thumb, cv2.COLOR_BGR2GRAY)))
            image = active_picture(image)
            aspect = image.shape[1]/image.shape[0]
            face_job = workers.submit(measure, face_model, image, ms)
            options = {"executor":workers} if isinstance(detector,RecordingPose) else {}
            detection = detector.detect(image, timestamp_ms=ms, **options)
            anchor, face = face_job.result()
            key = f"time-{ms//60000+1}"
            frame = Frame(session_id=session_id,segment_id=key,timestamp_ms=ms,face=face,
                          body=analyzer.measure(detection,ms,aspect))
            confirm_contact(frame, detection, anchor, aspect)
            frames.append(frame)
            anchors.append(anchor)
            if len(frames)%25 == 1:
                progress(min(88, 3+int(85*t/(duration or MAX_SECONDS))), f"正在分析人脸、体态和手势 · {t:.0f} 秒")
        if not frames or last_end < .2:
            raise ValueError("未读到足够的视频帧。")
        if stream.frames and count < stream.frames:
            if (stream.frames-count) > max(2, float(stream.average_rate or 30)*.2):
                raise ValueError("视频中途解码中断，请重新导出。")
            notes.append(f"文件标注 {stream.frames} 帧，实际解码 {count} 帧，已按有效画面结束。")
    progress(90, "正在对齐语音转写与动作")
    track,mask,lines,warning = audio_job.result() if audio_job and duration>=last_end-.001 else analyze_voice(path,last_end)
    if warning:
        notes.append(warning)
    if track is not None:
        track = track[:round(last_end*RATE)]
    if track is None:
        notes.append("无可用音轨，语音不参与评分。")
    else:
        indices = np.flatnonzero(np.isfinite(track[::-1])[:RATE])
        if len(indices) and indices[0] < .2*RATE:
            last_end = min(last_end, (len(track)-indices[0])/RATE)
            frames = [f for f in frames if f.timestamp_ms < last_end*1000]
        if not np.isfinite(track[:round(last_end*RATE)]).all():
            notes.append("音轨有缺口，缺失时段不计作停顿。")
    from member4.core.vision.projection import transitions
    from member4.core.scoring.lecture import special_segments
    cuts = transitions(previews)
    try:
        special = special_segments(track, lines, last_end, cuts)
    except (ImportError, OSError, ValueError, RuntimeError):
        special = []
    segments = special or split_video(lines, last_end)
    if special:
        if segments[0]["kind"] == "slide":
            notes.append(f"检测到 {len(cuts)} 个投影变化点，动画可能被识别为翻页。")
        if any(s["split_method"] == "commentary" for s in segments):
            notes.append("教师点评作为参考转写，已排除在学生行为评分之外。")
        if any(s.get("speaker_turns") for s in segments):
            notes.append("已按声音区分陈述、指导或答辩提问，请核对角色。")
    elif lines and track is not None:
        from member4.core.audio.speakers import assign_roles
        try:
            separated = assign_roles(track, lines, segments)
        except (ImportError, OSError, ValueError, RuntimeError):
            separated = False
        notes.append("已按声音和问答线索区分考生与提问方，请核对角色。" if separated else
                     "说话人线索不足或模型不可用，语音使用混合音轨。")
    starts = [seg["start_s"] for seg in segments]
    for frame in frames:
        frame.segment_id = segments[bisect_right(starts,frame.timestamp_ms/1000)-1]["id"]
    smooth_contacts(frames)
    from member4.core.audio.lip_sync import annotate
    annotate(segments, frames, anchors, track, mask)
    calibrate_gaze(frames,anchors)
    summaries = attach_audio(frames, segments, track, mask)
    hits = sum(seg.get("title", "").startswith("候选题") for seg in segments)
    if not special:
        notes.append(f"转写 {len(lines)} 个语音片段，识别 {hits} 个带后续语音的候选题，请核对题干。" if any(seg.get("prompt_text") for seg in segments) else
                     "没有可靠切题提示，已按时间和语音边界分段。")
    progress(98, "正在汇总分段数据")
    mode = "presentation" if segments[0]["kind"] == "slide" else "interview"
    return dict(session=dict(mode=mode, segments=segments, sample_period_s=.1,
                recording=dict(frames=[f.model_dump(exclude_none=True) for f in frames], audio_summaries=summaries)),
                recording_duration_s=max(last_end, duration)), notes
