# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/probe.py without firmware: the player-view test the deck capture
waits on, which players it can drive, the scorer's two row formats, and the
summary's agreement rules."""
import os
import sys
import types
import wave
from array import array

import pytest

from launcher import deck, model, probe, release_check, screen, vm_snapshot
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
    ok, why = probe.can_probe(model.load("djs1000"))       # a sampler
    assert not ok and "plays samples" in why
    assert probe.can_probe(model.load("djs1000"), samples=True) == (True, "")


def test_a_rig_player_with_no_map_of_its_screen_is_refused(monkeypatch):
    monkeypatch.setattr(probe.screen, "load", lambda model_id: None)
    ok, why = probe.can_probe(model.load("cdj2000nxs2"))
    assert not ok and "read the screen" in why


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


def test_a_step_works_a_list_of_keys_or_taps_in_turn(monkeypatch):
    monkeypatch.setattr(probe, "KEY_GAP_S", 0)
    sent, taps = [], []
    act = probe.actor(model.load("omnisduo"), lambda d, deck=1: sent.append(d), {"hold_s": 0},
                      lambda x, y, s: taps.append((x, y)))
    act({"name": "cue then play", "press": ["cue", "play_pause"]})
    act({"name": "two taps", "tap": [[10, 20], [30, 40]]})
    assert sent == ["e0x10:0x80:hold", "e0x10:0x80:rel", "e0x10:0x40:hold", "e0x10:0x40:rel"]
    assert taps == [(10, 20), (30, 40)]


def test_a_linux_players_steps_use_its_own_actions_deck_and_touch_screen():
    sent, taps = [], []
    act = probe.actor(model.load("omnisduo"), lambda d, deck=1: sent.append((deck, d)), {"hold_s": 0},
                      lambda x, y, s: taps.append((x, y, s)))
    act({"name": "play", "press": "play_pause"})
    act({"name": "deck 2 cue", "press": "cue", "deck": 2})
    act({"name": "tempo", "slide": 1})
    act({"name": "tap", "tap": [10, 20]})
    assert sent == [(1, "e0x10:0x40:hold"), (1, "e0x10:0x40:rel"), (2, "e0x10:0x80:hold"), (2, "e0x10:0x80:rel"),
                    (1, "e0x04:0:w16be")]
    assert taps == [(10, 20, 0)]


@pytest.mark.parametrize("player", [p for p in model.list_models() if model.load(p).launch == "vm"])
def test_every_linux_players_steps_and_load_steps_name_controls_it_has(player):
    m = model.load(player)
    vm_snapshot.parse_steps(m.load_steps)
    act = probe.actor(m, lambda d, deck=1: None, {"hold_s": 0}, lambda x, y, s: None)
    for step in release_check.check_spec(player)["steps"]:
        act(step)


def test_a_vm_panel_writes_each_datagram_as_a_line_of_the_decks_tag():
    import socket
    server = socket.create_server(("127.0.0.1", 0))
    panel = probe.VmPanel(model.load("omnisduo"),
                          {"CDJ_VM_PANEL_PORT": str(server.getsockname()[1]), "CDJ_VM_QMP_PORT": "1"})
    peer = server.accept()[0]
    panel.send("e0x10:0x40:hold", 2)
    panel.send("a:1:w8\nb:2:w8")
    panel.close()
    assert peer.makefile().read() == "check2 e0x10:0x40:hold\ncheck1 a:1:w8\ncheck1 b:2:w8\n"
    peer.close()
    server.close()


def test_a_linux_players_wav_can_be_read_after_the_run(tmp_path, monkeypatch):
    """QEMU leaves the sizes out of the header when a player is stopped with its sound card open."""
    from types import SimpleNamespace

    from launcher import mods, vm
    m = model.load("omnisduo")
    child = ("import struct, sys; open(sys.argv[1], 'wb').write(struct.pack('<4sI8sIHHIIHH4sI', b'RIFF', 0, b'WAVEfmt ',"
             " 16, 1, 2, 44100, 176400, 4, 16, b'data', 0) + bytes((16, 39)) * 88200)")
    monkeypatch.setattr(mods, "load", lambda lay, model_id: [])
    monkeypatch.setattr(mods, "apply", lambda *a: None)
    monkeypatch.setattr(vm, "command", lambda lay, m, env: (
        [sys.executable, "-c", child, env["AUDIODEV"].split("path=")[1]], dict(env, CDJ_VM_QMP_PORT="1")))
    monkeypatch.setattr(vm, "mcu_links", lambda *a: ([], []))
    monkeypatch.setattr(vm, "deck_mcus", lambda *a: {})
    monkeypatch.setattr(vm, "deck_controls", lambda *a: ([], []))
    monkeypatch.setattr(vm, "prepare", lambda *a: None)
    monkeypatch.setattr(vm, "plan_snapshot", lambda *a: None)
    monkeypatch.setattr(vm, "_start_mcus", lambda *a: [])
    monkeypatch.setattr(probe, "qmp_quit", lambda port: None)
    monkeypatch.setattr(probe, "qmp_screendump", lambda port, path: None)
    lay = SimpleNamespace(conf=str(tmp_path / "none.conf"), logs=str(tmp_path))
    probe.vm_capture(lay, m, str(tmp_path / "stick.img"), 1, 1, str(tmp_path), sound=True)
    heard = probe.wavcheck.judge(str(tmp_path / "audio.wav"))
    assert heard["seconds"] == 1.0 and heard["rms"] == 10000.0


def test_an_mcu_that_stopped_is_named_in_the_run(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from launcher import mods, vm
    m = model.load("xdjaz")
    start, stays = vm._start_mcus, "import time; time.sleep(%d)"
    mcus = [("cdj.deck1", [sys.executable, "-c", "raise SystemExit('no such property')"]),
            ("cdj.deck2", [sys.executable, "-c", stays % 60])]

    def started(*a):
        running = start(*a)
        running[0][1].wait()
        return running
    monkeypatch.setattr(mods, "load", lambda lay, model_id: [])
    monkeypatch.setattr(mods, "apply", lambda *a: None)
    monkeypatch.setattr(vm, "command", lambda lay, m, env: ([sys.executable, "-c", stays % 3],
                                                            dict(env, CDJ_VM_QMP_PORT="1")))
    monkeypatch.setattr(vm, "mcu_links", lambda *a: ([], list(mcus)))
    monkeypatch.setattr(vm, "deck_mcus", lambda *a: {})
    monkeypatch.setattr(vm, "deck_controls", lambda *a: ([], []))
    monkeypatch.setattr(vm, "prepare", lambda *a: None)
    monkeypatch.setattr(vm, "plan_snapshot", lambda *a: None)
    monkeypatch.setattr(vm, "_start_mcus", started)
    monkeypatch.setattr(probe, "VM_RESTORE_S", 0)
    monkeypatch.setattr(probe, "qmp_quit", lambda port: None)
    lay = SimpleNamespace(conf=str(tmp_path / "none.conf"), logs=str(tmp_path))
    _frames, facts, _errors, _cleanup = probe.vm_capture(lay, m, str(tmp_path / "stick.img"), 1, 1, str(tmp_path))
    assert facts["mcu_stopped"] == "cdj.deck1 stopped with exit code 1: no such property"


def test_a_player_whose_qmp_port_is_taken_says_so(tmp_path, monkeypatch):
    """QEMU serves one QMP client: another program on the port looks like a player without a screen."""
    from types import SimpleNamespace

    from launcher import mods, vm

    def taken(port, path):
        raise TimeoutError("timed out")
    monkeypatch.setattr(mods, "load", lambda lay, model_id: [])
    monkeypatch.setattr(mods, "apply", lambda *a: None)
    monkeypatch.setattr(vm, "command", lambda lay, m, env: ([sys.executable, "-c", "import time; time.sleep(4)"],
                                                            dict(env, CDJ_VM_QMP_PORT="1")))
    monkeypatch.setattr(vm, "mcu_links", lambda *a: ([], []))
    monkeypatch.setattr(vm, "deck_mcus", lambda *a: {})
    monkeypatch.setattr(vm, "deck_controls", lambda *a: ([], []))
    monkeypatch.setattr(vm, "prepare", lambda *a: None)
    monkeypatch.setattr(vm, "plan_snapshot", lambda *a: None)
    monkeypatch.setattr(vm, "_start_mcus", lambda *a: [])
    monkeypatch.setattr(probe, "qmp_quit", lambda port: None)
    monkeypatch.setattr(probe, "qmp_screendump", taken)
    lay = SimpleNamespace(conf=str(tmp_path / "none.conf"), logs=str(tmp_path))
    _frames, facts, _errors, _cleanup = probe.vm_capture(lay, model.load("xdjrx3"), str(tmp_path / "stick.img"), 1, 1,
                                                         str(tmp_path))
    assert not facts["screen_up"] and facts["no_screen"] == "no screenshot through QMP port 1: timed out"


def test_load_steps_that_miss_film_nothing(tmp_path, monkeypatch):
    """What is on the screen after a step that never matched says nothing about the stick."""
    from types import SimpleNamespace

    from launcher import mods, vm
    m = model.load("cdj3000")

    class Missed:
        failed = "pixel 1,1 still not ffffff after 60 s of the load steps"
        start = clean = lambda self: None
        done = lambda self: True
    monkeypatch.setattr(mods, "load", lambda lay, model_id: [])
    monkeypatch.setattr(mods, "apply", lambda *a: None)
    monkeypatch.setattr(vm, "command", lambda lay, m, env: ([sys.executable, "-c", "import time; time.sleep(5)"],
                                                            dict(env, CDJ_VM_QMP_PORT="1")))
    monkeypatch.setattr(vm, "mcu_links", lambda *a: ([], []))
    monkeypatch.setattr(vm, "deck_mcus", lambda *a: {})
    monkeypatch.setattr(vm, "deck_controls", lambda *a: ([], []))
    monkeypatch.setattr(vm, "prepare", lambda *a: None)
    monkeypatch.setattr(vm, "plan_snapshot", lambda *a: Missed())
    monkeypatch.setattr(vm, "_start_mcus", lambda *a: [])
    monkeypatch.setattr(probe.time, "sleep", lambda s: None)
    monkeypatch.setattr(probe, "qmp_quit", lambda port: None)
    monkeypatch.setattr(probe, "qmp_screendump", lambda port, path: open(path, "wb").write(b"P6 " * 500))
    monkeypatch.setattr(probe, "player_view", lambda path, model_id: True)
    lay = SimpleNamespace(conf=str(tmp_path / "none.conf"), logs=str(tmp_path))
    frames, facts, _errors, _cleanup = probe.vm_capture(lay, m, str(tmp_path / "stick.img"), 1, 1, str(tmp_path))
    assert frames == [] and facts["load_error"] == Missed.failed and facts["screen_up"]


def test_a_linux_player_is_probed_on_its_first_track_only(tmp_path):
    with pytest.raises(SystemExit, match="first track"):
        probe.main(["cdj3000", str(tmp_path), "--tracks", "1-4", "--out", str(tmp_path / "out")])


def test_a_folder_too_large_to_copy_whole_is_imaged_in_part(tmp_path, monkeypatch):
    pytest.importorskip("pyfatfs")
    from launcher import partial_stick
    from test_partial_stick import make_stick
    stick, out = make_stick(tmp_path / "stick", ["t%02d" % i for i in range(30)]), tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(partial_stick, "larger_than", lambda folder: True)
    img = probe.stick_image(str(stick), str(out), rows=2)
    got = probe.partial_of(img)
    assert got["tracks"] == 30 and 0 < got["copied"] < 30
    assert os.path.isfile(img) and not (out / "stick-copy").exists()


def test_a_growing_wav_gives_the_loudest_sample_since_the_last_look(tmp_path):
    path = tmp_path / "audio.wav"
    tail = probe.wavcheck.Tail(str(path))
    assert tail.peak() == 0                                     # no file yet
    path.write_bytes(b"\0" * 44 + array("h", [500, -900]).tobytes())
    assert tail.peak() == 0                                     # what was there before the first look
    with open(path, "ab") as f:
        f.write(array("h", [3, -700, 20]).tobytes() + b"\x01")  # half a sample is left for the next look
    assert tail.peak() == 700
    assert tail.peak() == 0


def test_a_player_without_a_strip_is_told_by_its_loaded_box(tmp_path):
    view = screen.load("tsp16")
    x0, y0, _x1, _y1 = view["loaded"]["box"]
    w, h = view["size"]
    name = {(x, y): WHITE for x in range(x0, x0 + 5) for y in range(y0, y0 + 10)}
    assert probe.player_view(glass(tmp_path / "a.ppm", w, h, name), "tsp16")
    assert not probe.player_view(glass(tmp_path / "b.ppm", w, h, {}), "tsp16")


def test_sound_before_the_loaded_view_is_left_out(tmp_path):
    """A sampler's browser plays a sample seconds before the pattern: that gap is not the player's."""
    path = tmp_path / "audio.wav"
    assert probe.wavcheck.written_s(str(path)) is None
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(1000)
        w.writeframes(array("h", [900] * 1000 + [0] * 4000 + [500] * 5000).tobytes())
    assert probe.wavcheck.written_s(str(path)) == 10.0
    assert probe.wavcheck.judge(str(path))["speed"] == 0.6
    heard = probe.wavcheck.judge(str(path), 10.0, 5.0)
    assert heard["speed"] == 1.0 and heard["rms"] == 500.0 and heard["seconds"] == 5.0


def test_the_jog_turns_the_platter_the_players_face_describes():
    A = probe._actions()
    own = probe.deck_platter(model.load("cdj400"), A)
    assert (own.bits_off, own.mov_mask, own.fwd_mask) == (0x0C, 0x80, 0)
    assert probe.deck_platter(model.load("cdj850"), A).mov_mask == A.JogAction.MOV


def test_a_red_overview_under_a_running_clock_is_no_error_banner():
    def rows(clocks, red):
        return [(str(i), "50000", "0", "aa", c, str(red)) for i, c in enumerate(clocks)]
    assert probe.banner_frames(rows(["a1", "a2", "a3"], 9000)) == 0
    assert probe.banner_frames(rows(["a1", "a1", "a1"], 9000)) == 2
    assert probe.banner_frames(rows(["a1", "a1"], 0)) == 0


@pytest.mark.parametrize("rgb, at", [((255, 255, 255), 5), ((255, 0, 0), 5), ((255, 255, 0), 5), ((32, 60, 139), -1)])
def test_the_playhead_is_white_red_while_paused_and_yellow_while_slip_is_on(rgb, at):
    row = b"".join(bytes(rgb if x == 5 else (0, 0, 0)) for x in range(10))
    assert probe.playhead((10, 8, row * 8), (0, 0, 10, 8), 8) == at


def test_the_playhead_is_told_without_a_waveform():
    def rows(*columns):
        return [(str(i), "13000", "0", str(x), "0a1b2c3d") for i, x in enumerate(columns)]
    assert probe.playhead_moves(rows(130, -1, 131))
    assert not probe.playhead_moves(rows(130, -1, 130))
    # the CDJ-2000NXS2's rows have no marker column
    assert not probe.playhead_moves([("0", "1", "0", "aa", "bb", "0"), ("1", "1", "0", "cc", "dd", "0")])


def test_a_step_measures_from_where_a_blinking_playhead_was_last_drawn():
    """The look that met the step before may be one the playhead is blinked out of."""
    xs = [10, 20, 30, 40, -1, -1, 41, 50]
    clock = [0.0]

    def look():
        clock[0] += 1.0
        return {"t": clock[0], "x": xs.pop(0) if len(xs) > 1 else xs[0], "sigs": {}}

    steps = [{"name": "ends blinked out", "expect": ["holds:time"], "blink": True},
             {"name": "moves on", "expect": ["moves"], "blink": True}]
    out = probe.run_functions(steps, look, lambda step: None, {"blink": True}, now=lambda: clock[0],
                              nap=lambda s: None)
    assert [s["result"] for s in out] == ["pass", "pass"]
    assert not out[-1]["detail"].startswith("x -1")


def test_a_jump_is_a_move_between_two_looks_and_a_rate_needs_a_span():
    q = dict(probe.STEP_DEFAULTS, window_s=2.0, rate=1.0, move_px=30, still_s=10)
    look = lambda t, x: {"t": t, "x": x, "sigs": {}}
    jumped = [look(1, 105), look(2, -1), look(3, 140)]
    played = [look(1, 110), look(2, 120), look(3, 135)]
    assert probe.condition("jumps", look(0, 100), jumped, {}, q)
    assert not probe.condition("jumps", look(0, 100), played, {}, q)
    # 17 px a second, but over two seconds of looks: a coarse playhead has no rate yet
    assert not probe.condition("faster", look(0, 100), played, {}, q)


def test_a_held_key_stays_down_until_the_step_that_releases_it():
    sent = []
    act = probe.actor(model.load("cdj900nxs"), sent.append, {})
    act({"hold": "beat_divide_1_2"})
    assert sent == ["0x11:32:0:hold"]
    act({"release": "beat_divide_1_2"})
    assert sent[1:] == ["0x11:32:0:rel"]


def test_a_needle_step_touches_the_strip_and_lets_go():
    sent = []
    m = types.SimpleNamespace(id="cdj2000")
    probe.actor(m, sent.append, {"hold_s": 0})({"needle": 0.75})
    assert sent == ["0x0d:127:0:lvl", "0x0c:129:0:lvl", "0x0c:0:0:lvl", "0x0d:0:0:lvl"]


def test_a_needle_step_ends_where_the_players_own_strip_does():
    sent = []
    probe.actor(types.SimpleNamespace(id="cdj2000nxs"), sent.append, {"hold_s": 0})({"needle": 1})
    assert sent[:2] == ["0x0d:141:0:lvl", "0x0c:129:0:lvl"]      # 397, and the touch bit


def test_a_level_step_turns_a_knob_and_leaves_it():
    sent = []
    probe.actor(types.SimpleNamespace(id="cdj2000nxs"), sent.append, {"hold_s": 0})({"level": ["0x02", 255]})
    assert sent == ["0x02:255:0:lvl"]


def test_a_stick_is_pulled_put_back_and_loaded_from_again():
    said, keys = [], []
    m = types.SimpleNamespace(id="cdj2000nxs", load_steps="sendkey ret 400; wait 45")

    def do(command):
        said.append(command.split(",file")[0])
        return b"OK" if command.startswith("drive_add") else b""
    act = probe.actor(m, None, {}, stick=probe.Stick(m, "stick.img", do, keys.append))
    assert [act(s) for s in ({"stick": "out"}, {"stick": "in"}, {"load": 1})] == [None] * 3
    assert said == ["device_del stick", "drive_add 0 if=none,id=stick1", "device_add usb-storage,id=stick,drive=stick1,port=1"]
    assert keys == ["sendkey ret 400"]
    bad = probe.actor(m, None, {}, stick=probe.Stick(m, "x", lambda c: b"Error: Device 'stick' not found", keys.append))
    assert "not found" in bad({"stick": "out"})
    assert "cannot be pulled" in probe.actor(m, None, {})({"stick": "out"})


def test_a_slow_stop_shows_more_of_the_counter_than_a_quick_one():
    q = dict(probe.STEP_DEFAULTS, looks=6)
    look = lambda t, digest: {"t": t, "x": 100, "sigs": {"remain": digest}}
    quick = [look(t, min(t, 2)) for t in range(12)]
    slow = [look(t, min(t, 8)) for t in range(12)]
    assert not probe.condition("runs:remain", look(0, 0), quick, {}, q)
    assert probe.condition("runs:remain", look(0, 0), slow, {}, q)


def test_a_touched_jog_turn_holds_the_platter_top_for_the_turn():
    sent = []
    platter = probe._actions().Platter()
    clock = [0.0]

    def nap(s):
        clock[0] += s
    probe.turn_jog(platter, sent.append, -2, 0.5, touch=True, now=lambda: clock[0], nap=nap)
    assert sent[0] == platter.touch_key.hold_datagram()
    assert sent[-1] == platter.touch_key.release_datagram()
