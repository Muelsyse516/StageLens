"""离线单人录像的人脸参考点、动作估计及接触确认。"""
from math import dist
from pathlib import Path
from dataclasses import dataclass
from statistics import median

from member4.core.scoring.recording import Face


@dataclass(frozen=True)
class FaceAnchor:
    nose: tuple | None = None
    mouth: tuple | None = None
    chin: tuple | None = None
    left_temple: tuple | None = None
    right_temple: tuple | None = None
    crown: tuple | None = None
    width: float | None = None


@dataclass(frozen=True)
class VideoAnchor(FaceAnchor):
    aperture: float | None = None
    eyes: tuple = ()
    cheeks: tuple = ()
    yaw: float = 0.
    side: float = 0.
    down: float = 0.
    up: float = 0.
    iris: float | None = None


def iris_direction(points, aspect):
    """双眼虹膜在眼角连线的投影，减少歪头和画幅比例的影响。"""
    values = []
    for left,right,pupil,top,bottom in ((33,133,468,159,145),(362,263,473,386,374)):
        def delta(i,j):
            return points[i].x-points[j].x,(points[i].y-points[j].y)/aspect
        dx,dy = delta(right,left)
        width = dx*dx+dy*dy
        if width < 1e-6 or sum(v*v for v in delta(top,bottom)) < .012*width:
            return None
        x,y = delta(pupil,left)
        values.append((x*dx+y*dy)/width-.5)
    if abs(values[0]-values[1]) > .17 or max(map(abs,values)) > .4:
        return None
    return sum(values)/2


def calibrate_gaze(frames, anchors):
    """用稳定正脸样本估计有限机位偏差，不把持续侧脸校准为正视。"""
    good = [a for f,a in zip(frames, anchors) if a and f.face and f.face.gaze_away is not None
            and abs(a.yaw) < .38 and abs(a.side) < .45 and a.down < .48
            and a.up < .35 and not (f.body and f.body.face_touch_type == "eye_cover")]
    def offset(key, limit):
        return max(-limit, min(limit, median(getattr(a,key) for a in good))) if len(good) >= 30 else 0
    yaw, side, down = offset("yaw", .10), offset("side", .14), offset("down", .12)
    reference = [a.iris for a in good if a.iris is not None]
    neutral = max(-.085, min(.085, median(reference))) if len(reference) >= 30 else 0
    for f,a in zip(frames,anchors):
        if not a or not f.face or f.face.gaze_away is None:
            continue
        if abs(a.yaw) > .60 or (f.body and f.body.face_touch_type == "eye_cover"):
            f.face.gaze_away = f.face.reading_down = None
            continue
        turn = abs(a.yaw-yaw)
        eye = abs(a.side-side)
        # 虹膜位移需有眼部动作佐证。机位偏斜时，中等幅度转头可由眼睛反向补偿。
        iris_shift = abs(a.iris - neutral) if a.iris is not None else None
        lateral = iris_shift is not None and iris_shift > .105 and eye > .23
        turned = turn > .40 or (turn > .31 and (iris_shift is None or eye > .2 or iris_shift > .075))
        f.face.gaze_away = turned or eye > .61 or a.up > .68 or lateral
        f.face.reading_down = a.down-down > .58
    for attr in ("gaze_away", "reading_down"):
        group = []
        def finish():
            if group and len(group) >= 2 and group[-1].timestamp_ms-group[0].timestamp_ms < 700:
                for f in group:
                    setattr(f.face, attr, False)
            elif len(group) == 1:
                setattr(group[0].face, attr, None)
            group.clear()
        for frame in frames:
            if group and frame.timestamp_ms-group[-1].timestamp_ms > 250:
                finish()
            if frame.face and getattr(frame.face,attr):
                group.append(frame)
            elif frame.face and getattr(frame.face,attr) is False:
                finish()
        finish()


def create_detector():
    import mediapipe as mp
    task = Path(__file__).resolve().parents[3] / "assets/models/face_landmarker.task"
    if not task.exists():
        task = Path(__file__).resolve().parents[2] / "models/face_landmarker.task"
    vision = mp.tasks.vision
    return vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_buffer=task.read_bytes()),
        running_mode=vision.RunningMode.VIDEO, output_face_blendshapes=True,
        min_face_detection_confidence=.55, min_face_presence_confidence=.6,
    ))


def reliable_eyes(gray, span):
    """ORL 同图退化前后虹膜位置一致性，仅用于判断能否观测。"""
    if not gray.size or span < 1:
        return False
    logit = (1.41957276 + 2.88911516 * min(1., span / 65)
             - .74980962 * min(1., gray.std() / 48)
             - 1.14305447 * (gray > 248).mean())
    return logit >= 2 and gray.std() >= 5


def measure(detector, image, ms):
    import mediapipe as mp
    import cv2
    rgb = mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    result = detector.detect_for_video(rgb, ms)
    if not result.face_landmarks or not result.face_blendshapes:
        return None, None
    pts = result.face_landmarks[0]
    def xy(index):
        return pts[index].x, pts[index].y
    aspect = image.shape[1]/image.shape[0]
    width = dist((pts[234].x, pts[234].y/aspect), (pts[454].x, pts[454].y/aspect))
    if width*image.shape[1] < 48 or any(not 0 < n < 1 for i in (1, 33, 263, 152) for n in xy(i)):
        return None, None
    blend = {item.category_name: item.score for item in result.face_blendshapes[0]}
    def pair(key):
        return (blend[key+"Left"] + blend[key+"Right"])/2
    # 方向和肌肉动作仅为代理信号。眨眼帧不作注视判断。
    yaw = (pts[1].x - (pts[234].x + pts[454].x)/2)/width
    a,b = sorted(int(pts[i].x*image.shape[1]) for i in (33,263))
    mid = int((pts[33].y+pts[263].y)*image.shape[0]/2)
    region = image[max(0,mid-(b-a)//5):mid+(b-a)//5,a:b]
    blink = (pair("eyeBlink") > .55 or not region.size or
             not reliable_eyes(cv2.cvtColor(region,cv2.COLOR_BGR2GRAY), b-a))
    side = (blend["eyeLookInLeft"] + blend["eyeLookOutRight"] -
            blend["eyeLookInRight"] - blend["eyeLookOutLeft"])/2
    def distance(i, j):
        return dist((pts[i].x, pts[i].y/aspect), (pts[j].x, pts[j].y/aspect))
    span = distance(61,291)
    aperture = None
    if span * image.shape[1] >= 28 and abs(yaw) < .35 and all(
            0 < c < 1 for i in (13,14,61,291) for c in xy(i)):
        aperture = min(1., distance(13,14)/span)
    anchor = VideoAnchor(nose=xy(1), chin=xy(152), mouth=xy(13), width=width, aperture=aperture,
                        left_temple=xy(127), right_temple=xy(356), crown=xy(10),
                        eyes=(xy(468),xy(473)), cheeks=(xy(234),xy(454)), yaw=yaw,
                        side=side, down=pair("eyeLookDown"), up=pair("eyeLookUp"),
                        iris=iris_direction(pts,aspect))
    return anchor, Face(
        gaze_away=None if blink else abs(yaw) > .28 or abs(side) > .6 or pair("eyeLookUp") > .65,
        reading_down=None if blink else pair("eyeLookDown") > .55,
        facial_tension=min(1., .7 * pair("browDown") + .3 * pair("mouthPress")),
        smile_affinity=min(1., pair("mouthSmile")))


def confirm_contact(frame, detection, face, aspect):
    body = frame.body
    if body is None:
        return
    def unknown():
        body.face_touch_detected = body.face_touch_type = None
    if face is None:
        unknown()
        return
    def distance(a, b):
        return dist((a[0], a[1]/aspect), (b[0], b[1]/aspect))/face.width
    for hand in detection.hand_landmarks:
        points = [(p.x, p.y) for p in hand]
        if len(points) < 21 or any(x is None or y is None for x,y in points):
            continue
        # 前伸手掌在透视下明显变大。下巴还需掌指关节支撑，排除横向指向。
        if distance(points[5], points[17]) > .83 or distance(points[0], points[9]) > 1.05:
            continue
        if isinstance(face, VideoAnchor):
            kind = region_contact(points, face, aspect, distance)
            if kind:
                body.face_touch_type = kind
                body.face_touch_detected = True
                return
        # Pose 手腕深度在遮挡时不可靠。多根指尖同时靠近口鼻可独立支持接触。
        close = sum(min(distance(points[i], target) for target in (face.nose, face.mouth)) < .32
                    for i in (4, 8, 12, 16, 20))
        if close >= 2 and distance(points[0], face.mouth) < 1.25:
            body.face_touch_type = "face_touch"
            body.face_touch_detected = True
            return
        if not body.face_touch_type:
            continue
        if body.face_touch_type == "chin_rest":
            if min(distance(points[i], face.chin) for i in (5,9,13,17)) > .27:
                continue
            if abs(points[8][0]-points[5][0]) > .44*face.width:
                continue
        else:
            targets = (face.left_temple, face.right_temple, face.crown) if body.face_touch_type == "hair_touch" else (face.nose, face.mouth)
            if min(distance(points[i], target) for i in (4,8,12,16,20,5,9,13,17) for target in targets) > .39:
                continue
        return
    if body.face_touch_type:
        unknown()


def region_contact(p, face, aspect, distance):
    tips = (8,12,16,20)
    palm = (5,9,13,17)
    def height(i):
        return (p[i][1]-face.nose[1])/aspect/face.width
    def near(target, indices, radius):
        return sum(distance(p[i], target) < radius for i in indices)
    above = (face.crown[1]-face.nose[1])/aspect/face.width
    level = median(height(i) for i in tips)
    if any(near(eye, tips+palm, .145) >= 2 for eye in face.eyes):
        return "eye_cover"
    if level < above-.035 and near(face.crown,tips,.46) >= 2:
        return "hair_touch"
    if level < -.28 and near(face.crown,tips,.49) >= 2:
        return "forehead"
    # 拇指触下巴时手腕往往在脸下方，需食指同时靠近以排除单指掠过。
    thumb_contact = distance(p[4], face.chin) < .15 and distance(p[8], face.chin) < .32
    if (thumb_contact or near(face.chin, tips, .23) >= 2) and distance(p[0], face.chin) < 1.25 and height(0) > .3:
        return "face_touch"
    for cheek in face.cheeks:
        if abs(height(9)) > .55 or distance(p[0], cheek) > 1.05:
            continue
        folded = sum(distance(p[i],p[i-3]) < .41 for i in tips)
        if folded >= 3 and near(cheek,palm+tips,.36) >= 3 and abs(level) < .32:
            return "fist_rest"
        if height(0) > .18 and near(cheek,palm,.36) >= 2 and level < -.12:
            return "cheek_rest"


def smooth_contacts(frames):
    """同类命中之间最多间隔 200 ms，缺失人体或跨段时断开。"""
    group = []
    def finish():
        if not group:
            return
        first, last = group[0], group[-1]
        kind = frames[first].body.face_touch_type
        if len(group) < (5 if kind in ("chin_rest","cheek_rest","fist_rest") else 3):
            for i in group:
                frames[i].body.face_touch_type = None
                frames[i].body.face_touch_detected = False
        else:
            for i in range(first, last+1):
                frames[i].body.face_touch_type = kind
                frames[i].body.face_touch_detected = True
        group.clear()
    for i, f in enumerate(frames):
        kind = f.body.face_touch_type if f.body else None
        if group:
            prev = frames[group[-1]]
            if (not f.body or f.segment_id != prev.segment_id or f.timestamp_ms-prev.timestamp_ms > 300
                    or kind and kind != prev.body.face_touch_type):
                finish()
        if kind:
            group.append(i)
    finish()
    # 对已经通过持续性检查的同类片段再次合并，避免短促分类抖动产生重复事件。
    merge_confirmed(frames)


def merge_confirmed(frames):
    last = None
    for i, f in enumerate(frames):
        if f.body is None or f.body.face_touch_detected is None:
            last = None
        elif f.body.face_touch_type:
            kind = f.body.face_touch_type
            if last is not None and frames[last].segment_id == f.segment_id and (
                frames[last].body.face_touch_type == kind and f.timestamp_ms-frames[last].timestamp_ms <= 500
            ):
                for j in range(last+1,i):
                    frames[j].body.face_touch_type = kind
                    frames[j].body.face_touch_detected = True
            last = i
