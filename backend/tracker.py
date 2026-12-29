"""将 StageLens 的两套可选视觉引擎接入同一帧。"""

from contextlib import ExitStack
from dataclasses import asdict
from time import monotonic

from core.vision.body_hand_engine import BodyHandEngine, draw_overlay
from core.vision.calibrator import PersonalBaselineCalibrator
from core.vision.face_engine import FaceEngine, draw_face_overlay
from core.vision.gaze_expression import GazeExpressionAnalyzer, create_face_smoother
from core.vision.gesture_posture import GesturePostureAnalyzer


class Tracker:
    def __init__(self):
        self.stack = ExitStack()
        self.face = self.body = None
        with ExitStack() as stack:
            try:
                self.face = stack.enter_context(FaceEngine())
            except FileNotFoundError:
                pass
            try:
                self.body = stack.enter_context(BodyHandEngine())
            except FileNotFoundError:
                pass
            if not self.face and not self.body:
                raise FileNotFoundError("未安装视觉模型")
            self.gaze = GazeExpressionAnalyzer()
            self.posture = GesturePostureAnalyzer()
            self.cal = PersonalBaselineCalibrator()
            self.smoother = create_face_smoother()
            self.start = monotonic()
            self.last = -1
            self.collecting = False
            self.stack = stack.pop_all()

    def close(self):
        self.stack.close()

    def process(self, frame, *, calibrating=False):
        self.last = max(self.last + 1, int((monotonic() - self.start) * 1000))
        t = self.last / 1000
        if calibrating and not self.collecting and self.face:
            self.cal.start(t)
            self.gaze.reset()
            self.smoother.reset()
        self.collecting = calibrating and self.face is not None
        aspect = frame.shape[1] / frame.shape[0]
        overlay = frame
        face = body = None
        if self.face:
            result = self.face.detect(frame, self.last)
            face = self.gaze.update(
                result,
                aspect_ratio=aspect,
                baseline=self.cal.baseline,
                smoother=None if calibrating else self.smoother,
            )
            overlay = draw_face_overlay(frame, result)
        if self.body:
            result = self.body.detect(frame, self.last)
            body = self.posture.update(
                result,
                aspect_ratio=aspect,
                face_anchor=face.face_anchor if face else None,
                baseline_shoulder_y=getattr(self.cal.baseline, "shoulder_y", None),
            )
            overlay = draw_overlay(overlay, result)
        progress = None
        if face and calibrating:
            progress = self.cal.update(
                face, timestamp_s=t, shoulder_y=body.shoulder_y if body else None
            )
            if progress.status != "collecting":
                self.collecting = False
                self.gaze.reset()
                self.smoother.reset()
        metrics = asdict(body) if body else {}
        if face and face.face_detected and not face.occluded:
            metrics.update(
                smile_score=face.smile_score, tension_score=face.frown_tension_score
            )
            if face.eye_contact_score is not None:
                metrics["gaze_state"] = (
                    "looking_down"
                    if face.looking_down
                    else "looking_away"
                    if face.gaze_away
                    else "looking_camera"
                )
        return {
            "person_detected": bool(
                (face and face.face_detected) or (body and body.shoulder_y is not None)
            ),
            "face": face.to_payload() if face else None,
            "calibration": progress.to_dict() if progress else None,
            "body": asdict(body) if body else None,
            "metrics": metrics,
            "overlay": overlay,
        }
