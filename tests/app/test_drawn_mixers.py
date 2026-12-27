# SPDX-License-Identifier: GPL-2.0-or-later
"""The mixers whose panels are drawn and not connected yet, and the parts of
the mixers' panels (mixer_art.py)."""

import json
import os
import re
import sys

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
pytest.importorskip("pygame")

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for folder in (EMU, os.path.join(EMU, "app")):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import face as FACE  # noqa: E402
import virtual_deck as V  # noqa: E402
from console_art import make_console_art  # noqa: E402
from launcher import model as profiles  # noqa: E402

MIXERS = ["djma9", "djm850", "djm250mk2", "djms11", "djms9", "djms7", "djms5", "djms3", "djmv10", "djmv10lf", "djm900nxs", "djmv5", "djm2000nxs"]


@pytest.fixture(params=MIXERS)
def app(request):
    a = V.App(V.parse_args(["--model", request.param, "--decks", "1", "--relay", "127.0.0.1:1", "--vnc-base", "1", "--hidden"]))
    yield a
    a.close()


def _art(model):
    face = FACE.load(model)
    return face, make_console_art(1, face, {c.name: "live" for c in face.controls})


def test_a_drawn_mixer_says_it_is_not_connected_and_its_controls_send_nothing(app):
    view, sent = app.decks[0], []
    view.link.send = lambda tag, line: sent.append(line) or True
    assert view.health()[1:] == ("Drawn only: the mixer is not connected", False)
    for c in view.face.controls:
        x0, y0 = c.at[:2]
        at = ((x0 + c.at[2]) / 2, (y0 + c.at[3]) / 2) if len(c.at) == 4 else (x0, y0)
        view.down((at[0] * view.scale, at[1] * view.scale))
        view.drag((at[0] * view.scale, (at[1] - 9) * view.scale))
        view.up((at[0] * view.scale, (at[1] - 9) * view.scale))
    view.tick(1.0)
    assert not any(sent) and not view.lit


@pytest.mark.parametrize("model", MIXERS)
def test_a_drawn_mixer_is_not_listed_and_names_each_lamp_of_a_side_once(model):
    face = FACE.load(model)
    assert not profiles.load(model).listed
    lamps = [(part.deck, part.lamp) for part in (*face.controls, *face.leds) if part.lamp]
    assert len(set(lamps)) == len(lamps)


def test_a_slide_switchs_thumb_goes_to_the_stop_nearest():
    face, art = _art("djma9")
    switch = next(c for c in face.controls if c.action == "ch1_assign")
    left, middle, right = (art.switch_sprite(switch, pos)[0].tobytes() for pos in (0, 0.5, 1))
    assert len({left, middle, right}) == 3
    assert art.switch_sprite(switch, 0.6)[0].tobytes() == middle


def test_a_rotary_switchs_line_points_straight_up_at_the_stop_above_it():
    face, art = _art("djma9")
    knob = next(c for c in face.controls if c.action == "ch1_input")
    img = art.knob_sprite(knob, 4 / 7)[0].convert("L")
    row = [img.getpixel((x, img.height // 2 - 12)) for x in range(img.width)]
    bright = [x for x, v in enumerate(row) if v > 200]
    assert bright and abs(sum(bright) / len(bright) - (img.width - 1) / 2) < 0.75


def test_fitted_print_is_as_wide_as_it_says():
    from painter import Painter

    _face, art = _art("djma9")
    for wide in (10, 24):
        p = Painter((0, 0, 200, 40), 2)
        art._label(p, 100, 20, "MASTER", 12, "fit:%d" % wide)
        x0, _, x1, _ = p.finish().getbbox()
        assert (x1 - x0) / 2 == pytest.approx(wide * FACE.UNITS_PER_MM, abs=2)


def test_a_ring_key_lights_its_ring():
    face, art = _art("djmv10")
    key = next(c for c in face.controls if c.action == "fx_ch1")
    rest, lit = (art.key_sprite(key, on, False, "live")[0].convert("RGB") for on in (False, True))
    r = round(4.8 * FACE.UNITS_PER_MM * art.scale)
    mid = rest.width // 2
    assert max(lit.getpixel((mid + r + i, mid))[0] - rest.getpixel((mid + r + i, mid))[0] for i in range(-3, 4)) > 60


def _words(part):
    """Every text in a face.json, its actions' and lamps' names among them."""
    if isinstance(part, str):
        return [part]
    return [w for p in (part.values() if isinstance(part, dict) else part if isinstance(part, list) else ()) for w in _words(p)]


@pytest.mark.parametrize("model", [m for m in FACE.consoles() if m.startswith("djm")])
def test_a_mixers_face_bears_no_trade_mark(model):
    with open(os.path.join(EMU, "players", model, "face.json"), encoding="utf-8") as f:
        words = _words(json.load(f))
    marks = re.compile(r"mag\s*vel|sonic\s*link|kuvo|rekordbox|serato|pioneer", re.I)
    # The keys and lists of the effects that run in that software say so.
    plain = re.compile(r"SERATO (DJ )?FX( \d| SELECT)?")
    assert [w for w in words if marks.search(w) and not plain.fullmatch(w)] == []
