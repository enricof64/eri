#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Fixtures for the Python mirror: the same event sequences the Kotlin tests assert
(core/assist/src/commonTest/.../VoiceSessionTest.kt, NearFieldGateTest.kt, SpeakerGateTest.kt).
Run: python3 scripts/voice-eval/test_mirror.py   (needs numpy)"""
import numpy as np

import replay as r


def test_endpointer_opens_and_closes():
    e = r.Endpointer(96, 640)
    assert [e.on_frame(x) for x in (True, False, True, True, True)] == ["NONE", "NONE", "NONE", "NONE", "SPEECH_START"]
    assert [e.on_frame(False) for _ in range(19)] == ["NONE"] * 19
    assert e.on_frame(False) == "SPEECH_END"


def test_faint_chatter_does_not_set_the_level():
    g = r.NearField()
    assert all(g.on_frame(True, -45.0, strong=False) for _ in range(10))
    assert g.user_frames == 0
    for _ in range(8):
        assert g.on_frame(True, -20.0, strong=True)
    assert abs(g.user_db + 20.0) < 0.5
    assert g.on_frame(True, -50.0, strong=False) is False


class FakeEx:
    """Loud frames = the owner [1,0,0]; medium = someone else [0,1,0]."""
    def create_stream(self):
        class S:
            def accept_waveform(s, sr, x): s.x = x
            def input_finished(s): pass
        return S()

    def compute(self, s):
        return [1, 0, 0] if np.abs(s.x).max() > 0.18 else [0, 1, 0]


def test_gate_verdicts_and_smoothing():
    own, oth = np.full(512, 8000, np.int16), np.full(512, 3000, np.int16)
    g = r.Gate(FakeEx(), [np.array([1, 0, 0], np.float32)])
    for _ in range(30):
        g.on_frame(own, True)
    assert g.verdict() == "USER"
    for _ in range(36):
        g.on_frame(oth, True)
    assert g.verdict() == "USER"      # the first window of someone else is smoothed with the owner's
    for _ in range(6):
        g.on_frame(oth, True)
    assert g.verdict() == "OTHER"


def test_neighbour_keeps_the_turn_open_until_the_gate_closes_it():
    own, oth, sil = np.full(512, 8000, np.int16), np.full(512, 3000, np.int16), np.zeros(512, np.int16)
    frames = [sil] * 16 + [own] * 31 + [oth] * 250        # 0.5 s quiet, 1 s owner, 8 s neighbour
    sp = [f.any() for f in frames]
    today = r.replay(frames, sp, None)
    gated = r.replay(frames, sp, r.Gate(FakeEx(), [np.array([1, 0, 0], np.float32)]))
    assert today.stuck == 0 and today.closed == 0           # still open at the end of the recording
    assert gated.closed == 1 and gated.stuck == 0       # the neighbour then re-opens turns that are discarded as "not you"
    assert gated.discarded >= 1


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
