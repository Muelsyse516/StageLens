"""从固定机位答辩录像推断投影画面切换。按半秒采样，不依赖原课件。"""
import cv2
import numpy as np

WEIGHTS = np.array([3.86556853, 2.43620272, 4.34021481, 8.23140184,
                    -.65899707, -5.04035353, -6.78050588])


def screen(gray):
    mask = cv2.threshold(gray, 90, 255, cv2.THRESH_BINARY)[1]
    choices = []
    for contour in cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        if not (65 <= w <= 230 and 40 <= h <= 145 and 1.05 < w/h < 2.1):
            continue
        if y > 2 and y+h < 170 and x > 2 and x+w < 318 and cv2.contourArea(contour) > .75*w*h:
            choices.append((w*h, x, y, w, h))
    return max(choices, default=None)


def project(frames):
    boxes = [screen(frame) for frame in frames]
    valid = [box for box in boxes if box]
    if len(valid) < max(12, len(frames)*.55):
        return []
    _, x, y, w, h = np.median(valid, axis=0).astype(int)
    if sum(abs(b[1]-x) < 14 and abs(b[2]-y) < 14 for b in valid) < .5*len(frames):
        return []
    return np.array([cv2.resize(im[y+8:y+h-17, x+11:x+w-11], (32, 20),
                                interpolation=cv2.INTER_AREA) for im in frames], float)


def features(x):
    rows = []
    for i in range(3, len(x)-3):
        a, b = np.median(x[i-3:i], 0), np.median(x[i:i+3], 0)
        patch = a[3:-3, 4:-4]
        scores = cv2.matchTemplate(b.astype('f'), patch.astype('f'), cv2.TM_CCOEFF_NORMED)
        _, corr, _, (dx, dy) = cv2.minMaxLoc(scores)
        other = b[dy:dy+14, dx:dx+24]
        delta = np.abs((patch-patch.mean()) - (other-other.mean()))
        halves = [np.abs(a[:, k:k+16]-b[:, k:k+16]).mean() for k in (0, 16)]
        rows.append([delta.mean()/20, (delta>25).mean(), np.percentile(delta, 75)/30,
                     1-corr, min(halves)/30, np.abs(x[i]-x[i-1]).mean()/30])
    return np.array(rows)


def page_features(a, b):
    delta = b.astype(float)-a
    changed = np.abs(delta-np.median(delta)) > 7
    return [changed.mean(), np.mean(changed.mean(0)>.04), np.mean(changed.mean(1)>.04)]


def broad_change(a, b):
    """MaViLS 真实页面配对及模拟局部遮挡训练，排除仅有局部变化的候选点。"""
    logit = np.dot(page_features(a,b), [2.74455967,11.25949945,8.55208319]) - 10.79253827
    # 前级已筛出强变化，只否决高度局部的变化，保留分散的小块更新。
    return logit > -1.


def page_vector(image):
    gray = cv2.resize(image, (64,40), interpolation=cv2.INTER_AREA).astype('f')
    # 去除投影亮度偏移，降低边框和模板页眉的干扰。
    gray = cv2.GaussianBlur(gray,(3,3),0)[3:-3,3:-3]
    gray -= gray.mean()
    norm = float(np.linalg.norm(gray))
    return gray.ravel()/norm if norm > 2*gray.size**.5 else None


def match_page(gray, pages):
    """独立匹配每次展示，允许跳页、回看。相近模板或弱匹配时留空。"""
    box = screen(cv2.resize(gray,(320,180),interpolation=cv2.INTER_AREA))
    crops = [gray]
    if box:
        _,x,y,w,h = box
        sx,sy = gray.shape[1]/320,gray.shape[0]/180
        crops.append(gray[round(y*sy):round((y+h)*sy),round(x*sx):round((x+w)*sx)])
    vectors = [v for crop in crops if crop.size and (v:=page_vector(crop)) is not None]
    if not vectors or not pages:
        return None
    scores = sorted(((max(float(vec @ q) for q in vectors),n) for n,vec in pages.items()),reverse=True)
    best,n = scores[0]
    if best >= .72 and (len(scores)==1 or best-scores[1][0] >= .08):
        return n
    return None


def transitions(samples):
    if len(samples) < 20:
        return []
    times, frames = zip(*samples)
    projected = project(frames)
    if not len(projected):
        return []
    scores = features(projected) @ WEIGHTS[:-1] + WEIGHTS[-1]
    selected = []
    for index in np.argsort(-scores):
        if scores[index] < 3.7:
            break
        i = index+3
        if not broad_change(np.median(projected[i-3:i],0), np.median(projected[i:i+3],0)):
            continue
        time = times[i]
        if time < 4 or times[-1] - time < 3 or any(abs(time-t)<1.4 for t in selected):
            continue
        selected.append(time)
    return sorted(selected)
