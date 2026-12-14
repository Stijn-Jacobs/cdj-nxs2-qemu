# SPDX-License-Identifier: GPL-2.0-or-later
"""players/cdj3000/face.json: the CDJ-3000's top panel as a console face, drawn
off screen and driven through the view's own mouse handlers."""
import os
import sys
import time

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
pytest.importorskip("pygame")

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "app")
if APP not in sys.path:
    sys.path.insert(0, APP)

from players.cdj3000 import actions as cdj3000_actions  # noqa: E402
import face as FACE  # noqa: E402
import virtual_deck as V  # noqa: E402


@pytest.fixture
def view(tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    a = V.App(V.parse_args(["--model", "cdj3000", "--decks", "1", "--relay", "127.0.0.1:1", "--vnc-base", "1",
                            "--hidden"]))
    v = a.decks[0]
    v.sent = []
    v.link.send = lambda tag, dg: v.sent.append(f"{tag} {dg}")
    yield v
    a.close()


def control(face, action):
    return next(c for c in face.controls if c.action == action)


def click(view, action):
    c = control(view.face, action)
    x, y = c.at[:2] if len(c.at) == 3 else ((c.at[0] + c.at[2]) / 2, (c.at[1] + c.at[3]) / 2)
    view.down((x * view.scale, y * view.scale))
    view.up((0, 0))


def test_the_face_drives_every_action_of_the_panel_but_the_jogs_own_parts():
    drawn = {c.action for c in FACE.load("cdj3000").controls if c.action}
    assert set(cdj3000_actions.ACTIONS) - drawn == {"jog_touch", "slip_reverse", "tempo_inverted"}


def test_the_3000_has_one_usb_port_an_sd_slot_and_the_time_mode_key():
    face = FACE.load("cdj3000")
    assert len(face.ports) == 1
    assert {"SD", "JOG ADJUST", "DIRECTION", "MULTI PLAYER"} <= {t[2] for t in face.printed}
    ys = [control(face, a).at[1] for a in ("usb_stop", "time_mode", "slip_mode", "hot_cue_call_delete")]
    assert ys == sorted(ys)
    assert control(face, "slip_mode").at[1] == control(face, "quantize").at[1]


def test_a_key_holds_its_frame_bit_under_the_decks_tag(view):
    click(view, "time_mode")
    click(view, "play_pause")
    assert view.sent == ["x31 e0x0b:0x40:hold", "x31 e0x0b:0x40:rel", "x31 e0x05:0x01:hold", "x31 e0x05:0x01:rel"]


def test_the_keys_light_from_the_players_lamp_frame(view):
    frame = bytearray(0x3e)
    frame[0x02], frame[0x03], frame[0x07] = 0x2C, 0x5C, 0x01       # BEAT SYNC and MASTER lit, QUANTIZE dim, PLAY
    view.link._feed("x31 state pnl " + frame.hex())
    view.tick(time.monotonic())
    assert view.lit == {"sync 1", "master 1", "play_pause 1"}


@pytest.mark.parametrize("share, touched", [(0.9, False), (0.5, True)])
def test_a_drag_round_the_jog_turns_its_counter_and_touches_the_top_plate(view, share, touched):
    cx, cy, r = control(view.face, "jog").at
    view.down((cx * view.scale, (cy - r * share) * view.scale))
    view.drag(((cx + r * share) * view.scale, cy * view.scale))
    time.sleep(0.1)         # the jog's own thread sends the turn
    assert any(line.startswith("x31 e0x1a:") for line in view.sent)
    assert any(line.startswith("x31 e0x1c:") and ":65535:" not in line for line in view.sent)
    assert ("x31 e0x1e:0x02:hold" in view.sent) == touched


def test_the_tempo_slider_catches_on_its_centre(view):
    x, top, _, bottom = control(view.face, "tempo").at
    middle = (top + bottom) / 2
    view.down((x * view.scale, middle * view.scale))
    view.drag((x * view.scale, top * view.scale))
    view.drag((x * view.scale, (middle - 1) * view.scale))
    assert view.sent[-1] == "x31 e0x16:32768:w16"
