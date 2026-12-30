# SPDX-License-Identifier: GPL-2.0-or-later
"""Save a running deck, every board, so a later run starts from this moment.

    usage: python3 -m scripts.run.snapshot_deck <tag> <dir>
           python3 -m scripts.run.snapshot_deck --reach <point> <monitor> <dir>

MAIN needs its monitor (MAIN_MON=1). Both boards are stopped, the link
between them is given a moment to drain into their receive buffers, each is
written to <dir>/main.vm and <dir>/gui.vm, and both run on. Start a deck from
the pair with SNAPSHOT_IN=<dir>: the same build, firmware, medium and knobs as
the run that saved it, or QEMU refuses the state.

--reach drives a one-board deck (launcher/deck.py) to a point and saves it
into <dir>/main.vm: 'idle' MODEL_IDLE_S seconds after its monitor comes up,
'loaded' after MODEL_LOAD_STEPS from there, saving 'idle' beside it on the
way. The steps are ';'-separated: 'sendkey <key> <ms>' (the monitor's
sendkey), 'key <payload>' (one datagram to the panel key socket,
CDJ_PANEL_KEYSOCK), 'panel <at>:<value>+...' (halfwords of the panel's frame,
on a board with a front-panel device of its own) and 'wait <seconds>'.
"""

import contextlib
import hashlib
import os
import re
import socket
import sys
import time

from scripts.run import cdj_monsock

LINK_DRAIN_S = 1.0
SAVE_TIMEOUT_S = 120

# A booting deck redraws its screen in steps and sits on each for a while (the
# CDJ-2000NXS, with its host slowed to a 125 s boot: up to 25 s); the idle
# screen it ends on never changes again.
SETTLE_S = 45
SETTLE_POLL_S = 2
SETTLE_TIMEOUT_S = 300
SCREENDUMP_TIMEOUT_S = 10


def _command(mon, line, deadline):
    """A monitor command that waits out refused connects: while a save holds
    QEMU's main loop the monitor accepts nobody, and on Windows a full listen
    backlog refuses rather than queues."""
    while True:
        try:
            return cdj_monsock.command(mon, line)
        except OSError:
            if time.time() >= deadline:
                raise
            time.sleep(0.5)


def _status(mon, deadline):
    out = _command(mon, "info migrate", deadline).decode("utf-8", "replace")
    # QEMU 10 shortened "Migration status:" to "Status:".
    m = re.search(r"^(?:Migration s|S)tatus:\s*(\S+)", out, re.M)
    return m.group(1) if m else ""


def _read_to_prompt(sock):
    """Reads the monitor up to its next prompt. A socket closed with a reply
    still unread is reset on Windows, which can leave the monitor dead."""
    sock.settimeout(0.25)
    seen, end = b"", time.time() + SCREENDUMP_TIMEOUT_S
    while not seen.rstrip().endswith(b"(qemu)") and time.time() < end:
        try:
            part = sock.recv(65536)
        except socket.timeout:
            continue
        if not part:
            return
        seen += part


def screendump(mon, path):
    """Writes the deck's screen to path and returns its digest, None if the
    monitor gave no picture."""
    try:
        os.unlink(path)
    except OSError:
        pass
    try:
        with contextlib.closing(cdj_monsock.connect(mon)) as sock:
            _read_to_prompt(sock)
            sock.sendall(("screendump %s\n" % path.replace("\\", "/")).encode())
            _read_to_prompt(sock)
        with open(path, "rb") as f:
            return hashlib.md5(f.read()).hexdigest()
    except OSError:
        return None


def wait_settled(mon, idle_s, screen_path):
    """Waits for the deck to finish booting: at least idle_s seconds, and the
    screen unchanged for SETTLE_S. False once SETTLE_TIMEOUT_S has passed
    without that. screen_path keeps the last picture taken."""
    start = time.time()
    shown, since = None, start
    while True:
        now = time.time()
        digest = screendump(mon, screen_path)
        if digest != shown:
            shown, since = digest, now
        if now - start >= idle_s and now - since >= SETTLE_S:
            return True
        if now - start >= SETTLE_TIMEOUT_S:
            return False
        time.sleep(SETTLE_POLL_S)


def wait_ready(mon, model_id, idle_s, screen_path):
    """Waits until the deck's screen shows it up and taking keys (the
    "ready" box of players/<model_id>/screen.json), so the point is saved at
    that moment and not after a fixed idle. False once the screen has stayed
    the same for as long as the probe allows a deck that is not coming up
    (probe.READY_STILL idles), or has not come up in READY_LIMIT idles."""
    from launcher import probe
    start = last_change = time.time()
    seen = None
    while time.time() < start + idle_s * probe.READY_LIMIT:
        look = screendump(mon, screen_path)
        if look and probe.deck_ready(screen_path, model_id):
            return True
        if look != seen:
            seen, last_change = look, time.time()
        elif time.time() - last_change > idle_s * probe.READY_STILL:
            return False
        time.sleep(SETTLE_POLL_S)
    return False


def save(main_mon, gui_mon, out_dir):
    """True once every board is saved; they are running again either way. A
    deck whose display runs inside MAIN has no gui_mon."""
    os.makedirs(out_dir, exist_ok=True)
    boards = [(main_mon, os.path.join(out_dir, "main.vm"))]
    if gui_mon:
        boards.append((gui_mon, os.path.join(out_dir, "gui.vm")))
    for mon, _ in boards:
        _command(mon, "stop", time.time() + SAVE_TIMEOUT_S)
    if gui_mon:
        time.sleep(LINK_DRAIN_S)
    ok = True
    try:
        for mon, path in boards:
            part = path + ".part"
            deadline = time.time() + SAVE_TIMEOUT_S
            _command(mon, 'migrate "file:%s"' % part.replace("\\", "/"), deadline)
            status = _status(mon, deadline)
            while status not in ("completed", "failed", "cancelled") and time.time() < deadline:
                time.sleep(0.5)
                status = _status(mon, deadline)
            if status != "completed":
                print("snapshot: %s not saved (migration %s)" % (path, status or "never started"))
                ok = False
                break
            os.replace(part, path)
    finally:
        for mon, _ in boards:
            _command(mon, "cont", time.time() + SAVE_TIMEOUT_S)
    return ok


def parse_steps(text):
    """MODEL_LOAD_STEPS as ("wait", seconds), ("key", payload), ("panel", state)
    and ("sendkey", key, ms) tuples; ValueError names a step it cannot read."""
    steps = []
    for words in (s.split() for s in text.split(";") if s.strip()):
        step = None
        try:
            if words[0] == "wait" and len(words) == 2:
                step = ("wait", float(words[1]))
            elif words[0] == "key" and len(words) == 2:
                step = ("key", words[1])
            elif words[0] == "sendkey" and len(words) in (2, 3):
                step = ("sendkey", words[1], int(words[2]) if len(words) == 3 else 100)
            elif words[0] == "panel" and len(words) == 2:
                if not all(len([int(n, 0) for n in part.split(":")]) == 2 for part in words[1].split("+")):
                    raise ValueError
                step = ("panel", words[1])
        except ValueError:
            pass
        if step is None:
            raise ValueError("MODEL_LOAD_STEPS: cannot read step '%s'" % " ".join(words))
        steps.append(step)
    return steps


def do_step(mon, step, keysock):
    """Carry out one step of parse_steps."""
    if step[0] == "wait":
        time.sleep(step[1])
    elif step[0] == "sendkey":
        _command(mon, "sendkey %s %d" % (step[1], step[2]), time.time() + 10)
    elif step[0] == "panel":
        _command(mon, "qom-set /machine/front-panel state " + step[1], time.time() + 10)
    elif step[0] == "key":
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(step[1].encode(), ("127.0.0.1", keysock))


def run_steps(mon, steps, keysock):
    for step in parse_steps(steps):
        do_step(mon, step, keysock)


def reach(point, mon, out_dir):
    """Drive a one-board deck from power-on to point and save it there."""
    if not cdj_monsock.wait_up(mon):
        print("snapshot: the deck's monitor never came up")
        return False
    idle_s = float(os.environ.get("MODEL_IDLE_S", "60"))
    ready = os.environ.get("MODEL_READY", "")
    if ready:
        os.makedirs(os.path.dirname(out_dir), exist_ok=True)
        screen_path = os.path.join(os.path.dirname(out_dir), "screen.ppm")
        try:
            if not wait_ready(mon, ready, idle_s, screen_path):
                print("snapshot: the deck's screen never showed it ready; nothing saved")
                return False
        finally:
            if os.path.exists(screen_path):
                os.unlink(screen_path)
    else:
        time.sleep(idle_s)
    root = os.path.dirname(out_dir)
    if point == "loaded":
        if not os.path.isfile(os.path.join(root, "idle", "main.vm")):
            save(mon, None, os.path.join(root, "idle"))
        run_steps(mon, os.environ.get("MODEL_LOAD_STEPS", ""), int(os.environ.get("CDJ_PANEL_KEYSOCK", "0")))
    t0 = time.time()
    ok = save(mon, None, out_dir)
    print("snapshot: '%s' %s in %.1f s -> %s" % (point, "saved" if ok else "FAILED", time.time() - t0, out_dir))
    return ok


def main(argv):
    if len(argv) == 4 and argv[0] == "--reach":
        return 0 if reach(*argv[1:]) else 1
    if len(argv) != 2:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    tag, out_dir = argv
    t0 = time.time()
    ok = save("/tmp/cdj-%s-main-mon.sock" % tag, "/tmp/cdj-%s-gui-mon.sock" % tag, out_dir)
    print("snapshot: %s in %.1f s -> %s" % ("saved" if ok else "FAILED", time.time() - t0, out_dir))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
