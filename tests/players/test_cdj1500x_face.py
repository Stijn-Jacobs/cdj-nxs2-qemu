# SPDX-License-Identifier: GPL-2.0-or-later
"""players/cdj1500x/face.json: the CDJ-1500X's panel as the app draws it."""
import os
import sys

import pytest

pytest.importorskip("pygame")
from PIL import ImageChops  # noqa: E402

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "app")
if APP not in sys.path:
    sys.path.insert(0, APP)

import face as F  # noqa: E402
from console_art import make_console_art  # noqa: E402
from players.cdj1500x import actions as x15  # noqa: E402


@pytest.fixture(scope="module")
def face():
    return F.load("cdj1500x")


@pytest.fixture(scope="module")
def art(face):
    return make_console_art(1.0, face, {c.name: "live" for c in face.controls})


def test_every_control_is_wired(face):
    assert {c.action for c in face.controls} == set(x15.ACTIONS) - {"jog_touch"}
    assert not face.parts


def test_the_guest_screen_fills_the_glass_left_for_it(face):
    assert face.lcd == pytest.approx(face.screen, abs=0.3)


def test_a_pads_lamp_lights_its_letter_and_nothing_else(face, art):
    pad = next(c for c in face.controls if c.action == "hot_cue_a")
    dark, at = art.key_sprite(pad, False, False, "live")
    lit, _ = art.key_sprite(pad, True, False, "live")
    x0, y0, x1, y1 = ImageChops.difference(dark.convert("RGB"), lit.convert("RGB")).getbbox()
    assert at[0] + x1 < (pad.at[0] + pad.at[2]) / 2 and at[1] + y1 < pad.at[3] - 8
    assert at[0] + x0 >= pad.at[0] and at[1] + y0 >= pad.at[1]


def test_the_playback_point_is_one_pair_of_the_segments_lit_white(face, art):
    jog = next(c for c in face.controls if c.action == "jog")
    cx, cy, r = jog.at
    img, at = art.hub_row_sprite(jog, 0, (9,), (255, 255, 255))
    assert img.getchannel("A").getbbox() is not None
    x0, y0, x1, y1 = img.getchannel("A").getbbox()
    # A quarter of a turn clockwise from the top: right of the middle, level with it.
    assert at[0] + x0 > cx + r * 0.2 and abs(at[1] + (y0 + y1) / 2 - cy) < 3
