# SPDX-License-Identifier: GPL-2.0-or-later
"""A key with a tap time is down at least that long: a quick click is held
until then, a held button is released with the button."""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "app"))

import controls  # noqa: E402
import face  # noqa: E402


def _key(sent, tap_s):
    return controls.KeyControl("rotary_push", lambda d: sent.append((time.monotonic(), d)), "xdjxz", tap_s)


def test_a_click_is_held_for_the_tap_time():
    sent = []
    key = _key(sent, 0.2)
    assert key.press() and key.release()
    assert [d.endswith("hold") for _t, d in sent] == [True]
    time.sleep(0.4)
    assert [d.rsplit(":", 1)[1] for _t, d in sent] == ["hold", "rel"]
    assert 0.15 < sent[1][0] - sent[0][0] < 0.35


def test_a_held_button_is_released_with_the_button():
    sent = []
    key = _key(sent, 0.1)
    key.press()
    time.sleep(0.3)
    key.release()
    assert [d.rsplit(":", 1)[1] for _t, d in sent] == ["hold", "rel"]
    assert sent[1][0] - sent[0][0] >= 0.28


def test_a_key_without_a_tap_time_is_released_at_once():
    sent = []
    key = _key(sent, 0.0)
    key.press()
    key.release()
    assert [d.rsplit(":", 1)[1] for _t, d in sent] == ["hold", "rel"]


def test_a_press_inside_the_tap_time_lets_go_of_the_last_one_first():
    sent = []
    key = _key(sent, 0.5)
    key.press()
    key.release()
    key.press()
    assert [d.rsplit(":", 1)[1] for _t, d in sent] == ["hold", "rel", "hold"]
    key.release()
    time.sleep(0.7)
    assert [d.rsplit(":", 1)[1] for _t, d in sent] == ["hold", "rel", "hold", "rel"]


def test_the_xz_face_gives_its_rotary_push_a_tap_time():
    ctl = [c for c in face.load("xdjxz").controls if c.action == "rotary_push"]
    assert len(ctl) == 1 and 0.2 <= ctl[0].tap < 0.5
