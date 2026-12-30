"""按本地发言区间比较口部开合与语音包络，不推断人脸身份。"""
import numpy as np


def evidence(lips, energy):
    x, y = np.asarray(lips, float), np.asarray(energy, float)
    valid = np.isfinite(x) & np.isfinite(y)
    coverage = float(valid.mean()) if len(x) else 0.
    unknown = "证据不足"
    if coverage < .7 or valid.sum() < 15:
        return unknown, coverage
    spread = np.ptp(np.percentile(x[valid], [10,90]))
    if spread < .025:
        return "口部活动较少", coverage
    if spread < .06 or np.std(y[valid]) < 2:
        return unknown, coverage
    def correlation(lag):
        a = x[max(0,-lag):len(x)-max(0,lag)]
        b = y[max(0,lag):len(y)-max(0,-lag)]
        keep = np.isfinite(a) & np.isfinite(b)
        if keep.sum()<9 or min(a[keep].std(), b[keep].std()) < 1e-6:
            return 0.
        return np.corrcoef(a[keep], b[keep])[0,1]
    near = max(correlation(k) for k in (-1,0,1,2))
    far = np.median([abs(correlation(k)) for k in (-6,-5,5,6)])
    return ("口型与语音同步" if near >= .45 and near-far >= .2 else unknown), coverage


def annotate(segments, frames, anchors, track, mask):
    if track is None or mask is None:
        return
    times = np.array([f.timestamp_ms / 1000 for f in frames])
    lips = np.full(len(times), np.nan)
    energy = lips.copy()
    for i,(f,a) in enumerate(zip(frames,anchors)):
        if not a or getattr(a,"aperture",None) is None or (f.body and f.body.face_touch_type):
            continue
        start = f.timestamp_ms*16
        clip = track[start:start+1600]
        if len(clip)<800 or not np.isfinite(clip).all():
            continue
        lips[i] = a.aperture
        energy[i] = 10*np.log10(1e-10+np.mean(clip**2))
    for part in segments:
        for turn in part.get("speaker_turns") or []:
            a,b = turn["start_s"],turn["end_s"]
            l,r = times.searchsorted([a,b])
            voice = mask[round(a*16000):round(b*16000)]
            result,cov = evidence(lips[l:r],energy[l:r])
            turn["lip_coverage"] = round(cov,3)
            turn["lip_evidence"] = result if voice.size and voice.mean()>.45 else "证据不足"
