# SPDX-License-Identifier: GPL-2.0-or-later
"""app/, the virtual deck: its window drawn off screen (SDL's dummy video
driver), the mouse and keys driven by posted events, nothing on the network --
the relay and VNC ports are ones nothing listens on."""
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

import gfx  # noqa: E402
import virtual_deck as V  # noqa: E402
from players.cdj2000nxs2 import layout as L  # noqa: E402


def test_keysym_maps_the_decks_keys():
    assert gfx.keysym(pygame.K_SPACE) == 0x20
    assert gfx.keysym(pygame.K_a) == 0x61
    assert gfx.keysym(pygame.K_MINUS) == 0x2D
    assert gfx.keysym(pygame.K_RETURN) == 0xFF0D
    assert gfx.keysym(pygame.K_UP) == 0xFF52
    assert gfx.keysym(pygame.K_LSHIFT) == 0xFFE1
    assert gfx.keysym(pygame.K_F1) == 0xFFBE
    assert gfx.keysym(pygame.K_F12) == 0xFFC9
    assert gfx.keysym(pygame.K_KP5) == 0xFFB5


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    a = V.App(V.parse_args(["--decks", "1", "--relay", "127.0.0.1:1", "--vnc-base", "1",
                            "--hidden"]))
    deck = a.decks[0]
    deck.sent, deck.keys_sent = [], []
    a.relay.send = lambda tag, dg: deck.sent.append(dg)
    deck.screen.key = lambda sym, down: deck.keys_sent.append((sym, down))
    yield a
    a.close()


def post(app, kind, **kw):
    kw.setdefault("window", app.window)
    app._event(pygame.event.Event(kind, **kw))


def at(app, x, y):
    """Face units to window points."""
    s = app.decks[0].scale
    return app._left() + x * s, y * s


def test_window_draws_the_face_at_its_pixel_ratio(app):
    app._present(True)
    img = app.snapshot()
    w, h = app.window.size
    assert img.size == (round(w * app.ratio), round(h * app.ratio))
    # The face is drawn, not left at the background.
    assert len(img.crop((0, 0, img.width, img.height // 2)).getcolors(1 << 20)) > 50


def test_a_panel_key_click_sends_its_datagrams(app):
    deck = app.decks[0]
    play = next(k for k in L.KEYS if "play" in k.name.lower())
    x0, y0, x1, y1 = play.bounds()
    pos = at(app, (x0 + x1) / 2, (y0 + y1) / 2)
    post(app, pygame.MOUSEBUTTONDOWN, pos=pos, button=1)
    post(app, pygame.MOUSEBUTTONUP, pos=pos, button=1)
    assert len(deck.sent) == 2              # down and up


def test_keys_go_to_the_deck_and_f2_docks_the_screen(app):
    deck = app.decks[0]
    for kind in (pygame.KEYDOWN, pygame.KEYUP):
        post(app, kind, key=pygame.K_SPACE, mod=0, unicode="", scancode=0)
    assert deck.keys_sent == [(0x20, True), (0x20, False)]
    post(app, pygame.KEYDOWN, key=pygame.K_F2, mod=0, unicode="", scancode=0)
    assert app.mode == "dock"
    assert [type(v).__name__ for v, _ in app.views] == ["FaceDeckView", "DockView"]
    assert app.window.size[0] >= app.content_size[0]


def test_f3_opens_the_screen_in_a_touchable_window_and_closes_it(app):
    deck, touched = app.decks[0], []
    deck.screen.pointer = lambda x, y, down: touched.append((x, y, down))
    post(app, pygame.KEYDOWN, key=pygame.K_F3, mod=0, unicode="", scancode=0)
    win = app.windows[1]
    assert win.view.size == (800, 480)
    post(app, pygame.MOUSEBUTTONDOWN, window=win.win, pos=(400, 240), button=1)
    post(app, pygame.MOUSEBUTTONUP, window=win.win, pos=(400, 240), button=1)
    assert touched == [(400, 240, True), (400, 240, False)]
    post(app, pygame.KEYDOWN, key=pygame.K_F3, mod=0, unicode="", scancode=0)
    assert not app.windows and deck.keys_sent == []


def test_the_selector_turns_and_pushes_over_the_keys_round_it(app):
    deck = app.decks[0]
    cx, cy, r = L.SELECT
    for x, y in ((cx, cy), (cx, cy - r)):
        post(app, pygame.MOUSEBUTTONDOWN, pos=at(app, x, y), button=1)
        post(app, pygame.MOUSEBUTTONUP, pos=at(app, x, y), button=1)
    app.mouse = at(app, cx, cy)
    post(app, pygame.MOUSEWHEEL, x=0, y=-1, flipped=False)
    assert deck.sent == ["0x11:1:0:hold", "0x11:1:0:rel", "0x0e:1:0:rot"]


def publish_ring(app, byte2):
    """MAIN's panel frame for the deck, as the relay hands it on, with byte 2 set."""
    frame = bytearray(40)
    frame[2] = byte2
    st = app.relay.state(app.decks[0].tag)
    st.pnl, st.seen = bytes(frame), time.monotonic()


def test_the_jog_ring_reads_white_and_red_levels(app):
    st = app.relay.state(app.decks[0].tag)
    assert st.ring(2) == (0, 0)             # nothing published yet
    publish_ring(app, 0xCC)                 # what a deck that is up sends
    assert st.ring(2) == (3, 0)
    publish_ring(app, 0xC3)
    assert st.ring(2) == (0, 3)
    st.seen = float("-inf")                 # the deck went quiet
    assert st.ring(2) == (0, 0)


def test_the_jog_outer_ring_lights_in_the_colour_main_sends(app):
    deck = app.decks[0]
    cx, cy, r = L.JOG
    spot = (round(cx * deck.px), round((cy - r + 6) * deck.px))

    def ring_at(byte2):
        publish_ring(app, byte2)
        deck.tick(time.monotonic())
        return deck.snapshot().getpixel(spot)

    dark = ring_at(0x00)
    white = ring_at(0xCC)
    red = ring_at(0xC3)
    dim = ring_at(0xC4)                     # white at level 1
    assert min(white) > max(dark) + 80
    assert red[0] > 200 and red[1] < 80 and red[2] < 80
    assert max(dark) < max(dim) < min(white)
    assert ring_at(0x00) == dark            # and back off


def test_the_centre_display_shows_the_cue_mark_and_flags_main_sends(app):
    deck = app.decks[0]
    st = app.relay.state(app.decks[0].tag)
    frame = bytearray(40)
    frame[7:10] = bytes((0x4b, 0x40, 0x19))     # a cue mark, audio memory, position 24
    st.pnl, st.seen = bytes(frame), time.monotonic()
    deck.tick(time.monotonic())
    shown = deck.jog_display
    assert (deck.pointer_step, shown.cue, shown.audio_memory) == (25, 74, True)
    assert not shown.vinyl and not shown.touch
    centre = (round(L.JOG[0] * deck.px), round(L.JOG[1] * deck.px))
    plain = deck.snapshot().getpixel(centre)
    frame[8] = 0x78                             # VINYL, the platter touched
    st.pnl = bytes(frame)
    deck.tick(time.monotonic())
    assert deck.jog_display.vinyl and deck.jog_display.touch
    assert deck.snapshot().getpixel(centre) != plain     # the VINYL segment in the middle


def test_two_equal_decks_stand_side_by_side_with_their_screens_docked_by_f2(tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    a = V.App(V.parse_args(["--decks", "2", "--relay", "127.0.0.1:1", "--vnc-base", "1", "--hidden"]))
    try:
        assert [(v.number, v.tag) for v, _ in a.views] == [(1, "show1"), (2, "show2")]
        assert [h[0] for m in a.machines for h in m.health()] == ["Deck 1", "Deck 2"]
        post(a, pygame.KEYDOWN, key=pygame.K_F2, mod=0, unicode="", scancode=0)
        assert [type(v).__name__ for v, _ in a.views] == ["FaceDeckView", "DockView", "FaceDeckView"]
    finally:
        a.close()
