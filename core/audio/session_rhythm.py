"""按回答独立结算，回到同一页时只累加已完成的统计。"""

from core.audio.rhythm import RhythmAnalyzer


class Rhythm:
    def __init__(self):
        self.analyzer = RhythmAnalyzer()
        self.duration = self.voiced = 0.0
        self.pauses = 0

    def feed(self, samples, rate):
        if rate != self.analyzer.sample_rate:
            raise ValueError("Expected 16 kHz PCM")
        before = self.analyzer.snapshot().long_pause_count
        return self.analyzer.process(samples).long_pause_count > before

    def finish(self):
        m = self.analyzer.finish()
        self.duration += m.duration_sec
        self.voiced += m.speech_ratio * m.duration_sec
        self.pauses += m.long_pause_count
        self.analyzer = RhythmAnalyzer()

    @property
    def count(self):
        return self.pauses + self.analyzer.snapshot().long_pause_count

    def stats(self):
        m = self.analyzer.snapshot()
        duration = self.duration + m.duration_sec
        voice = self.voiced + m.speech_ratio * m.duration_sec
        return {
            "rms": m.rms,
            "voice_ratio": round(voice / duration, 3) if duration else None,
            "long_pauses": self.count,
            "speech_ratio": m.speech_ratio if m.duration_sec else None,
            "long_pause_count": m.long_pause_count,
        }
