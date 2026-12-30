import numpy as np
import pytest
from member4.core.audio.lip_sync import evidence, annotate
from types import SimpleNamespace as NS


def test_lips_match_or_abstain():
    rng = np.random.default_rng(9)
    lips = rng.uniform(0,.4,80)
    sound = 50*lips-35
    assert evidence(lips,sound)[0]=="口型与语音同步"
    assert evidence(lips,np.roll(sound,12))[0]=="证据不足"
    assert evidence(lips[:6],sound[:6])[0]=="证据不足"
    assert evidence(lips*0,sound)[0]=="口部活动较少"
    lips[::2] = np.nan
    assert evidence(lips,sound)==("证据不足",.5)


def test_quiet_track_never_infers_role():
    turn=dict(start_s=0,end_s=3,role="考生")
    frames=[NS(timestamp_ms=i*100,body=None) for i in range(30)]
    anchors=[NS(aperture=.01) for f in frames]
    annotate([dict(speaker_turns=[turn])],frames,anchors,np.zeros(48000),np.zeros(48000,bool))
    assert turn["lip_evidence"]=="证据不足"
    assert turn["role"]=="考生"
