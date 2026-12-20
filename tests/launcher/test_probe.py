# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/probe.py without firmware: the player-view test the deck capture
waits on, which players it can drive, the scorer's two row formats, and the
summary's agreement rules."""
import os

from launcher import deck, model, probe, screen
from launcher.layout import Layout

W, H = 480, 255
OVERVIEW_BLUE = (90, 123, 164)   # the CDJ-2000NXS overview waveform, from a screendump
WHITE = (255, 255, 255)


def ppm(path, paint):
    """A 480x255 binary PPM, black but for paint(x, y) -> (r, g, b) or None."""
    px = bytearray(W * H * 3)
    for y in range(H):
        for x in range(W):
            c = paint(x, y)
            if c:
                i = (y * W + x) * 3
                px[i:i + 3] = bytes(c)
    with open(path, "wb") as f:
        f.write(b"P6\n%d %d\n255\n" % (W, H) + bytes(px))
    return str(path)


def strip(x, y, marker=True, wave=True):
    x0, y0, x1, y1 = screen.load("cdj2000nxs")["wave"]
    if not (x0 <= x < x1 and y0 <= y < y1):
        return None
    if marker and x == 80:
        return WHITE
    if wave and y >= y0 + 8:
        return OVERVIEW_BLUE
    return None


def test_player_view_is_told_by_the_playhead_marker(tmp_path):
    assert probe.player_view(ppm(tmp_path / "a.ppm", strip), "cdj2000nxs")
    # a track without analysis: the marker over a strip not drawn yet
    assert probe.player_view(ppm(tmp_path / "c.ppm", lambda x, y: strip(x, y, wave=False)), "cdj2000nxs")
    # the browser's track preview: a waveform, no playhead marker
    assert not probe.player_view(ppm(tmp_path / "b.ppm", lambda x, y: strip(x, y, marker=False)), "cdj2000nxs")
    assert not probe.player_view(ppm(tmp_path / "d.ppm", lambda x, y: None), "cdj2000nxs")


def test_player_view_rejects_a_file_that_is_not_a_screendump(tmp_path):
    p = tmp_path / "x.ppm"
    p.write_bytes(b"P5\n1 1\n255\n\0")
    assert not probe.player_view(str(p), "cdj2000nxs")


def test_which_players_the_probe_drives():
    assert probe.can_probe(model.load("cdj2000nxs2")) == (True, "")
    assert probe.can_probe(model.load("cdj2000nxs")) == (True, "")
    assert probe.can_probe(model.load("cdj900")) == (True, "")      # a glass told by its dark band
    assert probe.can_probe(model.load("cdj3000x")) == (True, "")     # a Linux VM with a saved start
    ok, why = probe.can_probe(model.load("xdjrx"))         # a Linux VM with none to load a track by
    assert not ok and "saved start" in why


def test_both_scorer_row_formats():
    nxs2 = "  3    78040     668     5e7ac614  1e58f188    0"
    marker = "  2    40000     2100    120       abcdef12  f0002.ppm"
    before = "  0    40000     0       -1        abcdef12  (before the load)  f0000.ppm"
    assert probe.ROW.match(nxs2).groups() == ("3", "78040", "668", "5e7ac614", "1e58f188", "0")
    assert not probe.ROW.match(marker)
    assert probe.ROW_MARKER.match(marker).groups() == ("2", "40000", "2100", "120", "abcdef12")
    assert probe.ROW_MARKER.match(before).groups()[3] == "-1"


def run(**kw):
    base = {"loaded": True, "played": True, "wave_present": True, "time_counted_down": True,
            "fields": {"regions": "cdj2000nxs", "wave_detail": "blue", "wave_overview": "blue",
                       "bpm": {"shown": True, "lit": 300, "sig": "s1", "right_x": 470, "first_frame": 0}}}
    base.update(kw)
    return base


def test_summary_agrees_or_says_disagree():
    s = probe.summarise([run(), run()])
    assert s["agree"] and s["played"] is True and s["wave_overview"] == "blue"
    assert s["bpm"]["shown"] is True and s["bpm"]["first_frame"] == [0, 0]
    s = probe.summarise([run(), run(played=False)])
    assert not s["agree"] and s["played"] == "disagree"


def test_deck_boots_the_stick_it_is_given(tmp_path):
    lay = Layout()
    assert deck.stick_image(lay, {}) == lay.usb_image
    assert deck.stick_image(lay, {"MEDIA_IMG_SRC": ""}) == lay.usb_image
    other = os.path.join(str(tmp_path), "other.img")
    assert deck.stick_image(lay, {"MEDIA_IMG_SRC": other}) == other


def test_walks_load_the_row_asked_for():
    assert probe.rig_walk(1) == "rot+1,rot+1,push,push"
    assert probe.rig_walk(3) == "rot+1,rot+1,push,rot+1,rot+1,push"
    steps = "sendkey u 400; wait 12; sendkey ret 400; wait 12; sendkey ret 400; wait 45"
    assert probe.deck_steps(1, steps) == "sendkey u 400; wait 12; sendkey ret 400; wait 12; sendkey ret 400"
    assert probe.deck_steps(2, steps) == ("sendkey u 400; wait 12; sendkey ret 400; wait 12; "
                                          "sendkey down 400; wait 2; sendkey ret 400")


def test_track_lists():
    assert probe.parse_tracks("1") == [1]
    assert probe.parse_tracks("1-3,5,2") == [1, 2, 3, 5]
    for bad in ("0", "x", "2-a", ""):
        try:
            probe.parse_tracks(bad)
        except Exception as e:
            assert "track" in str(e)
        else:
            raise AssertionError(bad)


def test_run_stems_differ_between_processes_and_between_calls():
    import random
    a = probe.run_stem("rc", pid=4242, rng=random.Random(1))
    b = probe.run_stem("rc", pid=4243, rng=random.Random(1))
    c = probe.run_stem("rc", pid=4242, rng=random.Random(2))
    assert a.startswith("rc39u") and a != b and a != c
    assert a.isalnum() and a == a.lower()
    assert probe.run_stem("pb", pid=0, rng=random.Random(1)).startswith("pb0")


def test_a_deck_key_port_held_by_another_run_is_passed_over():
    held = {40124, 40123}
    assert deck.free_udp_block(40124, free=lambda p: p not in held, reserved=[]) == 40122
    assert deck.free_udp_block(40124, 2, free=lambda p: p not in held, reserved=[(40121, 40121)]) == 40119
    assert deck.free_udp_block(40124, free=lambda p: True, reserved=[]) == 40124


def test_the_big_endian_main_is_looked_for_where_the_windows_build_puts_it(monkeypatch):
    class Lay:
        packaged = False
    m = model.load("cdj2000")
    monkeypatch.setattr(deck.host, "is_windows", lambda: True)
    monkeypatch.setattr(deck.host, "native", lambda p: p)
    want = "qemu-build-mingw-eb" if m.main_is_eb else "qemu-build-mingw"
    assert os.path.basename(os.path.dirname(deck.main_qemu(Lay(), {}, m))) == want
    eb = type("M", (), {"main_is_eb": True, "main_is_m68k": False, "main_arch": "sh4eb"})()
    assert deck.main_qemu(Lay(), {}, eb).replace("\\", "/").startswith("/c/qemu-build-mingw-eb/")
    le = type("M", (), {"main_is_eb": False, "main_is_m68k": False, "main_arch": "sh4"})()
    assert deck.main_qemu(Lay(), {}, le).replace("\\", "/").startswith("/c/qemu-build-mingw/")


def glass(path, w, h, paint):
    px = bytearray(w * h * 3)
    for (x, y), rgb in paint.items():
        px[(y * w + x) * 3:(y * w + x) * 3 + 3] = bytes(rgb)
    with open(path, "wb") as f:
        f.write(b"P6\n%d %d\n255\n" % (w, h) + bytes(px))
    return str(path)


def test_a_lit_glass_is_told_by_its_playhead_row():
    """The CDJ-850: a green playing-address bar under the overview, judged
    on the blue channel in the screen map's head box."""
    view = screen.load("cdj850")
    w, h = view["size"]
    x0, y0, x1, y1 = view["head"]
    green = (60, 255, 180)
    bar = {(x, y): green for x in range(x0 + 100, x0 + 101) for y in range(y0, y1)}
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        assert probe.player_view(glass(os.path.join(d, "a.ppm"), w, h, bar), "cdj850")
        dim = {k: (60, 255, 40) for k in bar}      # green with no blue: not lit
        assert not probe.player_view(glass(os.path.join(d, "b.ppm"), w, h, dim), "cdj850")
        assert not probe.player_view(glass(os.path.join(d, "c.ppm"), w, h, {}), "cdj850")


def test_a_deck_is_ready_when_its_idle_screen_is_drawn(tmp_path):
    """The CDJ-900: the glass shows the status bar a few seconds before the
    "NO DISC" text, and a key pressed in between is lost."""
    view = screen.load("cdj900")
    w, h = view["size"]
    blue = (150, 230, 255)
    bx0, by0, bx1, by1 = view["ready"]["box"]
    text = {(x, y): blue for x in range(bx0 + 10, bx0 + 160) for y in range(by0 + 5, by0 + 35)}
    bar = {(x, y): blue for x in range(0, 30) for y in range(45, 225)}
    assert probe.deck_ready(glass(tmp_path / "a.ppm", w, h, {**bar, **text}), "cdj900")
    assert not probe.deck_ready(glass(tmp_path / "b.ppm", w, h, bar), "cdj900")
    assert not probe.deck_ready(glass(tmp_path / "c.ppm", w + 1, h, text), "cdj900")
    # no "ready" in the screen map: never judged ready, the caller sleeps instead
    assert not probe.deck_ready(glass(tmp_path / "d.ppm", W, H, {(5, 5): WHITE}), "cdj2000")


def test_the_decks_waited_for_by_their_screen_have_a_ready_box_inside_the_frame():
    ready = [p for p in screen.players("ready")]
    assert "cdj900" in ready
    for p in ready:
        view = screen.load(p)
        x0, y0, x1, y1 = view["ready"]["box"]
        w, h = view["size"]
        assert 0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h and view["ready"]["min"] > 0


def test_a_frame_of_another_size_is_not_the_players_screen(tmp_path):
    # the CDJ-2000NXS's marker, in a frame one pixel wider than its screen
    x0, y0, x1, y1 = screen.load("cdj2000nxs")["wave"]
    paint = {(80, y): WHITE for y in range(y0, y1)}
    assert probe.player_view(glass(tmp_path / "a.ppm", W, H, paint), "cdj2000nxs")
    assert not probe.player_view(glass(tmp_path / "b.ppm", W + 1, H, paint), "cdj2000nxs")
    assert probe.ppm_size(glass(tmp_path / "c.ppm", W + 1, H, {})) == (W + 1, H)
    assert probe.ppm_size(str(tmp_path / "none.ppm")) is None


def test_a_rig_with_a_tablet_peer_runs_with_dj_link():
    m = model.load("cdj2000nxs2")
    assert probe.rig_djlink(m) == "0"
    m.tablet_peer = "1"
    assert probe.rig_djlink(m) == "1"


def test_a_players_own_key_bit_replaces_the_nxs2_action():
    assert probe.press_name("track_fwd", {"track_fwd": "0x12:0x04"}) == "key_0x12_0x04"
    assert probe.press_name("track_rev", {"track_fwd": "0x12:0x04"}) == "track_rev"
    try:
        probe.press_name("track_fwd", {"track_fwd": "18:4"})
    except ValueError:
        pass
    else:
        raise AssertionError("a bit not written 0xOFF:0xMASK was taken")


def test_a_deck_that_never_showed_a_screen_says_what_became_of_its_qemu(tmp_path):
    log = tmp_path / "qemu.log"
    log.write_text("info: started\nqemu-system-sh4: fatal: out of memory\n")

    class Gone:
        def poll(self):
            return -11

    class Running:
        def poll(self):
            return None

    assert probe.qemu_fate(Gone(), str(log)) == "the QEMU exited with code -11: qemu-system-sh4: fatal: out of memory"
    assert probe.qemu_fate(Running(), str(log)).startswith("the QEMU still runs but gave no screendump")
    assert probe.qemu_fate(Gone(), str(tmp_path / "none.log")).endswith("(its log is empty)")


def test_faster_and_slower_compare_the_rate_with_the_one_before_the_steps():
    q = dict(probe.STEP_DEFAULTS, window_s=2.0, rate=3.0)
    look = lambda t, x: {"t": t, "x": x, "sigs": {}}
    fast = [look(1, 100), look(2, 105), look(3, 110)]           # 5 px/s against 3
    slow = [look(1, 100), look(2, 101), look(3, 102)]           # 1 px/s
    assert probe.condition("faster", look(0, 97), fast, {}, q)
    assert not probe.condition("faster", look(0, 97), slow, {}, q)
    assert probe.condition("slower", look(0, 97), slow, {}, q)
    assert not probe.condition("slower", look(0, 97), fast, {}, q)
    # two looks are not a rate
    assert not probe.condition("faster", look(0, 97), fast[:2], {}, q)


class FakePlatter:
    """The platter's interface: ticks in, datagrams out until it reads stopped."""
    nominal_tps = 100.0
    STOP_S = 0.1

    def __init__(self):
        self.ticked, self.moving, self.last = 0, False, None

    def tick(self, delta, now):
        self.ticked += delta
        self.last = now

    def datagrams(self, now):
        if self.last is not None and now - self.last <= self.STOP_S:
            self.moving = True
            return ["moving"]
        if self.moving:
            self.moving = False
            return ["stopped"]
        return []


def test_a_jog_turn_ticks_at_the_speed_asked_for_then_stops_the_platter():
    clock = [0.0]

    def nap(s):
        clock[0] += s
    for speed in (2.0, -1.0):
        platter, sent = FakePlatter(), []
        probe.turn_jog(platter, sent.append, speed, 2.0, now=lambda: clock[0], nap=nap)
        assert abs(platter.ticked - speed * 100.0 * 2.0) <= 3 * abs(speed)
        assert sent[0] == "moving" and sent[-1] == "stopped" and not platter.moving


def test_a_jog_step_turns_the_platter_from_a_thread_of_its_own():
    sent = []
    act = probe.actor(model.load("cdj2000nxs2"), sent.append, {"key_bits": {}, "jog_s": 0.2})
    act({"name": "jog", "jog": 1})
    for _ in range(200):
        if sent and sent[-1] == "0x0b:0:0:lvl":       # the period back to 0: stopped
            break
        probe.time.sleep(0.02)
    assert sent and any(d.startswith("0x0f:") for d in sent)


def test_the_next_step_ends_a_turn_still_running_and_the_platter_goes_on_from_its_count():
    sent = []
    act = probe.actor(model.load("cdj2000nxs2"), sent.append, {"key_bits": {}, "jog_s": 30})
    t0 = probe.time.time()
    act({"name": "forward", "jog": 1})
    probe.time.sleep(0.3)
    act({"name": "back", "jog": -1})        # joins the forward turn first
    probe.time.sleep(0.3)
    act({"name": "pause", "press": "play_pause"})
    assert probe.time.time() - t0 < 10
    forward = [d for d in sent if d.startswith("0x0f:") and d.split(":")[1] == str(0x80 | 0x40)]
    back = [d for d in sent if d.startswith("0x0f:") and d.split(":")[1] == str(0x80)]
    assert forward and back
    # the back turn never overlaps the forward one: no forward datagram after the first back one
    assert sent.index(back[0]) > max(i for i, d in enumerate(sent) if d in forward)


def test_the_step_after_a_jog_turn_measures_from_where_the_turn_left_the_playhead():
    # The jog back step passes as soon as the playhead is 3 px back, but the turn runs on:
    # play must be judged against the playhead once the platter has stopped, or a deck that
    # plays at 2 px a second needs 20 s to climb past the look that met the back step.
    clock = [0.0]
    head = [100]
    log = []

    def look():
        return {"x": head[0], "t": clock[0], "sigs": {}}

    def act(step):
        log.append(step["name"])
        if step["name"] == "back":
            head[0] = 60                    # the platter finished its turn, far behind

    def settle():
        head[0] = 60

    act.settle = settle

    def nap(s):
        clock[0] += s
        if log and log[-1] == "play":
            head[0] += 3                    # playing: 10 px a second
        elif not log:
            head[0] += 1

    steps = [{"name": "back", "jog": -1, "expect": ["back"], "back_px": 3},
             {"name": "play", "press": "play_pause", "expect": ["moves"], "move_px": 8}]
    done = probe.run_functions(steps, look, act, {"within_s": 30}, now=lambda: clock[0], nap=nap)
    assert [d["result"] for d in done] == ["pass", "pass"], done


def test_a_deck_without_its_module_gets_a_longer_bound_for_a_step():
    # The playhead starts after 40 s: a step bound of 30 s fails it, the same bound
    # scaled by the "slow" knob of a deck far below real time passes it.
    def run(knobs):
        clock = [0.0]
        head = [100]

        def look():
            return {"x": head[0], "t": clock[0], "sigs": {}}

        def nap(s):
            clock[0] += s
            if not run.acted:
                head[0] += 1
            elif clock[0] - run.t0 > 40:
                head[0] += 1

        def act(step):
            run.acted = True
            run.t0 = clock[0]
        run.acted = False
        steps = [{"name": "plays on", "press": "play_pause", "expect": ["moves"], "move_px": 6}]
        return probe.run_functions(steps, look, act, knobs, now=lambda: clock[0], nap=nap)[0]["result"]
    assert run({"within_s": 30}) == "FAIL"
    assert run({"within_s": 30, "slow": probe.SLOW_NO_MODULE}) == "pass"
