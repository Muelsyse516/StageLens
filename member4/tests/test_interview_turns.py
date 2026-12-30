import numpy as np

from member4.core.audio.speakers import same_voice_probability
from member4.core.audio.transcript import split_continuous_turns
from member4.core.scoring.content import feedback, split_video
from member4.core.video_review import active_picture


def test_split_without_silence(monkeypatch):
    def fake_vectors(track, probes):
        return np.array([[1., 0.] if a < 2.4 else [0., 1.] for a, b, text in probes])
    monkeypatch.setattr("member4.core.audio.speakers.embeddings", fake_vectors)
    result = split_continuous_turns(np.ones(96000), [(0, 96000)])
    assert len(result) == 2
    assert result[0][1] == result[1][0]
    assert same_voice_probability(.7) > .9 and same_voice_probability(.1) < .1


def test_portrait_capture():
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    image[:, 416:864] = 120
    assert active_picture(image).shape == (720, 448, 3)
    image[:, :416] = 120
    assert active_picture(image).shape == image.shape


def test_quick_follow_up():
    lines = [(0, 3, "有什么了解"), (4, 19, "我觉得"), (20, 23, "你是否服从安排"),
             (24, 25, "是的"), (26, 28, "有什么想法"), (30, 32, "我想了解一下")]
    assert [s["start_s"] for s in split_video(lines, 35)] == [0, 20, 26]
    assert "反问" in feedback("你有什么疑问", "请问岗位职责是什么")[0]
    assert "个人背景" not in feedback("刚才在自我介绍里说到工作", "可以出差")[0]
