from collections import Counter

from core.audio.session_rhythm import Rhythm


class Stats:
    def __init__(self):
        self.seconds = 0.0
        self.frames = Counter()
        self.audio = Rhythm()
        self.touches = 0

    def sample(self, m):
        f = self.frames
        f["n"] += 1
        if m.get("gaze_state") is not None:
            f["eye"] += m["gaze_state"] == "looking_camera"
            f["down"] += m["gaze_state"] == "looking_down"
            f["eye_n"] += 1
            f["down_n"] += 1
        if m.get("posture_tilt_deg") is not None:
            f["upright"] += abs(m["posture_tilt_deg"]) <= 10
            f["upright_n"] += 1
        if m.get("tension_score") is not None:
            f["tension"] += m["tension_score"]
            f["tension_n"] += 1
        f["touch_n"] += m.get("face_touch_detected") is not None

    def row(self, segment, target):
        f = self.frames

        d = round(self.seconds, 2)

        def ratio(key):
            n = f[key + "_n"]
            return round(f[key] / n, 3) if n else None

        tips = []
        if not self.seconds:
            tips.append("本段未练习。")
        if d > target:
            tips.append(f"超时{d - target:.1f}秒，先给结论再讲依据。")
        if ratio("eye") is not None and ratio("eye") < 0.6:
            tips.append(f"看镜头占比{ratio('eye'):.0%}，每说完一句抬眼看镜头。")
        if ratio("down") is not None and ratio("down") > 0.3:
            tips.append(f"低头占比{ratio('down'):.0%}，将逐字稿换成关键词。")
        if self.touches:
            tips.append(f"摸脸{self.touches}次，双手自然放在桌面。")
        if self.audio.count:
            tips.append(f"长停顿{self.audio.count}次，提前练习过渡句。")
        if ratio("tension") is not None and ratio("tension") > 0.6:
            tips.append("开口前放松肩膀并缓慢呼气。")
        audio = self.audio.stats()
        # 结算后分析器已重置，报告中的两个字段应显示整题累计值。
        audio.update(speech_ratio=audio["voice_ratio"], long_pause_count=audio["long_pauses"])
        return dict(
            label=segment.label,
            duration=d,
            target=round(target, 2),
            overtime=round(max(0, d - target), 2),
            eye_contact=ratio("eye"),
            looking_down=ratio("down"),
            tension=ratio("tension"),
            upright=ratio("upright"),
            touches=self.touches if f["touch_n"] else None,
            **audio,
            advice=f"{segment.label} 用时{d}秒。"
            + ("".join(tips) or "下次尝试用一句话总结本段重点。"),
        )


def scores(rows):
    def average(key):
        pairs = [
            (r[key], r["duration"])
            for r in rows
            if r[key] is not None and r["duration"]
        ]
        return (
            round(100 * sum(x * w for x, w in pairs) / sum(w for _, w in pairs))
            if pairs
            else None
        )

    tension = average("tension")
    base = [r for r in rows if not r["label"].startswith("QA")]
    timing = round(
        100
        * sum(max(0, 1 - abs(r["duration"] / r["target"] - 1)) for r in base)
        / len(base)
    )
    return {
        "gaze": average("eye_contact"),
        "posture": average("upright"),
        "relaxation": None if tension is None else 100 - tension,
        "speech": average("voice_ratio"),
        "timing": timing,
    }
