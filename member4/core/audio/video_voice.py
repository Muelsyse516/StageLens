"""离线录像语音活动检测。所有位置以视频播放起点为基准。"""
from importlib.util import find_spec
from pathlib import Path

import numpy as np

RATE = 16000
STEP = 512


def normalize(samples):
    # 分位数抑制脉冲噪声的影响，保留段间相对音量。
    peak = np.percentile(np.abs(samples[::4]), 99.5)
    if peak < 1e-6:
        peak = np.max(np.abs(samples))
    return np.clip(samples * min(100., .65 / max(peak, 1e-6)), -1, 1).astype('f')


def speech_mask(samples):
    """32 ms Silero 窗，64 样本上下文。每条录像单独维护模型记忆。"""
    import onnxruntime as ort

    data = normalize(samples)
    model = Path(find_spec("silero_vad_lite").origin).parent / "data/silero_vad.onnx"
    config = ort.SessionOptions()
    config.intra_op_num_threads = config.inter_op_num_threads = 1
    engine = ort.InferenceSession(model.read_bytes(), config, providers=["CPUExecutionProvider"])
    padded = np.pad(data, (64, -len(data) % STEP))
    state = np.zeros((2, 1, 128), dtype='f')
    scores = []
    for start in range(0, len(data), STEP):
        probability, state = engine.run(None, {
            'input': padded[None, start:start+STEP+64], 'state': state, 'sr': np.array(RATE, dtype='int64')
        })
        scores.append(probability.item())
    energy = np.sqrt(np.mean(padded[64:].reshape(-1, STEP)**2, axis=1))
    # 每约 5 秒按非语音帧估计底噪。高置信语音不受强背景声门限压制。
    prob = np.array(scores)
    active = np.zeros(len(prob), dtype=bool)
    for i in range(0, len(prob), 156):
        window = slice(i, i+156)
        noise = energy[window][prob[window] < .15]
        floor = np.median(noise) if len(noise) else 0.
        for j in range(i, min(i+156, len(prob))):
            gate = .32 if j and active[j-1] else .55
            active[j] = prob[j] >= gate and energy[j] > .0001 and (
                energy[j] > 1.6 * floor or prob[j] > .85)
    # 去掉孤立脉冲，桥接语音内部不超过 160 ms 的断点。
    for flag, limit in [(True, 2), (False, 5)]:
        changes = np.flatnonzero(np.diff(np.r_[False, active == flag, False]))
        for start, end in changes.reshape(-1, 2):
            if end-start <= limit and (flag or start and end < len(active)):
                active[start:end] = not flag
    return np.repeat(active, STEP)[:len(data)]


def read_track(source, seconds):
    """按时间戳填入单声道 PCM，缺失音频以 NaN 标记。"""
    import av

    fmt = "matroska" if Path(source).suffix.lower() in {".webm", ".mkv"} else "mov"
    with av.open(source, format=fmt, options={"protocol_whitelist": "file,pipe"}) as container:
        if not container.streams.audio:
            return None
        track = np.full(round(seconds * RATE), np.nan, dtype='f')
        converter = av.AudioResampler(format="flt", layout="mono", rate=RATE)
        origin = (container.start_time or 0) / av.time_base
        cursor = 0
        def append(frame):
            nonlocal cursor
            start = cursor if frame.pts is None else round((float(frame.time) - origin)*RATE)
            cursor = start + frame.samples
            left, right = max(start, 0), min(cursor, len(track))
            if left < right:
                track[left:right] = frame.to_ndarray().reshape(-1)[left-start:right-start]
        for raw in container.decode(audio=0):
            for frame in converter.resample(raw):
                append(frame)
            if cursor >= len(track):
                break
        for frame in converter.resample(None):
            append(frame)
        return track if np.isfinite(track).any() else None
