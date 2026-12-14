# SPDX-License-Identifier: GPL-2.0-or-later
"""players/cdj3000x/face.json: the CDJ-3000X's top panel as a console face, drawn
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

import face as FACE  # noqa: E402
import virtual_deck as V  # noqa: E402


@pytest.fixture
def x3_app(tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    a = V.App(V.parse_args(["--model", "cdj3000x", "--decks", "1", "--relay", "127.0.0.1:1", "--vnc-base", "1",
                            "--hidden"]))
    view = a.decks[0]
    view.sent = []
    view.link.send = lambda tag, dg: view.sent.append(f"{tag} {dg}")
    yield a
    a.close()


def control(view, action):
    return next(c for c in view.face.controls if c.action == action)


def middle(view, c, share=0.5):
    x0, y0, x1, y1 = c.at if c.shape in (FACE.Shape.RECT, FACE.Shape.FADER) else (c.at[0], c.at[1]) * 2
    if c.shape == FACE.Shape.RECT:
        share = 0.5
    return (x0 + (x1 - x0) * share) * view.scale, (y0 + (y1 - y0) * share) * view.scale


def test_the_face_is_the_units_size_with_its_9_inch_screen_left_of_the_selector():
    face = FACE.load("cdj3000x")
    assert face.size == (987.0, 1401.6)
    x0, y0, x1, y1 = face.screen
    assert x1 < control_at(face, "select_turn")[0] and (x1 - x0) / FACE.UNITS_PER_MM == pytest.approx(205.6)


def control_at(face, action):
    return next(c.at for c in face.controls if c.action == action)


def test_every_hot_cue_pad_sits_in_one_row_a_to_h():
    face = FACE.load("cdj3000x")
    pads = [control_at(face, f"hot_cue_{p}") for p in "abcdefgh"]
    assert [p[1] for p in pads] == [pads[0][1]] * 8
    assert [p[0] for p in pads] == sorted(p[0] for p in pads)


def test_a_key_holds_its_frame_bit_under_the_decks_tag(x3_app):
    view = x3_app.decks[0]
    assert x3_app.window.title == "CDJ-3000X Virtual Deck"
    view.down(middle(view, control(view, "play_pause")))
    view.up((0, 0))
    view.down(middle(view, control(view, "hot_cue_c")))
    view.up((0, 0))
    assert view.sent == ["x31 e0x09:0x01:hold", "x31 e0x09:0x01:rel", "x31 e0x0d:0x04:hold", "x31 e0x0d:0x04:rel"]


def test_the_tempo_slider_reads_0_at_its_minus_end_on_top(x3_app):
    view = x3_app.decks[0]
    tempo = control(view, "tempo")
    view.down(middle(view, tempo, 0.0))
    view.up((0, 0))
    assert view.sent == ["x31 e0x1a:0:w16"]


def test_a_wheel_up_over_the_selector_moves_up_the_list(x3_app):
    view = x3_app.decks[0]
    view.wheel(middle(view, control(view, "select_turn")), 1)
    assert view.sent == ["x31 e0x12:-1:add16"]


def test_the_3000x_has_two_usb_ports_and_no_sd_slot_or_time_mode_key():
    face = FACE.load("cdj3000x")
    assert [p.kind for p in face.ports] == ["dark", "c"]
    assert not any(c.action == "time_mode_auto_cue" for c in face.controls)
    assert not any(t[2] in ("SD", "TIME MODE", "UTILITY", "MULTI PLAYER") for t in face.printed)


def test_the_usb_ports_and_quantize_and_slip_stack_left_of_the_screen():
    face = FACE.load("cdj3000x")
    ys = [control_at(face, a)[1] for a in ("usb_stop", "quantize", "slip_mode")]
    assert ys == sorted(ys)
    assert all(control_at(face, a)[2] < face.screen[0] for a in ("usb_stop", "quantize", "slip_mode"))


def test_the_vinyl_cdj_window_lights_vinyl_with_the_jog_mode_lamp(x3_app):
    view = x3_app.decks[0]
    jog_mode = control(view, "jog_mode")
    unlit, _ = view.art.key_sprite(jog_mode, False, False, "live")
    lit, _ = view.art.key_sprite(jog_mode, True, False, "live")
    assert jog_mode.kind == "jogmode" and unlit.tobytes() != lit.tobytes()


def test_the_tempo_reset_bar_lights_from_the_decks_lamp_frame(x3_app):
    view = x3_app.decks[0]
    frame = bytearray(0x3e)
    frame[0x0e] = 0x08                          # TEMPO RESET
    view.link._feed("x31 state pnl " + frame.hex())
    view.tick(time.monotonic())
    assert "led 0" in view.layers


def test_play_and_the_loop_keys_light_from_the_decks_lamp_frame(x3_app):
    view = x3_app.decks[0]
    frame = bytearray(0x3e)
    frame[0x13], frame[0x0d] = 0xFF, 0x18      # PLAY, loop IN and OUT
    view.link._feed("x31 state pnl " + frame.hex())
    view.tick(time.monotonic())
    assert view.lit == {"play_pause 1", "loop_in 1", "loop_out 1"}
