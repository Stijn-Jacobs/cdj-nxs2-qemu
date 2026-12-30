# SPDX-License-Identifier: GPL-2.0-or-later
"""A screen in a window of its own, for every face with one: off screen, on
made-up pictures, nothing on the network."""
import json
import os
import sys

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
pygame = pytest.importorskip("pygame")
from PIL import Image  # noqa: E402

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "app")
if APP not in sys.path:
    sys.path.insert(0, APP)

import face as FACE  # noqa: E402
import virtual_deck as V  # noqa: E402

RED = (200, 30, 30)
# Players whose real screen feels no finger, by their manuals.
NO_TOUCH = {"cdj350", "cdj400", "cdj850", "cdj900", "cdj900nxs", "cdj2000", "cdj2000nxs", "xdjrr", "xdjrx"}
PLAYERS = [m for m in FACE.models() if os.path.isfile(os.path.join(os.path.dirname(APP), "players", m, "model.conf"))]


@pytest.fixture
def start(tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    apps = []

    def make(model, room=(1920, 1032)):
        monkeypatch.setattr(V, "work_area", lambda: (0, 0, *room))
        app = V.App(V.parse_args(["--model", model, "--decks", "1", "--relay", "127.0.0.1:1", "--panel-port", "1",
                                  "--vnc-base", "1", "--hidden"]))
        apps.append(app)
        deck = app.decks[0]
        app.touched, app.typed = [], []
        app.relay.send = lambda tag, dg: app.touched.append(dg) or True
        deck.screen.pointer = lambda x, y, down: app.touched.append((x, y, down))
        deck.screen.key = lambda sym, down: app.typed.append((sym, down))
        return app

    yield make
    for app in apps:
        app.close()


def press(app, key, mod=0, window=None, kinds=(pygame.KEYDOWN, pygame.KEYUP)):
    for kind in kinds:
        app._event(pygame.event.Event(kind, key=key, mod=mod, unicode="", scancode=0, window=window or app.window))


def click(app, win, pos, button=1):
    for kind in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        app._event(pygame.event.Event(kind, pos=pos, button=button, window=win))


@pytest.mark.parametrize("model", PLAYERS)
def test_every_player_opens_its_screen_in_a_window(start, model):
    app = start(model)
    deck = app.decks[0]
    x0, y0, x1, y1 = [v * deck.scale for v in deck.face.lcd]
    on_screen = app._left() + (x0 + x1) / 2, (y0 + y1) / 2
    click(app, app.window, on_screen, 3)
    win = app.windows[deck.number]
    w, h = win.win.size
    assert abs(w / h - (x1 - x0) / (y1 - y0)) < 0.01        # the shape it has on the face
    app.touched.clear()
    click(app, win.win, (w // 2, h // 2))
    assert bool(app.touched) == deck.face.touch_screen == (model not in NO_TOUCH)
    press(app, pygame.K_F3, V.MOD)
    assert not app.windows and not deck.sinks and not app.typed


@pytest.mark.parametrize("model", ["cdj2000nxs", "xdjxz", "djs1000"])
def test_the_window_shows_the_picture_and_so_does_the_face(start, model):
    app = start(model)
    deck = app.decks[0]
    app.toggle_window(deck)
    win = app.windows[deck.number]
    for colour in (RED, (30, 200, 30)):         # the second within the face's own pace
        with deck.screen.rfb.lock:
            deck.screen.rfb.frame = Image.new("RGB", deck.face.frame, colour)
            deck.screen.rfb._publish()
        deck.tick(100.0)
    win.present()
    w, h = win.win.get_surface().get_size()
    for x, y in ((3, 3), (w - 4, h - 4)):       # it fills its window
        assert win.win.get_surface().get_at((x, y))[:3] == (30, 200, 30)
    deck.tick(101.0)                            # a picture held back is still drawn
    assert deck.lcd.get_at((5, 5))[:3] == (30, 200, 30)


@pytest.mark.parametrize("model", ["cdj400", "cdj900"])
def test_a_screen_drawn_from_the_panel_frame_comes_at_both_sizes(start, model):
    deck = start(model).decks[0]
    deck.screen.set_views({"face": (200, 80), "window": (800, 320)})
    assert {n: p.size for n, p in deck.screen.take_frame().items()} == {"face": (200, 80), "window": (800, 320)}


def test_f3_stays_the_players_own_key_where_it_has_one(start):
    app = start("xdjxz" if "F3" in start("xdjxz").decks[0].key_rows else "opusquad")
    deck = app.decks[0]
    assert "F3" in deck.key_rows
    press(app, pygame.K_F3)
    assert not app.windows and app.touched
    app.touched.clear()
    press(app, pygame.K_F3, V.MOD, kinds=(pygame.KEYDOWN,))
    press(app, pygame.K_F3, kinds=(pygame.KEYUP,))      # Ctrl let go first
    assert app.windows and not app.touched and not app.typed


def test_f11_fills_the_monitor_the_window_is_on_and_back(start):
    app = start("cdj2000nxs")
    press(app, pygame.K_F3)
    win = app.windows[1]
    calls = []
    win.win = type("Win", (), {"id": win.win.id, "destroy": win.win.destroy, "set_windowed": lambda s: calls.append("back"),
                               "set_fullscreen": lambda s, desktop: calls.append("full")})()
    for _ in range(2):
        press(app, pygame.K_F11, window=win.win)
    assert calls == ["full", "back"] and not app.typed


def test_a_window_is_no_larger_than_there_is_room_for(start):
    app = start("cdj3000", room=(1024, 600))
    press(app, pygame.K_F3)
    w, h = app.windows[1].win.size
    assert w <= 1024 and h <= 600 - V.TITLE_BAR


def test_a_mixer_whose_display_is_dark_opens_none(start):
    app = start("djm450")
    press(app, pygame.K_F3)
    assert not app.windows


def test_a_booth_started_with_its_screens_in_windows_keeps_them_open(tmp_path, monkeypatch):
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    monkeypatch.setattr(V, "work_area", lambda: (0, 0, 1920, 1032))
    units = []
    for n, model in {1: "xdj700", 2: "cdj2000nxs"}.items():
        attach = tmp_path / f"unit{n}.json"
        attach.write_text(json.dumps(["--prefix", f"booth{n}", "--relay", "127.0.0.1:1", "--panel-port", "1",
                                      "--vnc-base", "1"]))
        units.append({"channel": n, "model": model, "attach": str(attach)})
    path = tmp_path / "booth.json"
    path.write_text(json.dumps({"title": "Booth", "units": units, "state": str(tmp_path / "state.json")}))
    for _ in range(2):                  # the second start finds them remembered as open
        app = V.App(V.parse_args(["--booth", str(path), "--screen", "window", "--hidden"]))
        assert set(app.windows) == {1, 2}
        press(app, pygame.K_F3, V.MOD)
        assert len(app.windows) == 1
        press(app, pygame.K_F3, V.MOD)
        app.close()
