# SPDX-License-Identifier: GPL-2.0-or-later
"""SNAPSHOT for the Linux players (launcher/vm.py, launcher/vm_snapshot.py):
which saved point a start uses, when one is stale, the command lines of the
run that restores and of the run that saves, and the order of the save."""
import json
import os
import re
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import host, model, vm, vm_snapshot  # noqa: E402

STEPS = "click 360 115; wait 0; ctl 3 33 3 1; key ret; ctl zr1 m0x5f:0x20:hold; lit 35 80 120"


def _player(**kw):
    fields = {"screen": "1280x800", "guest_arch": "arm64", "guest_smp": "8", "guest_mem": "2G",
              "title": "XDJ-AZ", "id": "xdjaz", "idle_s": "70", "load_steps": STEPS, "idle_lit": ""}
    fields.update(kw)
    return type("M", (), fields)()


@pytest.fixture
def setup(monkeypatch, tmp_path):
    """A player's files (QEMU, kernel, initrd, stick, eMMC) and its command."""
    folder = tmp_path / "extract"
    folder.mkdir()
    monkeypatch.setattr(model, "extract_dir", lambda lay, m: str(folder))
    monkeypatch.setattr(vm, "kernel", lambda lay, arch: str(tmp_path / "Image"))
    for name, data in (("qemu", b"q"), ("Image", b"k"), ("usb.img", b"s")):
        (tmp_path / name).write_bytes(data)
    (folder / "guest-initrd.cpio").write_bytes(b"i")
    (folder / "emmc.img").write_bytes(b"e")
    lay = type("L", (), {"packaged": False, "extract": str(tmp_path), "usb_image": str(tmp_path / "usb.img"),
                         "logs": str(tmp_path), "emu": EMU, "tmp": str(tmp_path / "tmp"),
                         "run": os.path.join(EMU, "scripts", "run")})()
    env = {"VM_QEMU": str(tmp_path / "qemu"), "AUDIODEV": "wav,path=a.wav", "GUI_DISPLAY": "none"}
    return lay, env, folder


def _command(lay, env, m=None):
    return vm.command(lay, m or _player(), env)


def _drives(argv):
    return [argv[i + 1] for i, a in enumerate(argv) if a == "-drive"]


def test_host_side_options_do_not_move_the_point(setup):
    lay, env, folder = setup
    argv, _ = _command(lay, env)
    where = vm_snapshot.point_dir(lay.tmp, argv, str(folder / "emmc.img"), lay.usb_image, "idle")
    other, _ = _command(lay, dict(env, AUDIODEV="wav,path=b.wav", CDJ_VM_PANEL_PORT="40470",
                                  CDJ_VM_QMP_PORT="40471", GUI_DISPLAY="vnc=:3"))
    assert vm_snapshot.point_dir(lay.tmp, other, str(folder / "emmc.img"), lay.usb_image, "idle") == where
    assert os.path.basename(where) == "idle"


def test_the_machine_the_guest_and_the_stick_move_the_point(setup, tmp_path):
    lay, env, folder = setup
    emmc = str(folder / "emmc.img")
    argv, _ = _command(lay, env)
    where = vm_snapshot.point_dir(lay.tmp, argv, emmc, lay.usb_image, "idle")
    bigger, _ = _command(lay, env, _player(guest_mem="4G"))
    assert vm_snapshot.point_dir(lay.tmp, bigger, emmc, lay.usb_image, "idle") != where
    knob, _ = _command(lay, env, _player())
    knob[knob.index("-append") + 1] += " CDJ_GUI_FRAME_MS=6"
    assert vm_snapshot.point_dir(lay.tmp, knob, emmc, lay.usb_image, "idle") != where
    (folder / "guest-initrd.cpio").write_bytes(b"another overlay")
    assert vm_snapshot.point_dir(lay.tmp, argv, emmc, lay.usb_image, "idle") != where
    (tmp_path / "usb.img").write_bytes(b"another stick")
    assert vm_snapshot.point_dir(lay.tmp, argv, emmc, lay.usb_image, "idle") != where


def _save_point(where, emmc):
    os.makedirs(where)
    for name in vm_snapshot.FILES:
        with open(os.path.join(where, name), "w") as f:
            f.write(vm_snapshot.stamp(emmc) if name == "emmc.stamp" else "x")


def test_a_point_is_stale_once_the_emmc_image_was_written(setup, tmp_path):
    _lay, _env, folder = setup
    emmc = str(folder / "emmc.img")
    where = str(tmp_path / "point")
    _save_point(where, emmc)
    assert vm_snapshot.saved(where, emmc)
    st = os.stat(emmc)
    os.utime(emmc, ns=(st.st_atime_ns, st.st_mtime_ns + 1000))
    assert not vm_snapshot.saved(where, emmc)


def test_a_point_without_its_state_is_not_saved(setup, tmp_path):
    _lay, _env, folder = setup
    emmc = str(folder / "emmc.img")
    where = str(tmp_path / "point")
    _save_point(where, emmc)
    os.unlink(os.path.join(where, "main.vm"))
    assert not vm_snapshot.saved(where, emmc)


def test_a_saved_point_starts_on_throwaway_overlays_of_its_disks(setup):
    lay, env, folder = setup
    argv, env = _command(lay, env)
    where = vm_snapshot.point_dir(lay.tmp, argv, str(folder / "emmc.img"), lay.usb_image, "loaded")
    _save_point(where, str(folder / "emmc.img"))
    assert vm.plan_snapshot(lay, _player(), argv, dict(env, SNAPSHOT="loaded")) is None
    emmc, stick = _drives(argv)
    assert emmc.startswith("file=" + host.native(os.path.join(where, "emmc.qcow2")))
    assert "format=qcow2" in emmc and "id=emmc" in emmc and emmc.endswith(",snapshot=on")
    assert stick.startswith("file=" + host.native(os.path.join(where, "stick.qcow2")))
    assert "id=stick" in stick and stick.endswith(",snapshot=on")
    assert argv[-2:] == ["-incoming", "file:%s/main.vm" % host.native(where)]
    assert "-S" not in argv


def test_a_point_not_saved_yet_boots_paused_for_the_driver(setup):
    lay, env, folder = setup
    argv, env = _command(lay, env)
    reach = vm.plan_snapshot(lay, _player(), argv, dict(env, SNAPSHOT="loaded"))
    assert os.path.isfile(os.path.join(reach.root, "owner"))        # so the player's old ones are pruned
    emmc, stick = _drives(argv)
    assert "format=raw" in emmc and "id=emmc" in emmc
    assert "snapshot=on" not in stick and "id=stick" in stick
    assert "-S" in argv and "-qmp" in argv and "-incoming" not in argv
    assert argv[-2:] == ["-global", "migration.store-global-state=off"]
    assert reach.points == ["idle", "loaded"] and reach.uses_panel
    assert reach.panel_port == int(env["CDJ_VM_PANEL_PORT"])
    idle = vm.plan_snapshot(lay, _player(), _command(lay, env)[0], dict(env, SNAPSHOT="idle"))
    assert idle.points == ["idle"] and not idle.uses_panel


@pytest.mark.parametrize("point, player, error", [
    ("warm", _player(), "known points"),
    ("idle", _player(idle_s=""), "MODEL_IDLE_S"),
    ("loaded", _player(load_steps=""), "MODEL_LOAD_STEPS"),
])
def test_a_point_the_profile_cannot_reach_is_refused(setup, point, player, error):
    lay, env, _folder = setup
    argv, env = _command(lay, env)
    with pytest.raises(SystemExit, match=error):
        vm.plan_snapshot(lay, player, argv, dict(env, SNAPSHOT=point))


def test_load_steps():
    assert vm_snapshot.parse_steps(STEPS) == [("click", 360, 115), ("wait", 0.0), ("ctl", "3 33 3 1"),
                                              ("key", "ret"), ("ctl", "zr1 m0x5f:0x20:hold"), ("lit", 35, 80, 120.0)]
    assert vm_snapshot.parse_steps("colour 46 130 1473eb 20") == [("colour", 46, 130, (0x14, 0x73, 0xeb), 20.0)]
    for bad in ("click 360", "ctl", "lit 35 80", "sendkey u 400", "colour 46 130 blue 20", "colour 46 130 1473 20",
                "drawn 1 2 3 60", "text 1 2 3 4", "runs 1 2 3 4"):
        with pytest.raises(ValueError, match="cannot read step"):
            vm_snapshot.parse_steps(bad)


class FakeQmp:
    def __init__(self, migration="completed", screens=(), blocked=()):
        self.calls, self.migration, self.screens, self.blocked = [], migration, list(screens), list(blocked)

    def call(self, name, **args):
        self.calls.append((name, args))
        if name == "migrate":
            with open(args["uri"][len("file:"):], "w") as f:
                f.write("state")
        if name == "screendump":
            with open(args["filename"], "wb") as f:
                f.write(self.screens.pop(0) if len(self.screens) > 1 else self.screens[0] if self.screens else _frame(0))
        if name == "query-migrate":
            if self.migration_started():
                return {"status": self.migration, "error-desc": "virtio-sound is unmigratable"}
            return {"blocked-reasons": self.blocked} if self.blocked else {}
        return {}

    def migration_started(self):
        return any(c[0] == "migrate" for c in self.calls)


def _reach(tmp_path, emmc, point="idle", idle_lit=""):
    return vm_snapshot.Reach(None, "mon", str(tmp_path / "root"), point, str(tmp_path / "after"), "0", STEPS,
                             0, "1280x800", emmc, idle_lit)


def test_a_point_that_is_not_saved_leaves_why(setup, tmp_path, monkeypatch):
    def refuse(sock, port):
        raise OSError("no QMP there")
    monkeypatch.setattr(vm_snapshot, "open_qmp", refuse)
    reach = _reach(tmp_path, str(setup[2] / "emmc.img"))
    monkeypatch.setattr(reach, "_release", lambda qmp: True)
    assert reach.failed == ""
    reach.run()
    assert reach.failed == "no QMP there"


def test_a_save_freezes_the_disks_before_the_state_and_runs_on(setup, tmp_path):
    _lay, _env, folder = setup
    emmc = str(folder / "emmc.img")
    where, after = tmp_path / "root" / "idle", tmp_path / "after"
    where.mkdir(parents=True)
    qmp = FakeQmp()
    _reach(tmp_path, emmc)._save(qmp, str(where), str(after))
    assert [c[0] for c in qmp.calls] == ["stop", "blockdev-snapshot-sync", "blockdev-snapshot-sync", "migrate",
                                         "query-migrate", "cont"]
    assert qmp.calls[1][1]["snapshot-file"] == host.native(str(after / "emmc.qcow2"))
    assert qmp.calls[2][1]["device"] == "stick"
    assert (where / "main.vm").read_text() == "state"
    assert (where / "emmc.stamp").read_text().strip() == vm_snapshot.stamp(emmc)


def test_a_failed_save_leaves_no_state_and_runs_on(setup, tmp_path):
    _lay, _env, folder = setup
    where = tmp_path / "root" / "idle"
    where.mkdir(parents=True)
    qmp = FakeQmp("failed")
    with pytest.raises(RuntimeError, match="unmigratable"):
        _reach(tmp_path, str(folder / "emmc.img"))._save(qmp, str(where), str(tmp_path / "after"))
    assert qmp.calls[-1][0] == "cont"
    assert not (where / "main.vm").exists()


def test_loaded_saves_idle_on_the_way_and_chains_the_overlays(setup, tmp_path, monkeypatch):
    _lay, _env, folder = setup
    monkeypatch.setattr(vm_snapshot.time, "sleep", lambda s: None)
    monkeypatch.setattr(vm_snapshot, "SETTLE_S", 0)
    reach = _reach(tmp_path, str(folder / "emmc.img"), "loaded")
    reach.steps = [s for s in reach.steps if s[0] not in ("ctl", "lit")]
    qmp = FakeQmp()
    reach._run(qmp)
    frozen = [c[1]["snapshot-file"] for c in qmp.calls if c[0] == "blockdev-snapshot-sync"][::2]
    assert [os.path.basename(os.path.dirname(f)) for f in frozen] == ["idle", "loaded", "after"]
    assert (tmp_path / "root" / "idle" / "main.vm").exists() and (tmp_path / "root" / "loaded" / "main.vm").exists()
    assert [c[0] for c in qmp.calls][2:4] == ["query-migrate", "cont"]


def test_a_qemu_that_cannot_save_is_named_before_the_boot(setup, tmp_path, monkeypatch):
    _lay, _env, folder = setup
    monkeypatch.setattr(vm_snapshot.time, "sleep", lambda s: None)
    reach = _reach(tmp_path, str(folder / "emmc.img"))
    qmp = FakeQmp(blocked=["non-migratable device: 0000:00:01.0/virtio-sound-device"])
    with pytest.raises(RuntimeError, match="virtio-sound-device; build the VM QEMU"):
        reach._run(qmp)
    assert [c[0] for c in qmp.calls] == ["blockdev-snapshot-sync", "blockdev-snapshot-sync", "query-migrate"]


@pytest.mark.parametrize("overlaid, command", [(False, "quit"), (True, "cont")])
def test_a_player_paused_by_a_lost_connection_is_released_over_a_new_one(setup, tmp_path, monkeypatch, overlaid, command):
    _lay, _env, folder = setup
    reach = _reach(tmp_path, str(folder / "emmc.img"))

    class Lost(FakeQmp):
        def call(self, name, **args):
            raise ValueError("connection lost")

    def save(qmp):
        reach.overlaid = overlaid
        qmp.call("query-migrate")

    again = FakeQmp()
    connections = [Lost(), again]
    for qmp in connections:
        qmp.close = lambda: None
    monkeypatch.setattr(vm_snapshot, "open_qmp", lambda *a, **kw: connections.pop(0))
    reach._run = save
    reach.run()
    assert [c[0] for c in again.calls] == [command]


class Clock:
    def __init__(self):
        self.now = 0.0

    def time(self):
        return self.now

    def sleep(self, s):
        self.now += s


def test_idle_waits_for_the_screen_to_settle(setup, tmp_path, monkeypatch):
    _lay, _env, folder = setup
    clock = Clock()
    monkeypatch.setattr(vm_snapshot, "time", clock)
    reach = _reach(tmp_path, str(folder / "emmc.img"))
    os.makedirs(reach.after_dir)
    # Booting for 30 s (a new picture every poll), then the browser.
    qmp = FakeQmp(screens=[_frame(i) for i in range(15)] + [_frame(99)])
    reach._settle(qmp)
    assert 30 + vm_snapshot.SETTLE_S <= clock.now <= 30 + vm_snapshot.SETTLE_S + 2 * vm_snapshot.SETTLE_POLL_S
    assert os.listdir(reach.after_dir) == []


def test_a_screen_that_ticks_in_one_strip_has_settled(setup, tmp_path, monkeypatch):
    _lay, _env, folder = setup
    clock = Clock()
    monkeypatch.setattr(vm_snapshot, "time", clock)
    reach = _reach(tmp_path, str(folder / "emmc.img"))
    os.makedirs(reach.after_dir)
    qmp = FakeQmp(screens=[_frame(1, tick=i % 2) for i in range(30)])
    reach._settle(qmp)
    assert clock.now <= vm_snapshot.SETTLE_S + 2 * vm_snapshot.SETTLE_POLL_S


def _frame(picture, tick=0):
    """A 4x40 P6 screendump: every row coloured by `picture`, the last row by `tick`."""
    rows = [bytes([picture % 256]) * 12] * 39 + [bytes([tick]) * 12]
    return b"P6\n4 40\n255\n" + b"".join(rows)


def test_a_lit_step_waits_for_its_pixel_and_gives_up_at_its_timeout(setup, tmp_path, monkeypatch):
    _lay, _env, folder = setup
    clock = Clock()
    monkeypatch.setattr(vm_snapshot, "time", clock)
    reach = _reach(tmp_path, str(folder / "emmc.img"))
    os.makedirs(reach.after_dir)
    reach._wait_lit(FakeQmp(screens=[_screen(False)] * 5 + [_screen(True)]), 1, 1, 60)
    assert clock.now == 5 * vm_snapshot.SETTLE_POLL_S
    with pytest.raises(RuntimeError, match="still dark"):
        reach._wait_lit(FakeQmp(screens=[_screen(False)]), 1, 1, 10)
    assert os.listdir(reach.after_dir) == []


def test_a_colour_step_waits_for_its_colour_on_a_screen_that_is_lit_either_way(setup, tmp_path, monkeypatch):
    _lay, _env, folder = setup
    clock = Clock()
    monkeypatch.setattr(vm_snapshot, "time", clock)
    reach = _reach(tmp_path, str(folder / "emmc.img"))
    os.makedirs(reach.after_dir)

    def screen(*rgb):
        return b"P6\n4 2\n255\n" + bytes(3 * 5) + bytes(rgb) + bytes(3 * 2)
    reach._wait_colour(FakeQmp(screens=[screen(245, 245, 245)] * 3 + [screen(20, 120, 230)]), 1, 1, (20, 115, 235), 60)
    assert clock.now == 3 * vm_snapshot.SETTLE_POLL_S
    with pytest.raises(RuntimeError, match="pixel 1,1 still not 1473eb after 10 s"):
        reach._wait_colour(FakeQmp(screens=[screen(245, 245, 245)]), 1, 1, (0x14, 0x73, 0xeb), 10)
    assert os.listdir(reach.after_dir) == []


def _strip(columns, ground=(0, 0, 0)):
    """A 20x4 P6 screendump: the box 2,1-18,3 on `ground`, its first columns in the given colours."""
    pixels = [[ground] * 20 for _ in range(4)]
    for n, colour in enumerate(columns):
        pixels[2][2 + n] = colour
    return b"P6\n20 4\n255\n" + b"".join(bytes(p) for row in pixels for p in row)


BOX = (2, 1, 18, 3)
WHITE = (255, 255, 255)


def _waiting(setup, tmp_path, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(vm_snapshot, "time", clock)
    reach = _reach(tmp_path, str(setup[2] / "emmc.img"))
    os.makedirs(reach.after_dir)
    return clock, reach


@pytest.mark.parametrize("wave", [(0x2a, 0x7f, 0xaa), (0x0f, 0x5a, 0x90), (0xc0, 0x30, 0x10)])
def test_a_drawn_step_takes_any_tracks_waveform(setup, tmp_path, monkeypatch, wave):
    clock, reach = _waiting(setup, tmp_path, monkeypatch)
    # An empty strip, 'Not Loaded.' in red, the white playhead and line, then the waveform with quiet columns.
    screens = [_strip([]), _strip([(255, 0, 0)] * 4), _strip([WHITE] * 16), _strip([wave] * 12)]
    reach.steps = vm_snapshot.parse_steps("drawn 2 1 18 3 60")
    reach._load(FakeQmp(screens=screens))
    assert clock.now == 3 * vm_snapshot.SETTLE_POLL_S


def test_a_drawn_step_says_which_waveform_never_came(setup, tmp_path, monkeypatch):
    _clock, reach = _waiting(setup, tmp_path, monkeypatch)
    with pytest.raises(RuntimeError, match="no waveform drawn in 2,1-18,3 after 10 s"):
        reach._wait_drawn(FakeQmp(screens=[_strip([WHITE] * 16)]), BOX, 10)
    with pytest.raises(ValueError, match="2,1-21,3 is not on the 20x4 screen"):
        reach._wait_drawn(FakeQmp(screens=[_strip([])]), (2, 1, 21, 3), 10)
    assert os.listdir(reach.after_dir) == []


def test_a_text_step_waits_for_the_row_to_be_filled(setup, tmp_path, monkeypatch):
    clock, reach = _waiting(setup, tmp_path, monkeypatch)
    grey, blue = (0x64, 0x64, 0x6e), (0x00, 0x7d, 0xe1)
    reach.steps = vm_snapshot.parse_steps("text 2 1 18 3 60")
    reach._load(FakeQmp(screens=[_strip([], grey), _strip([], blue), _strip([WHITE], grey)]))
    assert clock.now == 2 * vm_snapshot.SETTLE_POLL_S
    with pytest.raises(RuntimeError, match="nothing written in 2,1-18,3 after 10 s"):
        reach._wait_text(FakeQmp(screens=[_strip([], grey)]), BOX, 10)


def test_a_runs_step_waits_for_the_clock_to_count(setup, tmp_path, monkeypatch):
    clock, reach = _waiting(setup, tmp_path, monkeypatch)
    digits = [_strip([(shade,) * 3]) for shade in (200, 210, 220, 230)]
    reach.steps = vm_snapshot.parse_steps("runs 2 1 18 3 60")
    reach._load(FakeQmp(screens=[digits[0], digits[0]] + digits[1:]))
    assert clock.now == 4 * vm_snapshot.SETTLE_POLL_S
    # A clock that stands still, and one that blinks at a cue point.
    for still in ([digits[0]], [digits[0], _strip([])] * 40):
        with pytest.raises(RuntimeError, match="does not play: its clock in 2,1-18,3 stands still after 10 s"):
            reach._wait_runs(FakeQmp(screens=still), BOX, 10)
    assert os.listdir(reach.after_dir) == []


def _profile_steps():
    """(id, setting, steps) of every Linux profile's load and mixer plays."""
    for name in sorted(os.listdir(os.path.join(EMU, "models"))):
        if not name.endswith(".conf"):
            continue
        with open(os.path.join(EMU, "models", name), encoding="utf-8") as f:
            text = f.read()
        if "\nMODEL_LAUNCH=vm\n" not in text:
            continue
        for setting in ("MODEL_LOAD_STEPS", "MODEL_MIXER_PLAY_STEPS"):
            found = re.search(r'^%s="([^"]*)"' % setting, text, re.M)
            if found:
                yield name[:-len(".conf")], setting, vm_snapshot.parse_steps(found.group(1))


@pytest.mark.parametrize("player, setting, steps", [pytest.param(*p, id="%s-%s" % p[:2]) for p in _profile_steps()])
def test_no_profile_waits_for_one_tracks_waveform(player, setting, steps):
    """A pixel of the overview has the colour of the track it was measured on; a
    grey or white one at that height is the player's own (a button, the line
    under the waveform). A lit pixel can be a track's artwork, so the load steps
    have none."""
    with open(os.path.join(EMU, "players", player, "screen.json"), encoding="utf-8") as f:
        wave = json.load(f).get("wave")
    if not wave:
        return                          # a sampler has no overview
    x0, y0, x1, y1 = wave
    assert setting != "MODEL_LOAD_STEPS" or not [s for s in steps if s[0] == "lit"]
    for step in steps:
        if step[0] == "lit" or step[0] == "colour" and max(step[3]) - min(step[3]) > vm_snapshot.COLOURED:
            assert not y0 <= step[2] < y1, step
        if step[0] == "drawn":          # deck 2's is as large as deck 1's, further right
            assert (step[2], step[4], step[3] - step[1]) == (y0, y1, x1 - x0), step


@pytest.mark.parametrize("player, steps", [pytest.param(p, s, id=p) for p, setting, s in _profile_steps()
                                           if setting == "MODEL_MIXER_PLAY_STEPS"])
def test_a_mixer_play_checks_every_deck_it_plays(player, steps):
    """After each PLAY press (the XDJ-XZ plays a track as it loads it), and on the
    release check's clock of deck 2 or the one as large on its left."""
    with open(os.path.join(EMU, "players", player, "check.json"), encoding="utf-8") as f:
        x0, y0, x1, y1 = json.load(f)["regions"]["time2"]
    plays = [i for i, s in enumerate(steps) if s[0] == "ctl" and s[1].endswith("e2:0x02:hold")]
    clocks = [i for i, s in enumerate(steps) if s[0] == "runs"]
    assert len(clocks) == max(1, len(plays))
    assert all(play < clock for play, clock in zip(plays, clocks))
    assert all(play > clock for play, clock in zip(plays[1:], clocks))
    boxes = [steps[i][1:5] for i in clocks]
    assert len(set(boxes)) == len(boxes)
    for box in boxes:
        assert (box[1], box[3], box[2] - box[0]) == (y0, y1, x1 - x0) and 0 <= box[0] <= x0


def _screen(lit):
    """A 4x2 P6 screendump whose pixel 1,1 is bright or dark."""
    pixels = bytearray(4 * 2 * 3)
    if lit:
        pixels[(1 * 4 + 1) * 3] = 200
    return b"P6\n4 2\n255\n" + bytes(pixels)


def test_a_still_loading_screen_is_not_idle_while_its_pixel_is_dark(setup, tmp_path, monkeypatch):
    _lay, _env, folder = setup
    clock = Clock()
    monkeypatch.setattr(vm_snapshot, "time", clock)
    reach = _reach(tmp_path, str(folder / "emmc.img"), idle_lit="1 1")
    os.makedirs(reach.after_dir)
    # A loading screen that stays put for 60 s, then the browser.
    qmp = FakeQmp(screens=[_screen(False)] * 30 + [_screen(True)])
    reach._settle(qmp)
    assert 60 + vm_snapshot.SETTLE_S <= clock.now <= 60 + vm_snapshot.SETTLE_S + 2 * vm_snapshot.SETTLE_POLL_S


def test_a_slow_player_is_waited_for_and_one_that_never_gets_ready_is_not_saved(setup, tmp_path, monkeypatch):
    _lay, _env, folder = setup
    clock = Clock()
    monkeypatch.setattr(vm_snapshot, "time", clock)
    reach = _reach(tmp_path, str(folder / "emmc.img"), idle_lit="1 1")
    os.makedirs(reach.after_dir)
    reach._settle(FakeQmp(screens=[_screen(False)] * 250 + [_screen(True)]))
    assert 500 + vm_snapshot.SETTLE_S <= clock.now <= 500 + vm_snapshot.SETTLE_S + 2 * vm_snapshot.SETTLE_POLL_S
    with pytest.raises(RuntimeError, match="not ready after 20 minutes"):
        reach._settle(FakeQmp(screens=[_screen(False)]))
    assert os.listdir(reach.after_dir) == []
