"""StageLens 本地录像采样与时间同步。"""


from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator



Ratio = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Touch = Literal["face_touch", "chin_rest", "hair_touch", "cheek_rest", "fist_rest", "forehead", "eye_cover"]
TOUCH_NAMES = {"face_touch": "摸脸", "chin_rest": "托腮", "hair_touch": "摸头发",
               "cheek_rest": "手撑脸侧（脸颊或太阳穴）", "fist_rest": "握拳靠脸", "forehead": "扶额", "eye_cover": "遮眼"}


class Body(BaseModel):
    posture_tilt_deg: FiniteFloat | None = None
    shoulder_y: FiniteFloat | None = None
    shoulder_slouch_delta: FiniteFloat | None = None
    body_sway_score: Ratio | None = None
    face_touch_detected: bool | None = None
    face_touch_type: Touch | None = None
    hand_gesture_energy: Ratio | None = None
    hand_gesture_active: bool | None = None


class Face(BaseModel):
    gaze_away: bool | None = None
    reading_down: bool | None = None
    facial_tension: Ratio | None = None
    smile_affinity: Ratio | None = None


class AudioFrame(BaseModel):
    pitch_hz: float | None = Field(default=None, ge=65, le=410)
    level_db: FiniteFloat | None = None
    # 每次推送的 speech_ratio 是截至当前的累计量，不可当成单帧值。
    speaking: bool | None = None


class AudioSummary(BaseModel):
    duration_sec: float = Field(gt=0, allow_inf_nan=False)
    speech_ratio: Ratio
    long_pause_count: int = Field(ge=0)
    longest_pause_sec: float = Field(ge=0, allow_inf_nan=False)
    volume_stability: Ratio


class Frame(BaseModel):
    session_id: str = Field(min_length=1)
    segment_id: str = Field(min_length=1)
    timestamp_ms: int = Field(ge=0, strict=True)
    body: Body | None = None
    face: Face | None = None
    audio: AudioFrame | None = None

class RecordingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    frames: list[Frame] = Field(min_length=1)
    audio_summaries: dict[str, AudioSummary] = Field(default_factory=dict)
    baseline_tilt_deg: FiniteFloat = 0
    baseline_shoulder_y: Ratio | None = None
    sway_threshold: float = Field(default=0.15, gt=0, le=1)

    @model_validator(mode="after")
    def validate_stream(self):
        if len({frame.session_id for frame in self.frames}) != 1:
            raise ValueError("不能混合不同会话的采样。")
        if any(a.timestamp_ms >= b.timestamp_ms for a, b in zip(self.frames, self.frames[1:])):
            raise ValueError("会话毫秒时间戳必须严格递增。")
        return self

    def observations(self, period):
        """原始体态先按个人基线判定，再防抖。手势活跃度不直接扣分。"""
        changed_at = None
        unstable = False
        previous = None
        for frame in self.frames:
            if previous is None or frame.segment_id != previous.segment_id or (
                frame.timestamp_ms - previous.timestamp_ms > 1500 * period + 1e-6
            ):
                changed_at = None
                unstable = False
            previous = frame
            time = frame.timestamp_ms / 1000
            body = frame.body or Body()
            tilt = body.posture_tilt_deg
            drop = body.shoulder_slouch_delta
            if drop is None and self.baseline_shoulder_y is not None and body.shoulder_y is not None:
                drop = body.shoulder_y - self.baseline_shoulder_y
            flags = {
                "tilted": None if tilt is None else abs(tilt - self.baseline_tilt_deg) >= 8,
                "slouched": None if drop is None else drop >= 0.045 - 1e-9,
                "swaying": None if body.body_sway_score is None else body.body_sway_score >= self.sway_threshold,
            }
            observed = [v for v in flags.values() if v is not None]
            if observed:
                if any(observed) == bool(unstable):
                    changed_at = None
                    unstable = bool(unstable)
                else:
                    if changed_at is None:
                        changed_at = time
                    if time - changed_at >= .3:
                        unstable = any(observed)
                        changed_at = None
                    else:
                        unstable = bool(unstable)
            else:
                changed_at = None
                unstable = None
            touch = body.face_touch_detected
            if touch is None and body.face_touch_type:
                touch = True
            yield frame.segment_id, dict(
                timestamp_s=time, **flags, posture_unstable=unstable, fidgeting=touch,
                contact=(body.face_touch_type or "face_touch") if touch else None,
                gesture_energy=body.hand_gesture_energy, gesture_active=body.hand_gesture_active,
                speaking=frame.audio.speaking if frame.audio else None,
                pitch_hz=frame.audio.pitch_hz if frame.audio else None,
                level_db=frame.audio.level_db if frame.audio else None,
                **(frame.face.model_dump() if frame.face else {}),
            )
