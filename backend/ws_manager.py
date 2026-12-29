import logging
from pathlib import Path
from threading import Event, RLock, Thread
from time import monotonic

import cv2
import imageio_ffmpeg

from core.audio.session_rhythm import Rhythm
from core.scoring.evaluator import Stats

MODEL_DIR = Path(__file__).resolve().parents[1] / "assets" / "models"


class FacePreview:
    """无视觉插件时仅标记正脸，不推断姿态或视线。"""

    def __init__(self, model_dir=MODEL_DIR):
        xml = model_dir / "haarcascade_frontalface_default.xml"
        if not xml.exists():
            xml = Path(cv2.data.haarcascades) / xml.name
        storage = cv2.FileStorage(
            xml.read_text(encoding="utf8"),
            cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY,
        )
        self.detector = cv2.CascadeClassifier()
        if not self.detector.read(storage.getFirstTopLevelNode()):
            raise ValueError("无法读取正脸模型")
        self.misses = 0

    def process(self, frame, **_):
        small = cv2.resize(frame, None, fx=0.5, fy=0.5)
        faces = self.detector.detectMultiScale(
            cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), 1.15, 5, minSize=(30, 30)
        )
        for x, y, w, h in faces:
            cv2.rectangle(
                frame, (2 * x, 2 * y), (2 * (x + w), 2 * (y + h)), (60, 210, 90), 2
            )
        self.misses = 0 if len(faces) else self.misses + 1
        return {
            "person_detected": bool(len(faces)),
            "overlay": frame,
            "basic": True,
            "missing": self.misses >= 15,
        }


class Session:
    def __init__(self, folder, mode, segments):
        self.folder, self.mode, self.segments = folder, mode, segments
        self.id = folder.name
        self.stats = [Stats() for _ in segments]
        self.phase = "ready"
        self.lock = RLock()
        self.stop = Event()
        self.thread = self.report = self.preview = self.overlay = None
        self.index = 0
        self.target = 300
        self.events = []
        self.warnings = set()
        self.metrics = {}
        self.person = False
        self.active = set()
        self.away = None
        self.alert = None
        self.timeline = []
        self.qa = []
        self.clients = 0
        self.monitor = Rhythm()
        self.calibration = None
        self.pending_snapshot = None

    def elapsed(self):
        return monotonic() - self.started if self.phase == "running" else 0

    def mark(self):
        t = self.elapsed()
        self.stats[self.index].seconds += t - self.timeline[-1]["start"]
        self.timeline[-1]["end"] = t
        self.stats[self.index].audio.finish()

    def command(self, c):
        with self.lock:
            if self.phase in ("finished", "finishing", "stopped"):
                raise ValueError("会话已结束")
            if c.action == "switch_segment":
                if (
                    self.phase != "running"
                    or c.segment_index is None
                    or c.segment_index >= len(self.stats)
                ):
                    raise ValueError("分段无效")
                self.mark()
                self.index = c.segment_index
                self.timeline.append(
                    {"start": self.timeline[-1]["end"], "segment_index": self.index}
                )
                return
            if self.phase == "running":
                raise ValueError("正在排练")
            if self.phase == "calibrating":
                raise ValueError("请等待校准结束")
            if c.action == "start_calibrate":
                self.phase = "calibrating"
                self.calibration = {"status": "collecting", "progress": 0}
                # 模型最多采样六秒。额外留出设备启动时间，避免设备离线时一直等待。
                self.until = monotonic() + 10
            else:
                self.started = monotonic()
                self.phase = "running"
                self.target = c.target_duration
                self.timeline.append({"start": 0, "segment_index": 0})
            if self.thread is None:
                self.thread = Thread(target=self.capture, daemon=True)
                self.thread.start()

    def fail_calibration(self):
        message = "面部校准不可用，请检查摄像头和面部模型"
        self.calibration = {"status": "failed", "message": message, "progress": 0}
        self.phase = "ready"

    def state(self):
        with self.lock:
            if self.phase == "calibrating" and monotonic() >= self.until:
                self.fail_calibration()
            return {
                "session_id": self.id,
                "segment_id": f"s{len(self.timeline)}",
                "timestamp_ms": int(self.elapsed() * 1000),
                "face": getattr(self, "face", None),
                "body": getattr(self, "body", None),
                "mode": self.mode,
                "phase": self.phase,
                "calibration": self.calibration,
                "timestamp": round(self.elapsed(), 3),
                "segment_index": self.index,
                "person_detected": self.person,
                "metrics": self.metrics,
                "hud_alert": self.alert,
                "audio": (
                    self.stats[self.index].audio
                    if self.phase == "running"
                    else self.monitor
                ).stats(),
                "warnings": sorted(self.warnings),
            }

    def event(self, message, frame=None):
        t = self.elapsed()
        url = None
        if frame is not None:
            name = f"event-{len(self.events)}.jpg"
            ok, data = cv2.imencode(".jpg", frame)
            if ok:
                (self.folder / name).write_bytes(data.tobytes())
                url = f"/media/{self.id}/{name}"
        self.events.append(
            {
                "timestamp": round(t, 3),
                "segment_index": self.index,
                "message": message,
                "image_url": url,
            }
        )

    def audio_callback(self, data, *_):
        with self.lock:
            if self.phase in ("calibrating", "ready"):
                self.monitor.feed(data, 16000)
                return
            if self.phase == "running" and self.stats[self.index].audio.feed(
                data, 16000
            ):
                self.event("停顿达到1.25秒")
                self.pending_snapshot = len(self.events) - 1

    def observe(self, result, frame):
        self.face, self.body = result.get("face"), result.get("body")
        self.person = result.get("person_detected", False)
        self.metrics = m = result.get("metrics", {})
        if self.phase == "calibrating" and result.get("calibration"):
            self.calibration = result["calibration"]
            if self.calibration["status"] in ("completed", "failed"):
                self.phase = "ready"
            return
        if self.phase != "running":
            return
        flags = set()
        if result.get("basic"):
            if result.get("missing"):
                flags.add("未检测到正脸")
        elif self.person:
            stat = self.stats[self.index]
            stat.sample(m)
            if m.get("face_touch_detected"):
                flags.add("摸脸")
                if "摸脸" not in self.active:
                    stat.touches += 1
            if abs(m.get("posture_tilt_deg") or 0) > 10:
                flags.add("身体倾斜")
            if m.get("gaze_state") in ("looking_away", "looking_down"):
                if self.away is None:
                    self.away = self.elapsed()
                if self.elapsed() - self.away >= 4:
                    flags.add("视线已偏离镜头4秒")
            else:
                self.away = None
        else:
            self.away = None
            flags.add("未检测到人")
        for msg in flags - self.active:
            self.event(msg, frame)
        self.active = flags
        self.alert = (
            {"level": "warning", "message": "，".join(sorted(flags))} if flags else None
        )

    def capture(self):
        mic = cam = writer = tracker = None
        written = 0
        try:
            try:
                from backend.tracker import Tracker

                tracker = Tracker()
            except (ModuleNotFoundError, FileNotFoundError):
                try:
                    tracker = FacePreview()
                    self.warnings.add("仅支持基础正脸检测，视觉评分留空")
                except (AttributeError, OSError, ValueError, cv2.error):
                    self.warnings.add("正脸检测不可用，视觉评分留空")
            except Exception as exc:  # noqa: BLE001 - isolate optional provider failures
                logging.getLogger(__name__).warning(
                    "组件调用失败 %s", type(exc).__name__
                )
                self.warnings.add("视觉模块未接入，视觉指标留空")
            try:
                import sounddevice as sd

                mic = sd.InputStream(
                    samplerate=16000,
                    channels=1,
                    blocksize=1600,
                    callback=self.audio_callback,
                )
                mic.start()
            except Exception as exc:  # noqa: BLE001 - isolate optional provider failures
                logging.getLogger(__name__).warning(
                    "组件调用失败 %s", type(exc).__name__
                )
                self.warnings.add("麦克风不可用")
            cam = cv2.VideoCapture(0)
            while not self.stop.is_set():
                tick = monotonic()
                ok, frame = cam.read()
                if not ok:
                    self.warnings.add("摄像头不可用")
                    self.preview = self.overlay = None
                    break
                with self.lock:
                    snapshot = self.pending_snapshot
                    self.pending_snapshot = None
                if snapshot is not None:
                    name = f"event-{snapshot}.jpg"
                    (self.folder / name).write_bytes(
                        cv2.imencode(".jpg", frame)[1].tobytes()
                    )
                    self.events[snapshot]["image_url"] = f"/media/{self.id}/{name}"
                overlay = frame
                calibrating = self.phase == "calibrating"
                if tracker:
                    try:
                        result = tracker.process(
                            frame.copy(), calibrating=calibrating
                        )
                        overlay = result.get("overlay", frame)
                        with self.lock:
                            if calibrating == (self.phase == "calibrating"):
                                if calibrating and not result.get("calibration"):
                                    self.fail_calibration()
                                else:
                                    self.observe(result, frame)
                    except Exception as exc:  # noqa: BLE001 - isolate optional provider failures
                        logging.getLogger(__name__).warning(
                            "组件调用失败 %s", type(exc).__name__
                        )
                        self.warnings.add("视觉输出异常")
                        if hasattr(tracker, "close"):
                            tracker.close()
                        tracker = None
                if not tracker and calibrating:
                    with self.lock:
                        if self.phase == "calibrating":
                            self.fail_calibration()
                self.preview = cv2.imencode(".jpg", frame)[1].tobytes()
                self.overlay = (
                    self.preview
                    if overlay is frame
                    else cv2.imencode(".jpg", overlay)[1].tobytes()
                )
                if self.phase == "running":
                    if writer is None:
                        writer = imageio_ffmpeg.write_frames(
                            str(self.folder / "video.mp4"),
                            (frame.shape[1], frame.shape[0]),
                            pix_fmt_in="bgr24",
                            fps=20,
                            codec="libx264",
                            output_params=[
                                "-preset",
                                "veryfast",
                                "-movflags",
                                "+faststart",
                            ],
                        )
                        next(writer)
                    end = int(self.elapsed() * 20) + 1
                    while written < end and not self.stop.is_set():
                        writer.send(frame)
                        written += 1
                self.stop.wait(max(0, 0.05 - (monotonic() - tick)))
            self.stop.wait()
        except Exception as exc:  # noqa: BLE001 - isolate optional provider failures
            logging.getLogger(__name__).warning("组件调用失败 %s", type(exc).__name__)
            self.warnings.add("采集异常，部分数据缺失")
        finally:
            if writer is not None:
                writer.close()
            if cam is not None:
                cam.release()
            if mic is not None:
                mic.close()
            if tracker and hasattr(tracker, "close"):
                tracker.close()
