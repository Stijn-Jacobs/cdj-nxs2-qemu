# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-3000X face in the app: its HOT CUE keys lit from the player's lamp
frame, the jog's top plate as the touch the player reads, and the SLIP REV
lever."""
import os
import sys
import time

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
pygame = pytest.importorskip("pygame")

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "app")
if APP not in sys.path:
    sys.path.insert(0, APP)

import virtual_deck as V  # noqa: E402
from players.cdj3000x import actions as x3  # noqa: E402


@pytest.fixture
def view(tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    app = V.App(V.parse_args(["--model", "cdj3000x", "--relay", "127.0.0.1:1", "--vnc-base", "1", "--hidden"]))
    v = app.decks[0]
    v.sent = []
    v.link.send = lambda tag, dg: v.sent.append(f"{tag} {dg}")
    yield v
    app.close()


def control(view, name):
    return next(c for c in view.face.controls if c.name == name)


def point(view, x, y):
    return x * view.scale, y * view.scale


def feed(view, frame):
    view.link._feed("x31 state pnl " + bytes(frame).hex())
    view.tick(time.monotonic())


def test_a_hot_cue_key_lights_in_the_colour_the_player_sends_and_an_empty_one_stays_dark(view):
    frame = bytearray(0x3e)
    for off in x3.RGB_LAMPS.values():
        frame[off:off + 3] = bytes((9, 9, 12))
    a = x3.RGB_LAMPS["hot_cue_a"]
    frame[a:a + 3] = bytes((255, 85, 0))
    feed(view, frame)
    assert view.pad_rgb["hot_cue_a 1"] == (255, 85, 0) and "hot_cue_a 1" in view.layers
    assert view.pad_rgb.get("hot_cue_b 1", (0, 0, 0)) == (0, 0, 0) and "hot_cue_b 1" not in view.layers


def test_a_hand_on_the_jogs_top_plate_touches_it_and_one_on_the_rim_does_not(view):
    jog = control(view, "jog 1")
    cx, cy, r = jog.at
    view.down(point(view, cx + r * 0.5, cy))
    view.up(point(view, cx + r * 0.5, cy))
    assert view.sent[:1] == ["x31 e0x22:0x02:hold"] and view.sent[-1] == "x31 e0x22:0x02:rel"
    view.sent.clear()
    view.down(point(view, cx + r * 0.9, cy))
    view.up(point(view, cx + r * 0.9, cy))
    assert not [s for s in view.sent if "e0x22:0x02" in s]


def test_the_reverse_lever_stays_where_it_is_put(view):
    lever = control(view, "direction_rev 1")
    x0, y0, x1, y1 = lever.at
    middle = point(view, (x0 + x1) / 2, (y0 + y1) / 2)
    view.down(middle)
    view.up(middle)
    assert view.sent == [f"x31 {x3.ACTIONS['direction_rev'].hold_datagram()}"]
    view.down(middle)
    view.up(middle)
    assert view.sent[-1] == f"x31 {x3.ACTIONS['direction_rev'].release_datagram()}" and len(view.sent) == 2
