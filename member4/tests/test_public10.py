import numpy as np
from member4.core.audio import transcript, speakers
from member4.core.audio.video_voice import RATE
from member4.core.scoring.evaluator import ScoringSession, evaluate_session, calibrated_rhythm
from member4.core.vision.projection import broad_change
from member4.core.vision.video_face import reliable_eyes


def test_partial_video_retains_axes():
    session = ScoringSession(mode="interview", sample_period_s=1,
        segments=[dict(id="a",kind="question",index=1,time_window=True,
                       start_s=0,end_s=20,split_method="prompt",answer_text="陈述"*20)],
        samples=[dict(timestamp_s=i,speaking=True,gaze_away=False) for i in range(20)])
    result = evaluate_session(session)
    assert result.overall_score is None and result.scored_dimensions == 2
    assert "rhythm_proxy" in result.dimensions["speech"].signals
    assert result.segments[0].overall_score is None
    for sample in session.samples[:10]:
        sample.fidgeting = True
    result = evaluate_session(session)
    assert result.overall_score == round((25*result.dimensions['gaze'].score + 30*result.dimensions['speech'].score + 7.5*result.dimensions['movement'].score)/62.5,2)


def test_calibration_requires_long_transcript():
    clean = "这次介绍一个项目"*10
    assert calibrated_rhythm(.9, clean, 14) is None
    assert calibrated_rhythm(.9, "", 25) is None
    assert calibrated_rhythm(0, clean, 25) == 0
    assert 0 < calibrated_rhythm(.9, clean+"呃嗯",25) < calibrated_rhythm(.9,clean,25) <= .9


def test_eyes_under_glare_and_distance():
    patch = np.tile(np.arange(80,dtype='uint8'),(24,1))
    assert reliable_eyes(patch,80)
    assert not reliable_eyes(patch,10)
    assert not reliable_eyes(np.full_like(patch,255),80)
    assert not reliable_eyes(patch[:0],80)


def test_screen_brightness_local_change_and_revisit():
    frame = np.full((20,32), 155, np.uint8)
    assert not broad_change(frame, frame+20)
    part = frame.copy()
    part[2:5,2:9] = 0
    assert not broad_change(frame,part)
    second = frame.copy()
    second[::2,::2] = 30
    assert broad_change(second, frame) and broad_change(frame, second)


def test_short_gap_requires_distinct_voices(monkeypatch):
    gap = RATE//5
    mask = np.r_[np.ones(RATE), np.zeros(gap), np.ones(RATE)].astype(bool)
    track = np.zeros_like(mask,dtype='f')
    monkeypatch.setattr(speakers,'embeddings',lambda *_: np.eye(2))
    assert transcript.voice_boundaries(track,mask) == [(0,RATE),(RATE+gap,len(track))]
    monkeypatch.setattr(speakers,'embeddings',lambda *_: np.ones((2,1)))
    assert transcript.voice_boundaries(track,mask) == [(0,len(track))]


def test_optional_page_alignment_and_duplicate_rejection(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import cv2
    import base64
    from uuid import uuid4
    from member4.backend.routes import video
    from member4.core.vision.projection import match_page, page_vector
    page = np.full((180,320),240,np.uint8)
    cv2.putText(page,"Lecture 10",(20,76),cv2.FONT_HERSHEY_SIMPLEX,1,0,3)
    path = tmp_path / "1.png"
    path.write_bytes(cv2.imencode(".png",page)[1].tobytes())
    monkeypatch.setattr(video,"_cached_page",lambda uid,n: path if n==1 else None)
    part = SimpleNamespace(id="s",start_s=0,end_s=4,split_method="projection",title="投影")
    payload = SimpleNamespace(session=SimpleNamespace(segments=[part]),
        captures={"s-0-4000":base64.b64encode(cv2.imencode(".jpg",page)[1]).decode()})
    uid = uuid4()
    assert "1/1" in video.align_courseware(payload,uid)
    assert part.page_image_url == f"/api/documents/courseware/{uid}/1.png"
    v = page_vector(page)
    assert match_page(page,{1:v,2:v}) is None
