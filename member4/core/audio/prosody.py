"""每个语音采样窗口仅保留响度和基频估计，不保存波形。"""
import numpy as np


def measure_voice(clip):
    """16 kHz 单声道。以归一化自相关筛除无稳定周期的噪声。"""
    if len(clip) < 800 or not np.isfinite(clip).all():
        return {}
    x = np.asarray(clip, dtype=float)
    x = x - x.mean()
    power = np.mean(x*x)
    if power < 1e-10:
        return {}
    result = {"level_db": round(float(10*np.log10(power)), 2)}
    size = 1 << (2*len(x)-1).bit_length()
    corr = np.fft.irfft(np.abs(np.fft.rfft(x, size))**2, size)
    lag = np.arange(40, 229)
    sums = np.r_[0., np.cumsum(x*x)]
    norm = np.sqrt(sums[-1-lag]*(sums[-1]-sums[lag]))
    score = corr[lag]/np.maximum(norm, 1e-12)
    peaks = np.flatnonzero((score[1:-1] > score[:-2]) & (score[1:-1] >= score[2:]))+1
    if peaks.size:
        good = peaks[score[peaks] >= max(.55, .9*score[peaks].max())]
        if good.size:
            result["pitch_hz"] = round(float(16000/lag[good[0]]), 2)
    return result
