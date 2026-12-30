"""本机 Paraformer 中文转写，按 VAD 语音组保留区间。"""
import json
from pathlib import Path
import re

import numpy as np
from member4.core.audio.video_voice import RATE, normalize

MODEL = Path(__file__).resolve().parents[2]/"models/paraformer"


def speech_ranges(mask, gap=.46):
    start = end = None
    for a,b in np.flatnonzero(np.diff(np.r_[False,mask,False])).reshape(-1,2):
        if start is not None and (a-end > gap*RATE or b-start > 13*RATE):
            yield start,end
            start = None
        if start is None:
            start = a
        while b-start > 15*RATE:
            yield start,start+12*RATE
            start += 12*RATE
        end = b
    if start is not None:
        yield start,end


def split_continuous_turns(track, ranges):
    """对长句首尾做声音比对，只有两侧稳定分离才在低能量处切开。"""
    from member4.core.audio.speakers import embeddings, same_voice_probability

    long_ranges = [(a, b) for a, b in ranges if b - a >= 4 * RATE]
    if not long_ranges:
        return ranges
    probes = []
    for a, b in long_ranges:
        probes.extend([(a/RATE, a/RATE + 1.6, ""), (b/RATE - 1.6, b/RATE, "")])
    vectors = embeddings(track, probes)
    cuts = {}
    for (a, b), left, right in zip(long_ranges, vectors[::2], vectors[1::2]):
        if not left.any() or not right.any() or same_voice_probability(left @ right) >= .15:
            continue
        centers = np.arange(a/RATE + .75, b/RATE - .74, .35)
        clips = [(t-.6, t+.6, "") for t in centers]
        local = embeddings(track, clips)
        contrast = local @ (left-right)
        # 最大化切点前归属左侧、切点后归属右侧的总相似度。
        index = int(np.argmax(np.cumsum(contrast))) + 1
        if index < 2 or len(centers)-index < 2:
            continue
        if contrast[:index].mean() < .2 or contrast[index:].mean() > -.2:
            continue
        middle = round((centers[index-1]+centers[index]) * RATE / 2)
        radius = round(.32 * RATE)
        wave = np.nan_to_num(track[middle-radius:middle+radius])
        power = np.mean(wave.reshape(-1, 320)**2, axis=1)
        cuts[a] = middle - radius + int(np.argmin(power))*320 + 160
    result = []
    for a, b in ranges:
        if a in cuts:
            result.append((a, cuts[a]))
            a = cuts[a]
        result.append((a, b))
    return result


def join_same_speaker(track, ranges):
    """短语间隔略长时，只有声音一致且整句长度可控才合并。"""
    from member4.core.audio.speakers import embeddings, meeting_probability
    probes = []
    for (a, b), (c, d) in zip(ranges, ranges[1:]):
        if .46 * RATE < c-b <= .8 * RATE and min(b-a, d-c) >= .8 * RATE and d-a <= 6*RATE:
            probes.extend([(max(a/RATE, b/RATE-2), b/RATE, ""),
                           (c/RATE, min(d/RATE, c/RATE+2), "")])
    if not probes:
        return ranges
    vectors = embeddings(track, probes)
    joins = {round(probes[i][0]*RATE) for i in range(1, len(probes), 2)
             if meeting_probability(vectors[i-1] @ vectors[i]) > .95}
    merged = []
    for a, b in ranges:
        if a in joins and merged and b-merged[-1][0] <= 6*RATE:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return merged


def voice_boundaries(track, mask):
    """在短间隔两侧声音差异明显时提前断句，同一人连续说话保留上下文。"""
    from member4.core.audio.speakers import embeddings
    ranges = list(speech_ranges(mask))
    try:
        ranges = join_same_speaker(track, split_continuous_turns(track, ranges))
    except (ImportError, OSError, ValueError, RuntimeError):
        return ranges
    probes = []
    gaps = []
    from member4.core.audio.speakers import short_turn_probability
    fine = list(speech_ranges(mask, .15))
    for (a, b), (c, d) in zip(fine, fine[1:]):
        # 极短间隙需双侧足够长，降低单词被截断的风险。
        minimum = .95 if c-b <= .25 * RATE else .65
        if not .15 * RATE < c-b <= .46 * RATE or min(b-a, d-c) < minimum * RATE:
            continue
        gaps.append((b, c))
        probes.extend([(max(a/RATE, b/RATE-1.6), b/RATE, ""),
                       (c/RATE, min(d/RATE, c/RATE+1.6), "")])
    if not probes:
        return ranges
    try:
        vectors = embeddings(track, probes)
    except (ImportError, OSError, ValueError, RuntimeError):
        return ranges
    changes = [(b, c) for (b, c), left, right in zip(gaps, vectors[::2], vectors[1::2])
               if left.any() and right.any() and
               (left @ right < .1 if c-b > .25*RATE else short_turn_probability(left @ right) < .005)]
    result = []
    for start, end in ranges:
        for b, c in changes:
            if start < b < c < end:
                result.append((start, b))
                start = c
        result.append((start, end))
    return result


def rerank(scores, vocab, pairs, weight=.05):
    """只在近似同分的两个汉字之间，使用原始左右邻字提供上下文。"""
    ids = [i for i, j, delta in scores]
    result = ids.copy()
    size = len(vocab)
    for pos, (first, second, delta) in enumerate(scores):
        if delta > 2 or not all(len(vocab[i]) == 1 and '一' <= vocab[i] <= '龥' for i in (first, second)):
            continue
        def support(token):
            left = pairs.get(ids[pos-1]*size+token, 0) if pos else 0
            right = pairs.get(token*size+ids[pos+1], 0) if pos+1 < len(ids) else 0
            return np.log1p(left) + np.log1p(right)
        if weight * (support(second) - support(first)) > delta:
            result[pos] = second
    return result


def transcribe(track, mask):
    import kaldi_native_fbank as knf
    import onnxruntime as ort
    if not mask.any():
        return []
    vocab = json.loads((MODEL/"tokens.json").read_text(encoding="utf8"))
    shift, scale = [np.fromstring(line.split("[")[1].split("]")[0],sep=" ",dtype="f")
                    for line in (MODEL/"am.mvn").read_text().splitlines() if "LearnRateCoef" in line]
    config = ort.SessionOptions()
    config.intra_op_num_threads = 3
    engine = ort.InferenceSession(str(MODEL/"model_quant.onnx"), config, providers=["CPUExecutionProvider"])
    opt = knf.FbankOptions()
    opt.frame_opts.dither = 0
    opt.frame_opts.window_type = "hamming"
    opt.mel_opts.num_bins = 80
    signal = np.nan_to_num(track)
    lines = []
    pair_path = MODEL / "aishell_pairs.npz"
    pairs = {}
    if pair_path.is_file():
        try:
            with np.load(pair_path) as pair_data:
                pairs = dict(pair_data["pairs"].tolist())
        except (ValueError, OSError, KeyError):
            pairs = {}
    ranges = voice_boundaries(track, mask)
    for index, (a, b) in enumerate(ranges):
        if b-a < RATE*.24:
            continue
        bank = knf.OnlineFbank(opt)
        # 给 VAD 延迟留出余量，同时避免带入上一位说话人的尾音。
        previous = ranges[index-1][1] if index else 0
        following = ranges[index+1][0] if index+1 < len(ranges) else len(signal)
        left = max(previous, a - round(.32 * RATE))
        right = min(following, b + round(.22 * RATE))
        clip = normalize(signal[left:right]) * 32768
        bank.accept_waveform(RATE, clip.tolist())
        bank.input_finished()
        x = np.array([bank.get_frame(i) for i in range(bank.num_frames_ready)],dtype="f")
        idx = np.arange(0,len(x),6)[:,None]+np.arange(-3,4)
        features = (x[idx.clip(0,len(x)-1)].reshape(-1,560)+shift)*scale
        logits, count = engine.run(None, {"speech":features[None], "speech_lengths":np.array([len(features)],"i")})
        rows = logits[0, :int(count[0])]
        if pairs:
            best = np.argpartition(rows, -2, axis=1)[:, -2:]
            scores = [(int(i), int(j), float(row[i]-row[j])) for row, (j, i) in zip(rows, best)]
            ids = rerank(scores, vocab, pairs)
        else:
            ids = rows.argmax(-1)
        text = " ".join(vocab[i] for i in ids if 2<i<len(vocab)-1)
        text = re.sub(r"(?<=[\u4e00-\u9fff]) +(?=[\u4e00-\u9fff])", "",text.replace("@@ ","")).strip()
        if text:
            lines.append((round(a/RATE,3),round(b/RATE,3),text))
    return lines
