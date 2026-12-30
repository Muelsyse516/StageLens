"""独立录像分析。直接读取 MediaPipe 关键点，按本段相对位移估计体态。"""
from contextlib import ExitStack
from collections import deque
from math import atan2, degrees, dist
from pathlib import Path
from statistics import median
from types import SimpleNamespace

from member4.core.scoring.recording import Body


class RecordingPose:
    def __enter__(self):
        import mediapipe as mp
        vision = mp.tasks.vision
        root = Path(__file__).resolve().parents[3] / "assets/models"
        def options(name):
            task = root / name
            if not task.exists():
                task = Path(__file__).resolve().parents[2] / "models" / name
            return dict(base_options=mp.tasks.BaseOptions(model_asset_buffer=task.read_bytes()),
                        running_mode=vision.RunningMode.VIDEO)
        with ExitStack() as stack:
            self.pose = stack.enter_context(vision.PoseLandmarker.create_from_options(
                vision.PoseLandmarkerOptions(**options("pose_landmarker_lite.task"))))
            self.hands = stack.enter_context(vision.HandLandmarker.create_from_options(
                vision.HandLandmarkerOptions(**options("hand_landmarker.task"),num_hands=2)))
            self.stack = stack.pop_all()
        return self

    def __exit__(self,*exc):
        return self.stack.__exit__(*exc)

    def detect(self,image,timestamp_ms,executor):
        import mediapipe as mp
        import cv2
        rgb=mp.Image(image_format=mp.ImageFormat.SRGB,data=cv2.cvtColor(image,cv2.COLOR_BGR2RGB))
        task=executor.submit(self.pose.detect_for_video,rgb,timestamp_ms)
        hands=self.hands.detect_for_video(rgb,timestamp_ms)
        pose=task.result()
        return SimpleNamespace(pose_landmarks=pose.pose_landmarks[0] if pose.pose_landmarks else [],
                               hand_landmarks=hands.hand_landmarks)


class Motion:
    def __init__(self):
        self.history=deque(maxlen=20)
        self.wrists=[]
        self.last=None

    def measure(self,detection,ms,aspect):
        pose=detection.pose_landmarks
        hands=detection.hand_landmarks
        if self.last is None or ms-self.last>250:
            self.history.clear()
            self.wrists=[]
        self.last=ms
        body=Body(face_touch_detected=False if hands else None)
        if len(pose)>12 and all((p.visibility or 0)>.55 for p in pose[11:13]):
            a,b=sorted(pose[11:13],key=lambda p:p.x)
            x,y=(a.x+b.x)/2,(a.y+b.y)/2
            span=(b.x-a.x)*aspect
            if span>.08:
                body.shoulder_y=min(1,max(0,y))
                body.posture_tilt_deg=degrees(atan2(b.y-a.y,span))
                if len(self.history)>=5:
                    body.body_sway_score=min(1,abs(x-median(t[0] for t in self.history))*aspect/span)
                    body.shoulder_slouch_delta=y-median(t[1] for t in self.history)
                self.history.append((x,y))
        else:
            self.history.clear()
        points=[(h[0].x*aspect,h[0].y) for h in hands if h]
        if self.wrists and points:
            speed=max(min(dist(p,q) for q in self.wrists) for p in points)
            body.hand_gesture_energy=min(1.,speed*3)
            body.hand_gesture_active=speed>.025
        self.wrists=points
        return body if pose or hands else None
