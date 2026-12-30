# SPDX-License-Identifier: GPL-2.0-or-later
"""The booth in one window: units of different models in one app, off screen,
each with a made-up screen and a line of its own."""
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

COLOURS = {1: (200, 30, 30), 2: (30, 200, 30), 3: (40, 60, 220), 4: (210, 200, 40)}


def show(deck, picture):
    """A picture as if the deck's display board had sent it."""
    with deck.screen.rfb.lock:
        deck.screen.rfb.frame = picture
        deck.screen.rfb._publish()


def tell(tmp_path, units, speed=None):
    (tmp_path / "state.json").write_text(json.dumps({"units": units, "speed": speed}))


def health(app):
    app._follow_booth()
    return {name: (words, ok) for name, words, ok in app._health()}


@pytest.fixture
def booth(tmp_path, monkeypatch):
    """booth({channel: model}, room) -> the App, its units started unless `started` is False."""
    monkeypatch.setenv("CDJ_APP_CACHE", str(tmp_path / "art"))
    apps = []

    def make(models, room=(1920, 1032), started=True):
        monkeypatch.setattr(V, "work_area", lambda: (0, 0, *room))
        units = []
        for n, model in models.items():
            attach = tmp_path / f"unit{n}.json"
            if started:
                attach.write_text(json.dumps(["--prefix", f"booth{n}", "--relay", "127.0.0.1:1", "--panel-port", "1",
                                              "--vnc-base", "1"]))
            units.append({"channel": n, "model": model, "attach": str(attach)})
        path = tmp_path / "booth.json"
        tell(tmp_path, {n: "running" for n in models} if started else {})
        path.write_text(json.dumps({"title": "Test Booth", "units": units, "state": str(tmp_path / "state.json")}))
        a = V.App(V.parse_args(["--booth", str(path), "--hidden"]))
        a.sent = []
        for d in a.decks:
            d.link = type("Link", (), {"__getattr__": lambda s, k, o=d.link: getattr(o, k),
                                       "send": lambda s, tag, dg, n=d.number: a.sent.append((n, tag, dg)) or True})()
            if d.number:
                show(d, Image.new("RGB", d.face.frame, COLOURS[d.number]))
        a._tick(0.0)
        a._present(True)
        apps.append(a)
        return a

    yield make
    for a in apps:
        a.close()


def views(app):
    return {(v.deck.number, "screen") if isinstance(v, V.StripView) else (v.number, "face"): at for v, at in app.views}


def test_a_booth_draws_different_models_at_one_scale_on_one_line(booth):
    app = booth({0: "djm450", 1: "cdj2000nxs2", 2: "xdj700"})
    assert app.window.title == "Test Booth" and app.window.size == (1920, 1000)
    assert set(views(app)) == {(0, "face"), (1, "face"), (2, "face")}
    by = {v.number: (v, at) for v, at in app.views}
    assert by[1][1][0] < by[0][1][0] < by[2][1][0]
    wide = {n: v.size[0] / FACE.size_mm(v.face)[0] for n, (v, _) in by.items()}
    assert max(wide.values()) - min(wide.values()) < 0.01
    assert len({at[1] + v.size[1] for v, at in by.values()}) == 1


def test_a_click_reaches_the_unit_under_it_on_its_own_line(booth):
    app = booth({0: "djm450", 1: "cdj2000nxs2", 2: "xdj700"})
    deck = next(d for d in app.decks if d.number == 2)
    key = deck.face.key_named("PLAY/PAUSE")
    (x0, y0, x1, y1), at = key.rect or (key.circle[0], key.circle[1]) * 2, views(app)[2, "face"]
    pos = round(at[0] + (x0 + x1) / 2 * deck.scale), round(at[1] + (y0 + y1) / 2 * deck.scale)
    for kind in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        app._event(pygame.event.Event(kind, pos=pos, button=1, window=app.window))
    assert [(n, dg) for n, _tag, dg in app.sent] == [(2, "0x10:1:0:hold"), (2, "0x10:1:0:rel")]


def test_a_booth_of_four_shows_the_others_as_their_screens_and_swaps_them_in(booth):
    app = booth({0: "djm450", 1: "cdj2000nxs2", 2: "cdj2000nxs2", 3: "xdj1000mk2", 4: "cdj2000"})
    assert set(views(app)) == {(0, "face"), (1, "face"), (2, "face"), (3, "screen"), (4, "screen")}

    def middle(view, at):
        return app.snapshot().getpixel((round((at[0] + view.size[0] / 2) * app.ratio),
                                        round((at[1] + 20 + (view.size[1] - 20) / 2) * app.ratio)))
    for v, at in list(app.views):
        if isinstance(v, V.StripView):
            assert middle(v, at) == COLOURS[v.deck.number]
    strip, at = next((v, at) for v, at in app.views if isinstance(v, V.StripView) and v.deck.number == 3)
    pos = at[0] + strip.size[0] // 2, at[1] + strip.size[1] // 2
    app._event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pos, button=1, window=app.window))
    app._event(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=pos, button=1, window=app.window))
    assert set(views(app)) == {(0, "face"), (3, "face"), (1, "face"), (2, "screen"), (4, "screen")}
    assert app.sent == []                   # the click was for the window, not the deck
    app._tick(0.0)
    deck = next(d for d in app.decks if d.number == 3)
    x, y = deck.lcd_pos[0] + deck.lcd_size[0] // 2, deck.lcd_pos[1] + deck.lcd_size[1] // 2
    assert deck.snapshot().getpixel((x, y)) == COLOURS[3]


def test_one_unit_large_and_back(booth):
    app = booth({0: "djm450", 1: "cdj2000nxs2", 2: "xdj700"})
    small = next(d for d in app.decks if d.number == 2).scale
    app.show_booth(2)
    assert set(views(app)) == {(2, "face"), (1, "screen")}
    assert next(d for d in app.decks if d.number == 2).scale > small
    app.show_booth(0)
    assert set(views(app)) == {(0, "face"), (1, "screen"), (2, "screen")}
    app.show_booth()
    assert set(views(app)) == {(0, "face"), (1, "face"), (2, "face")}


def test_units_are_drawn_before_they_have_started(booth):
    app = booth({0: "djm450", 1: "cdj2000nxs2"}, started=False)
    assert set(views(app)) == {(0, "face"), (1, "face")}
    assert health(app) == {"DJM-450": ("starting", False), "Deck 1": ("starting", False)}
    assert not app.machines[1].relay.thread.is_alive()


def test_a_machine_joins_the_window_when_its_start_has_its_ports(booth, tmp_path):
    app = booth({0: "djm450", 1: "cdj2000nxs2"}, started=False)
    mixer, waiting, places = *app.machines, views(app)
    app.focus = waiting.decks[0]
    (tmp_path / "unit1.json").write_text(json.dumps(["--prefix", "booth1", "--relay", "127.0.0.1:1", "--vnc-base", "7"]))
    tell(tmp_path, {0: "running", 1: "starting"})
    assert health(app)["Deck 1"] == ("starting", False)
    joined = app.machines[1]
    assert app.machines[0] is mixer and joined is not waiting and joined.relay.thread.is_alive()
    assert joined.decks[0].tag == "booth11" and joined.decks[0].screen.rfb.addr[1] == 8
    assert app.focus is joined.decks[0] and views(app) == places
    app._follow_booth()
    assert app.machines[1] is joined        # and it stays the same one
    (tmp_path / "unit1.json").unlink()
    tell(tmp_path, {0: "running", 1: "stopped"})
    assert health(app)["Deck 1"] == ("stopped", False) and app.machines[1] is joined


def test_the_status_says_who_plays_and_when_the_booth_is_behind(booth, tmp_path, monkeypatch):
    app = booth({0: "djm900nxs2", 1: "cdj2000nxs2", 2: "cdj2000nxs2"})
    mixer, one, two = [d for d in app.decks]
    for d in (one, two):
        monkeypatch.setattr(type(d.screen), "connected", True)
        monkeypatch.setattr(d, "health", lambda: ("", "", True))
    monkeypatch.setattr(mixer, "health", lambda: ("", "", True))
    clock = [100.0]
    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    lit = {1: lambda t: True, 2: lambda t: t % 1 < 0.5}         # one plays, two is paused
    for _ in range(30):
        clock[0] += 0.1
        for d in (one, two):
            d._watch_play(clock[0], lit[d.number](clock[0]))
    assert health(app) == {"DJM-900NXS2": ("running", True), "Deck 1": ("playing", True), "Deck 2": ("running", True)}
    tell(tmp_path, {0: "running", 1: "running", 2: "running"}, 0.87)
    assert health(app)["DJM-900NXS2"] == ("running  \u00b7  behind real time (87%)", False)


def press(app, key, mod=0, down=(True, False)):
    for d in down:
        app._event(pygame.event.Event(pygame.KEYDOWN if d else pygame.KEYUP, key=key, mod=mod, unicode="",
                                      scancode=0, window=app.window))


def move(app, number):
    """The mouse onto a unit, near its left edge where no control is."""
    v, at = next((v, at) for v, at in app.views if getattr(getattr(v, "deck", v), "number") == number)
    app._event(pygame.event.Event(pygame.MOUSEMOTION, pos=(at[0] + 2, at[1] + v.size[1] - 3), rel=(0, 0),
                                  buttons=(0, 0, 0), window=app.window))


def edge(app, number):
    """The colour just outside a unit's left side, half way down."""
    app._present()
    v, at = next((v, at) for v, at in app.views if getattr(getattr(v, "deck", v), "number") == number)
    return app.window.get_surface().get_at((round((at[0] - 3) * app.ratio), round((at[1] + v.size[1] / 2) * app.ratio)))[:3]


def keys_of(app):
    got = []
    for d in app.decks:
        d.screen.key = lambda sym, down, n=d.number: got.append((n, sym, down))
    return got


def test_the_unit_under_the_mouse_has_the_edge_and_gets_the_keys(booth):
    app = booth({0: "djm450", 1: "cdj2000nxs2", 2: "xdj700"})
    got = keys_of(app)
    assert edge(app, 1) == app.EDGE and edge(app, 2) == V.BG        # the first deck to begin with
    move(app, 2)
    assert edge(app, 2) == app.EDGE and edge(app, 1) == V.BG and edge(app, 0) == V.BG
    press(app, pygame.K_SPACE, down=(True,))
    move(app, 1)
    press(app, pygame.K_SPACE, down=(False,))
    assert got == [(2, 0x20, True), (2, 0x20, False)]       # let go where it was pressed


def test_the_shortcuts_make_a_unit_large_and_reach_no_deck(booth):
    app = booth({0: "djm450", 1: "cdj2000nxs2", 2: "xdj700"})
    got, everything = keys_of(app), set(views(app))
    ctrl = pygame.K_LMETA if V.MAC else pygame.K_LCTRL
    press(app, ctrl, down=(True,))
    press(app, pygame.K_2, V.MOD, down=(True,))
    press(app, ctrl, down=(False,))
    press(app, pygame.K_2, down=(False,))           # Ctrl was let go first
    assert (app.big, set(views(app))) == (2, {(2, "face"), (1, "screen")})
    press(app, pygame.K_2, V.MOD)
    assert app.big is None and set(views(app)) == everything
    press(app, pygame.K_0, V.MOD)
    assert app.big == 0
    press(app, pygame.K_b, V.MOD)
    assert app.big is None
    for key in (pygame.K_5, pygame.K_w, pygame.K_q):        # no such unit, no such shortcut
        press(app, key, V.MOD)
    assert app.big is None and app.running and got == []
    press(app, pygame.K_2)
    press(app, pygame.K_b)
    assert got == [(1, 0x32, True), (1, 0x32, False), (1, 0x62, True), (1, 0x62, False)]


def test_a_click_on_a_units_name_in_the_status_bar_makes_it_large(booth):
    app = booth({0: "djm450", 1: "cdj2000nxs2", 2: "xdj700"})
    x0, x1, what = next(s for s in app.status.spots if s[2] == 1)
    for big in (1, None):
        app._event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=((x0 + x1) / 2, app.window.size[1] - 5), button=1,
                                      window=app.window))
        assert app.big == big


def test_no_players_keyboard_has_the_booths_shortcuts():
    """Ctrl, Cmd and F1 are in no key table a booth's player is played by."""
    import re
    emu = os.path.dirname(APP)
    boards = [os.path.join(at, f) for at, _, files in os.walk(os.path.join(emu, "hw", "dj")) for f in files if f.endswith(".c")]
    for path in boards:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        assert not re.search(r"\{\s*Q_KEY_CODE_(CTRL|CTRL_R|META_L|META_R|F1)\b", text), path
    sys.path.insert(0, os.path.join(emu, "midi"))
    import cdj_actions
    assert not {k for k, *_ in cdj_actions.KEYS} & {"CTRL", "LEFTCTRL", "F1"}


def test_the_drawn_controls_and_the_edge_follow_the_controller(booth):
    app = booth({0: "djm450", 1: "cdj2000nxs2", 2: "cdj2000nxs2"})
    mixer, one, two = app.decks
    play = next(k for k in one.face.keys if k.name == "play")
    relay = app.machines[1].relay
    relay._feed(f"{one.tag} sent {play.datagram('hold')}")
    for i in range(2000):                                   # a turning platter does not push it out
        relay._feed(f"{one.tag} sent 0x08:{i % 256}:0:lvl")
    relay._feed(f"{one.tag} sent 0x04:254:0:lvl")
    one.tick(10.0)
    assert "play" in one.far and "play" in one.key_layers and one.slider.pos == 1.0
    assert "play" not in two.far
    relay._feed(f"{one.tag} sent {play.datagram('rel')}")
    one.tick(10.1)
    assert "play" not in one.far
    relay._feed(f"{one.tag} sent {play.datagram('hold')[:-len('0:hold')]}150:or")
    one.tick(11.0)
    assert "play" in one.far
    one.tick(11.2)
    assert "play" not in one.far                            # its time ran out
    fader = next(c for c in mixer.face.controls if c.action == "ch1_fader")
    app.machines[0].relay._feed(f"{mixer.tag}1 sent {mixer.levels[fader.name].action.at(0.5)}")
    mixer.tick(11.2)
    assert abs(mixer.levels[fader.name].pos - 0.5) < 0.01

    app.line = V.BoothLine(1)
    app.line._feed(b'{"controller": null, "wanted": "roland-dj-202"}')
    assert health(app)["Controller"] == ("not found", False)
    app.line._feed(b'{"controller": "Roland DJ-202"}')
    assert health(app)["Controller"] == ("Roland DJ-202", True)
    app.focus = one
    app.line._feed(b'{"touched": 2}')
    app._follow_line()
    assert app.focus is two


def click(app, box, down=pygame.MOUSEBUTTONDOWN):
    app._event(pygame.event.Event(down, pos=((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), button=1, window=app.window))


def test_the_tour_goes_by_what_the_user_does_and_is_shown_once(booth, tmp_path, monkeypatch):
    app = booth({0: "djm450", 1: "cdj2000nxs2", 2: "xdj700"}, started=False)
    app.booth.memory = V.Booth(str(tmp_path / "booth.json")).memory.__class__(str(tmp_path / "memory.json"))
    app.start_tour()
    tour, at = app.tour, [0.0]

    def on():
        for _ in range(3):
            at[0] += 2
            app.tour and app.tour.tick(app, at[0])
    app._present()
    assert all(y >= tour.H for _v, (_x, y) in app.views)            # it covers no unit
    got = keys_of(app)
    press(app, pygame.K_SPACE)
    assert [g[0] for g in got] == [1, 1]                            # the keys go on
    assert "still starting" in tour.steps[1].words(app)[1]
    on()
    assert tour.at == 0
    move(app, 2)
    on()
    assert tour.at == 1
    monkeypatch.setattr(app.decks[1], "playing", lambda: True)
    on()
    assert tour.at == 2
    on()
    assert tour.at == 2
    mixer = app.decks[0]
    fader = next(c for c in mixer.face.controls if c.action == "ch2_fader")
    mixer.levels[fader.name].set(0.9 if mixer.levels[fader.name].pos < 0.5 else 0.1)
    on()
    assert tour.at == 3
    app._present()
    click(app, tour.buttons[0])                                     # Next
    assert tour.over and app.tour is tour
    app._present()
    click(app, tour.buttons[0])                                     # Close
    assert app.tour is None and json.loads((tmp_path / "memory.json").read_text()) == {"tour": "seen"}
    press(app, pygame.K_F1)
    assert app.help and app._present() is None
    x, y = app._help_at()
    b = next(b for b in app.help.buttons if b[4] == "tour")
    click(app, (x + b[0], y + b[1], x + b[2], y + b[3]))            # and again when asked for
    assert app.help is None and app.tour


def button(app, number):
    """Where unit `number`'s own window button is in the status bar."""
    app._present(True)
    i = [m.channel for m in app.machines].index(number)
    x0, x1, _ = next(s for s in app.status.spots if s[2] == (V.StatusBar.OWN, i))
    y = app.window.size[1] - 5
    return x0, y, x1, y


def in_window(win, kind, pos, **more):
    return pygame.event.Event(kind, pos=pos, window=win.win, **more)


def test_a_deck_goes_to_a_window_of_its_own_and_back(booth):
    app = booth({0: "djm450", 1: "cdj2000nxs2", 2: "xdj700"})
    all_in, two = views(app), app.machines[2].decks[0]
    click(app, button(app, 2))
    win = app.own[2]
    assert win.deck is two and set(views(app)) == {(0, "face"), (1, "face")} and not two.away
    # Over the booth's window, so on the same monitor.
    assert 0 <= win.win.position[0] - app.window.position[0] < app.window.size[0]
    play = next(k for k in two.face.keys if k.name == "PLAY/PAUSE")
    x, y = play.circle[:2] if play.circle else ((play.rect[0] + play.rect[2]) / 2, (play.rect[1] + play.rect[3]) / 2)
    sent = []
    two.link.send = lambda tag, datagram: sent.append(datagram)
    at = win.at[0] + x * two.scale, win.at[1] + y * two.scale
    app._event(in_window(win, pygame.MOUSEBUTTONDOWN, at, button=1))
    app._event(in_window(win, pygame.MOUSEBUTTONUP, at, button=1))
    assert [s.rpartition(":")[2] for s in sent] == ["hold", "rel"] and app.focus is two
    win.present(1.0, app.EDGE)
    assert win.win.get_surface().get_at((round((win.at[0] - 3) * win.ratio),
                                         round(win.win.size[1] / 2 * win.ratio)))[:3] == app.EDGE
    got = keys_of(app)
    press(app, pygame.K_SPACE)
    assert [g[0] for g in got] == [2, 2]
    app._event(pygame.event.Event(pygame.WINDOWCLOSE, window=win.win))
    assert app.running and app.own == {} and set(views(app)) == set(all_in)
    press(app, pygame.K_o, V.MOD)                       # and by its key, for the active one
    assert list(app.own) == [2]
    press(app, pygame.K_o, V.MOD)
    assert app.own == {}


def test_the_last_one_stays_in_the_booths_window(booth):
    app = booth({0: "djm450", 1: "cdj2000nxs2"})
    app.toggle_own(0)
    app.toggle_own(1)
    assert list(app.own) == [0] and set(views(app)) == {(1, "face")}


def test_a_window_opens_where_it_was_but_never_on_a_monitor_that_is_gone(booth, tmp_path, monkeypatch):
    monkeypatch.setattr(V.UW, "monitors", lambda: [[1920, 1080], [2560, 1440]])
    app = booth({0: "djm450", 1: "cdj2000nxs2", 2: "xdj700"})
    app.booth.memory = memory = type(app.booth.memory)(str(tmp_path / "memory.json"))
    assert app.own == {}                                # nothing goes out by itself
    app.toggle_own(2)
    app.own[2].win.position = (2100, 90)
    app._event(pygame.event.Event(pygame.WINDOWMOVED, x=2100, y=90, window=app.own[2].win))
    assert app.keep_at
    app._keep_places()
    assert json.loads((tmp_path / "memory.json").read_text())["own"]["2"]["open"] is True
    app.toggle_own(2)
    kept = memory.get("own")["2"]
    assert kept["open"] is False and kept["at"][:2] == [2100, 90]
    app._reopen()
    assert app.own == {}
    kept["open"] = True
    app._reopen()
    assert tuple(app.own[2].win.position) == (2100, 90)
    app.toggle_own(2)
    monkeypatch.setattr(V.UW, "monitors", lambda: [[1920, 1080]])
    app.toggle_own(2)
    assert app.own[2].win.position[0] < 1920


def test_a_deck_that_starts_later_joins_its_own_window(booth, tmp_path):
    app = booth({0: "djm450", 1: "cdj2000nxs2", 2: "xdj700"}, started=False)
    app.toggle_own(1)
    (tmp_path / "unit1.json").write_text(json.dumps(["--prefix", "booth1", "--relay", "127.0.0.1:1", "--vnc-base", "7"]))
    app._follow_booth()
    assert app.own[1].deck is app.machines[1].decks[0] and app.own[1].deck.tag == "booth11"
    app.own[1].present(1.0, None)


def test_the_tour_names_a_second_monitor_only_where_there_is_one(monkeypatch):
    for sizes, steps in (([[1, 1]], 4), ([[1, 1], [2, 2]], 5)):
        monkeypatch.setattr(V.TOUR, "monitors", lambda sizes=sizes: sizes)
        assert len(V.TOUR.Tour(None).steps) == steps


def test_the_words_a_user_reads_do_not_say_unit(booth):
    app = booth({0: "djm450", 1: "cdj2000nxs2", 2: "xdj700"})
    said = [w for s in V.TOUR.STEPS + [V.TOUR.OWN_STEP] for w in s.words(app)] + list(V.TOUR.Tour.END) + list(V.BOOTH_HINT)
    said += [does for col in V.TOUR.HelpPage(app).columns for _, lines in col for _, does in lines]
    said += [app._bar_words(w) for w in (0, 1, V.StatusBar.HELP, (V.StatusBar.OWN, 1))]
    assert not [s for s in said if "unit" in s.lower()]


def test_the_drawn_platter_turns_with_the_controllers(booth):
    app = booth({0: "djm450", 1: "cdj2000nxs2", 2: "xdj700"})
    deck, relay = app.machines[1].decks[0], app.machines[1].relay
    platter, now = V.FACE.C.A.Platter(), 5.0

    def turn(ticks, now):
        platter.tick(ticks, now)
        for g in platter.datagrams(now):
            relay._feed(f"{deck.tag} sent {g}")
    turn(1, now)
    deck.tick(now)
    drawn, angle = [], deck.jog.angle
    real = deck._draw_jog
    deck._draw_jog = lambda: (drawn.append(1), real())
    for i in range(288):                                # a DJ-202's ticks for one turn
        turn(1, now + i / 160)
        if i % 32 == 31:                                # many lines, one picture
            deck.tick(now + i / 160)
    assert abs(deck.jog.angle - angle - 360) < 1 and 0 < len(drawn) <= 9
    turn(-72, now + 3)
    deck.tick(now + 3)
    assert abs(deck.jog.angle - angle - 270) < 1
    at, lines = deck.jog.angle, []
    for i in range(2):                                  # a picture between the counter's two bytes
        platter.tick(1, now + 3.5 + i / 160)
        lines += platter.datagrams(now + 3.5 + i / 160)[:2]
    for part in (lines[:1], lines[1:]):
        for g in part:
            relay._feed(f"{deck.tag} sent {g}")
        deck.tick(now + 3.6)
    assert abs(deck.jog.angle - at - 2.5) < 0.1
    drawn.clear()
    for i in range(50):                                 # standing still it draws nothing
        deck.tick(now + 4 + i / 60)
    assert drawn == []


def test_a_console_faces_platter_turns_with_the_controllers():
    from face_view import ConsoleView
    from relay_link import RelayLink
    face = V.FACE.load("xdjaz")
    pygame.display.init()
    pygame.display.set_mode((10, 10))
    link = RelayLink("127.0.0.1", 1)
    screen = type("Screen", (), {"take_frame": lambda s: None, "views": None, "connected": False,
                                 "__getattr__": lambda s, n: lambda *a, **k: None})()
    view = ConsoleView(face, 1, face.tag, link, screen, lambda *a: None)
    try:
        view.rescale(0.4, 1.0)
        jog = next(c for c in face.controls if c.shape == V.FACE.Shape.JOG and c.deck == 2)
        platter = view.player.resolve(jog.action).platter()
        before = {n: j.angle for n, j in view.jogs.items()}
        for i in range(73):
            platter.tick(1, 5 + i / 160)
            for g in platter.datagrams(5 + i / 160):
                link._feed(f"{face.tag}2 sent {g}")
            if not i:
                view.tick(5.0)
        view.tick(6.0)
        for name, j in view.jogs.items():
            assert abs(j.angle - before[name] - (90 if name == jog.name else 0)) < 1
    finally:
        view.close()
