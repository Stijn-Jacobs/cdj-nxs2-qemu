# SPDX-License-Identifier: GPL-2.0-or-later
"""Saved points of a Linux player (SNAPSHOT=idle or loaded, launcher/vm.py).

A point is the machine's state, main.vm, and the two disks as they were at
that moment: emmc.qcow2 and stick.qcow2, overlays of the eMMC image and the
stick image that QEMU froze when it saved the state. A start from the point
runs on throwaway overlays of those (snapshot=on), so it never changes them.

The run that saves a point starts paused. The driver here (Reach) first moves
both disks onto fresh overlays in the point's folder, so the eMMC image and
the stick are never written again in that run, then lets the player boot,
waits MODEL_IDLE_S and then for the screen to settle (with MODEL_IDLE_LIT's
pixel lit), and for 'loaded' runs MODEL_LOAD_STEPS. At each point it
stops the machine, moves the disks onto the next overlays (which freezes the
ones it leaves), writes the state and lets it run on.

The folder is keyed as the SH decks' (snapshot.py) by the QEMU binary, guest
kernel, guest initrd and stick, and the options that shape the machine; but
by each file's path, size and modification time rather than its content: the
four come to 700 MB, which a busy host takes 15 s to hash, as long as the
restore itself. A rebuild, a new overlay or a new stick rewrites its file. The
eMMC image changes between runs, so it is left out of the key and a point
records its size and modification time instead (emmc.stamp): a run without
SNAPSHOT that wrote to it makes the point stale.
"""

import os
import socket
import threading
import time

from . import host, ppm, snapshot
from .chain import say
from .qmp import Qmp

# A point is complete once main.vm is there; it is written last.
FILES = ("emmc.qcow2", "stick.qcow2", "emmc.stamp", "main.vm")

# Options that name host-side ends (ports, log and sound files, the window)
# or disk files, which are keyed separately: none of them shapes the guest.
_HOST_SIDE = {"-qmp", "-monitor", "-serial", "-display", "-audio", "-audiodev", "-chardev", "-drive", "-kernel",
              "-initrd"}

MIGRATE_TIMEOUT_S = 300

# A booting player redraws its screen in steps; the browser it ends on, with
# the stick listed, then stays put. How long a screen has to stay unchanged
# to be that one, checked every SETTLE_POLL_S once MODEL_IDLE_S has passed.
# A loading screen can stay up longer than that (the XDJ-AZ's, 40 s), so a
# profile can name a pixel only the settled screen lights (MODEL_IDLE_LIT).
# A busy host took over 7 minutes to light the XDJ-AZ's; past LIT_TIMEOUT_S
# nothing is saved, since every later start would begin half booted.
# A settled screen can still tick in one strip (the XDJ-RX2's deck screen
# redraws 12 of its 480 rows every few seconds), so a change to fewer than
# SETTLE_ROWS of its rows leaves it unchanged.
SETTLE_S = 20
SETTLE_ROWS = 1 / 20
SETTLE_POLL_S = 2
SETTLE_TIMEOUT_S = 300
LIT_TIMEOUT_S = 1200

# How far each channel of a 'colour' step's pixel may be from the colour it names.
COLOUR_NEAR = 24

# A 'drawn' step's waveform: a pixel is coloured when its channels are this far
# apart, which no grey, white or black of the screen is, and the waveform is there
# when this share of the box's columns has one. A drawn overview colours over 3/4
# of them whatever the track, 'Not Loaded.' in its place a fifth.
COLOURED = 60
DRAWN_COLUMNS = 1 / 2

# Every channel of a 'text' step's white is above this; no row's background is.
WHITE = 200

# QMP's range of an absolute axis, which a tap is scaled to.
ABS_MAX = 0x7FFF


def _arg(argv, flag):
    return argv[argv.index(flag) + 1]


def machine_options(argv):
    """argv[1:] without the host-side options: what makes a saved state fit."""
    out, skip = [], False
    for a in argv[1:]:
        if skip:
            skip = False
        elif a in _HOST_SIDE:
            skip = True
        else:
            out.append(a)
    return " ".join(out)


def point_dir(tmp, argv, emmc, stick, point):
    """Where a player started with argv (vm.command) keeps a saved point."""
    files = [argv[0], _arg(argv, "-kernel"), _arg(argv, "-initrd"), stick]
    options = " ".join([machine_options(argv), "emmc=" + host.native(emmc)]
                       + ["%s=%s" % (host.native(f), stamp(f)) for f in files])
    return os.path.join(snapshot.root(tmp, [], options), point)


def stamp(path):
    """A file's size and modification time."""
    st = os.stat(path)
    return "%d %d" % (st.st_size, st.st_mtime_ns)


def saved(where, emmc):
    """True when every file of the point is there and the eMMC image is the
    one it was saved over."""
    if not all(os.path.isfile(os.path.join(where, f)) for f in FILES):
        return False
    with open(os.path.join(where, "emmc.stamp")) as f:
        return f.read().strip() == stamp(emmc)


def _rgb(text):
    """(r, g, b) of 'rrggbb'."""
    if len(text) != 6:
        raise ValueError(text)
    return tuple(bytes.fromhex(text))


def parse_steps(text):
    """MODEL_LOAD_STEPS of a Linux player, ';'-separated: 'wait <s>',
    'lit <x> <y> <timeout s>' (until that pixel of the screen is bright),
    'colour <x> <y> <rrggbb> <timeout s>' (until it has that colour, on a
    screen whose light background is bright whatever it shows),
    'drawn <x0> <y0> <x1> <y1> <timeout s>' (until a waveform, of any track,
    fills that box), 'text <x0> <y0> <x1> <y1> <timeout s>' (until something is
    written in white in that box), 'runs <x0> <y0> <x1> <y1> <timeout s>' (until
    a deck's clock in that box counts, as the release check's "runs" has it),
    'click <x> <y>' (a tap on the touch screen), 'ctl <line>' (a line on the
    panel port, '<unit> <byte> <bit> <0|1>' or the bridge's '<tag> <field>:<val>:<op>')
    and 'key <qcode>'. ValueError names a step it cannot read."""
    shapes = {"wait": (float,), "lit": (int, int, float), "colour": (int, int, _rgb, float), "click": (int, int),
              "key": (str,), "drawn": (int, int, int, int, float), "text": (int, int, int, int, float),
              "runs": (int, int, int, int, float)}
    steps = []
    for words in (s.split() for s in text.split(";") if s.strip()):
        if words[0] == "ctl" and len(words) > 1:
            steps.append(("ctl", " ".join(words[1:])))
            continue
        kinds = shapes.get(words[0])
        try:
            if kinds is None or len(words) != len(kinds) + 1:
                raise ValueError
            steps.append((words[0],) + tuple(k(w) for k, w in zip(kinds, words[1:])))
        except ValueError:
            raise ValueError("MODEL_LOAD_STEPS: cannot read step '%s'" % " ".join(words)) from None
    return steps


def _screen(raw):
    shot = ppm.parse(raw)
    if shot is None:
        raise ValueError("the screendump is not a whole P6 image")
    return shot


def _rows(raw):
    """The pixel rows of a P6 screendump."""
    width, height, px = _screen(raw)
    stride = width * 3
    return [px[at:at + stride] for at in range(0, height * stride, stride)]


def _redrawn(old, new):
    """Whether screen `new` differs from `old` in more than SETTLE_ROWS of its rows."""
    a, b = _rows(old), _rows(new)
    return len(a) != len(b) or sum(x != y for x, y in zip(a, b)) > SETTLE_ROWS * len(a)


def _lit(raw, x, y):
    """Whether pixel x,y of a P6 screendump is bright."""
    return max(_pixel(raw, x, y)) > 60


def _near(raw, x, y, rgb):
    """Whether pixel x,y of a P6 screendump has the colour rgb."""
    return all(abs(a - b) <= COLOUR_NEAR for a, b in zip(_pixel(raw, x, y), rgb))


def _columns(raw, box):
    """The columns of box (x0, y0, x1, y1; the far edges left out) of a P6
    screendump, each a list of (r, g, b)."""
    width, height, px = _screen(raw)
    x0, y0, x1, y1 = box
    if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
        raise ValueError("the box %d,%d-%d,%d is not on the %dx%d screen" % (*box, width, height))
    return [[tuple(px[at:at + 3]) for at in range((y0 * width + x) * 3, (y1 * width + x) * 3, width * 3)]
            for x in range(x0, x1)]


def _drawn(raw, box):
    """Whether a waveform fills box of a P6 screendump."""
    columns = _columns(raw, box)
    return sum(any(max(p) - min(p) > COLOURED for p in c) for c in columns) > DRAWN_COLUMNS * len(columns)


def _written(raw, box):
    """Whether box of a P6 screendump has a white pixel."""
    return any(min(p) > WHITE for c in _columns(raw, box) for p in c)


def _pixel(raw, x, y):
    """The (r, g, b) of pixel x,y of a P6 screendump."""
    width, _height, px = _screen(raw)
    at = (y * width + x) * 3
    return tuple(px[at:at + 3])


def touch(qmp, size, x, y, down):
    """The finger put on, or taken off, pixel x,y of a touch screen of `size`."""
    qmp.call("input-send-event", events=[
        {"type": "abs", "data": {"axis": "x", "value": x * ABS_MAX // (size[0] - 1)}},
        {"type": "abs", "data": {"axis": "y", "value": y * ABS_MAX // (size[1] - 1)}},
        {"type": "btn", "data": {"button": "left", "down": down}}])


def open_qmp(monsock, mon, timeout=120.0):
    """QMP over the driver's own socket (scripts/run/cdj_monsock.py's transport)."""
    if not monsock.wait_up(mon, timeout):
        raise OSError("the player's QMP socket never came up")
    return Qmp(monsock.connect(mon, timeout=None))


class Reach:
    """Drives a run that starts paused, with QMP on `mon`, to `point` and
    saves it there ('loaded' saves 'idle' on the way). after_dir takes the
    overlays that hold what the run writes once the last point is saved."""

    def __init__(self, monsock, mon, root, point, after_dir, idle_s, steps, panel_port, screen, emmc, idle_lit=""):
        self.monsock, self.mon, self.root, self.after_dir = monsock, mon, root, after_dir
        self.points = ["idle", "loaded"] if point == "loaded" else ["idle"]
        self.idle_s, self.steps, self.panel_port = idle_s, parse_steps(steps) if point == "loaded" else [], panel_port
        self.width, self.height = (int(v) for v in screen.split("x"))
        self.emmc_stamp = stamp(emmc)
        self.idle_lit = tuple(int(v) for v in idle_lit.split()) if idle_lit else None
        self.overlaid = False           # both disks are on the first point's overlays
        self.thread = None
        self.failed = ""                # why a point was not saved

    @property
    def uses_panel(self):
        return any(s[0] == "ctl" for s in self.steps)

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def done(self):
        return self.thread is None or not self.thread.is_alive()

    def clean(self):
        """Removes what the run wrote after its last point, once QEMU is gone."""
        for drive in ("emmc", "stick"):
            try:
                os.unlink(os.path.join(self.after_dir, drive + ".qcow2"))
            except FileNotFoundError:
                pass
        try:
            os.rmdir(self.after_dir)
        except OSError:
            pass

    def _move_disks(self, qmp, folder):
        for drive in ("emmc", "stick"):
            qmp.call("blockdev-snapshot-sync", device=drive, format="qcow2",
                     **{"snapshot-file": host.native(os.path.join(folder, drive + ".qcow2"))})

    def run(self):
        qmp = None
        try:
            qmp = open_qmp(self.monsock, self.mon)
            self._run(qmp)
        except (OSError, RuntimeError, ValueError) as e:
            self.failed = str(e)
            say("snapshot: not saved (%s)" % e)
            if not self._release(qmp):
                say("snapshot: the player is left paused; stop it and start it again")
        finally:
            if qmp:
                qmp.close()

    def _release(self, qmp):
        """Lets a player that a failed save left paused run on, or stops it
        while its disks are not on overlays yet: it would write the stick
        image itself. A lost connection is tried once more."""
        if not self.overlaid:
            say("snapshot: stopping the player; start it again")
        for attempt in range(2):
            try:
                if attempt:
                    qmp = open_qmp(self.monsock, self.mon, timeout=5.0)
                if qmp:
                    qmp.call("cont" if self.overlaid else "quit")
                    return True
            except (OSError, RuntimeError, ValueError):
                pass
            finally:
                if attempt and qmp:
                    qmp.close()
        return False

    def _run(self, qmp):
        dirs = [os.path.join(self.root, p) for p in self.points]
        os.makedirs(self.after_dir, exist_ok=True)
        for d in dirs:
            os.makedirs(d, exist_ok=True)
            for name in ("main.vm", "emmc.stamp"):
                try:
                    os.unlink(os.path.join(d, name))
                except FileNotFoundError:
                    pass
        self._move_disks(qmp, dirs[0])
        self.overlaid = True
        # A stock QEMU's virtio-sound blocks every save: say so now, not after the boot.
        blocked = qmp.call("query-migrate").get("blocked-reasons")
        if blocked:
            raise RuntimeError("%s; build the VM QEMU with ./build.sh vm" % "; ".join(blocked))
        qmp.call("cont")
        time.sleep(float(self.idle_s))
        self._settle(qmp)
        for n, d in enumerate(dirs):
            if n:
                self._load(qmp)
            self._save(qmp, d, dirs[n + 1] if n + 1 < len(dirs) else self.after_dir)

    def _settle(self, qmp):
        """Returns once the screen has not changed for SETTLE_S, or after
        SETTLE_TIMEOUT_S, both counted with the idle_lit pixel lit."""
        shot = os.path.join(self.after_dir, "screen.ppm")
        began = lit = time.time()
        shown, since = None, began
        try:
            while time.time() - lit < SETTLE_TIMEOUT_S:
                qmp.call("screendump", filename=host.native(shot))
                with open(shot, "rb") as f:
                    raw = f.read()
                if self.idle_lit and not _lit(raw, *self.idle_lit):
                    shown, lit = None, time.time()
                    if lit - began >= LIT_TIMEOUT_S:
                        raise RuntimeError("the player was not ready after %d minutes" % (LIT_TIMEOUT_S // 60))
                elif shown is None or _redrawn(shown, raw):
                    shown, since = raw, time.time()
                elif time.time() - since >= SETTLE_S:
                    break
                time.sleep(SETTLE_POLL_S)
        finally:
            os.unlink(shot)

    def _save(self, qmp, where, next_dir):
        t0 = time.time()
        qmp.call("stop")
        try:
            self._move_disks(qmp, next_dir)
            part = os.path.join(where, "main.vm.part")
            qmp.call("migrate", uri="file:" + host.native(part))
            deadline = time.time() + MIGRATE_TIMEOUT_S
            status = qmp.call("query-migrate")
            while status.get("status") not in ("completed", "failed", "cancelled") and time.time() < deadline:
                time.sleep(0.5)
                status = qmp.call("query-migrate")
            if status.get("status") != "completed":
                raise RuntimeError("migration %s%s" % (status.get("status", "never started"),
                                                       ": " + status["error-desc"] if "error-desc" in status else ""))
            with open(os.path.join(where, "emmc.stamp"), "w") as f:
                f.write(self.emmc_stamp + "\n")
            os.replace(part, os.path.join(where, "main.vm"))
        finally:
            qmp.call("cont")
        say("snapshot: '%s' saved in %.1f s -> %s" % (os.path.basename(where), time.time() - t0, host.native(where)))

    def _load(self, qmp):
        panel = socket.create_connection(("127.0.0.1", self.panel_port)) if self.uses_panel else None
        try:
            for step in self.steps:
                if step[0] == "wait":
                    time.sleep(step[1])
                elif step[0] == "click":
                    self._touch(qmp, step[1], step[2], True)
                    time.sleep(0.08)
                    self._touch(qmp, step[1], step[2], False)
                elif step[0] == "lit":
                    self._wait_lit(qmp, *step[1:])
                elif step[0] == "colour":
                    self._wait_colour(qmp, *step[1:])
                elif step[0] == "drawn":
                    self._wait_drawn(qmp, step[1:5], step[5])
                elif step[0] == "text":
                    self._wait_text(qmp, step[1:5], step[5])
                elif step[0] == "runs":
                    self._wait_runs(qmp, step[1:5], step[5])
                elif step[0] == "ctl":
                    panel.sendall((step[1] + "\n").encode())
                elif step[0] == "key":
                    for down in (True, False):
                        qmp.call("input-send-event", events=[
                            {"type": "key", "data": {"down": down, "key": {"type": "qcode", "data": step[1]}}}])
                        time.sleep(0.1)
        finally:
            if panel:
                panel.close()

    def _wait_lit(self, qmp, x, y, timeout):
        self._wait_screen(qmp, lambda raw: _lit(raw, x, y), timeout, "pixel %d,%d still dark" % (x, y))

    def _wait_colour(self, qmp, x, y, rgb, timeout):
        self._wait_screen(qmp, lambda raw: _near(raw, x, y, rgb), timeout,
                          "pixel %d,%d still not %s" % (x, y, bytes(rgb).hex()))

    def _wait_drawn(self, qmp, box, timeout):
        self._wait_screen(qmp, lambda raw: _drawn(raw, box), timeout,
                          "no waveform drawn in %d,%d-%d,%d" % tuple(box))

    def _wait_text(self, qmp, box, timeout):
        self._wait_screen(qmp, lambda raw: _written(raw, box), timeout,
                          "nothing written in %d,%d-%d,%d" % tuple(box))

    def _wait_runs(self, qmp, box, timeout):
        from . import probe             # which imports this module
        seen = set()

        def counts(raw):
            seen.add(probe.region_sig(_screen(raw), box))
            return len(seen) >= probe.STEP_DEFAULTS["looks"]
        self._wait_screen(qmp, counts, timeout, "the deck does not play: its clock in %d,%d-%d,%d stands still" % tuple(box))

    def _wait_screen(self, qmp, shows, timeout, unmet):
        """Returns once shows(screendump) is true; RuntimeError(unmet) after timeout s."""
        shot = os.path.join(self.after_dir, "screen.ppm")
        deadline = time.time() + timeout
        try:
            while True:
                qmp.call("screendump", filename=host.native(shot))
                with open(shot, "rb") as f:
                    if shows(f.read()):
                        return
                if time.time() >= deadline:
                    raise RuntimeError("%s after %g s of the load steps" % (unmet, timeout))
                time.sleep(SETTLE_POLL_S)
        finally:
            os.unlink(shot)

    def _touch(self, qmp, x, y, down):
        touch(qmp, (self.width, self.height), x, y, down)
