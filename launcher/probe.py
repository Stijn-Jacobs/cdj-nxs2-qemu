# SPDX-License-Identifier: GPL-2.0-or-later
"""Probe one player with one USB stick, headless, and report what it did as
JSON: did the track load, did it play (the minimap playhead moved), was
a waveform drawn and in colour or blue, did the REMAIN time change, are the
title, key and BPM fields drawn, and did the error banner or an error log line
appear.

  usage: bash scripts/run/probe.sh <model> <stick.img | stick folder> [options]
    --runs N      runs, each a fresh boot (default 2); the report says
                  whether they agree
    --frames N    film frames after the load, one a second (default 20)
    --tracks T    which rows of the track list to load: 1 (default), 1-4 or
                  1,3 (a Linux player: 1 only); each track is its own
                  --runs boots. The report keeps
                  one entry per track in "tracks"; "summary" and "runs" are
                  the first track's
    --out DIR     where the report, the per-run logs and the field crops go
                  (default ./probe-<model>-<time>)
    --keep        keep each run's frames in DIR
    --report json|text   what goes to stdout (default text); DIR/report.json
                  is always written

A folder is turned into a FAT16 image first (scripts/media/make_usb_image.py,
which needs pyfatfs); of a folder or drive too large for that, only its
database and the first tracks are copied, and the report says "partial". The
probe never writes to the stick itself: the run boots on a snapshot copy of
the image.

What "played" means: the scorer score_playhead.py reports MOTION, i.e. the
overview strip changes across healthy frames. The title bar test the load
driver prints (its VERDICT line) only says a title was drawn; it is reported
as title_bar_loaded and never as played. The REMAIN readout can be driven
cosmetically, so time_counted_down is reported but is not the verdict.

Runs one deck at a time, at normal priority unless PRIO is set. The NXS2
runs through the rig (MODEL_LAUNCH=rig); the CDJ-2000 and CDJ-2000NXS boot as
one-board decks (MODEL_LAUNCH=deck), cold, and load with their profile's
MODEL_LOAD_STEPS.
"""

import argparse
import glob
import hashlib
import json
import os
import random
import re
import shutil
import socket
import string
import subprocess
import sys
import threading
import time

from . import chain, drawn_screen, host, ppm, screen, snapshot, units, vm_snapshot, wavcheck, wire
from .qmp import Qmp
from . import model as cdj_model
from .layout import Layout

# score_playhead.py's rows: the NXS2's (#, full, wave, wave-sig, remain-sig,
# err) and the marker layouts' (#, full, wave, playhead x, remain-sig).
ROW = re.compile(r"^\s+(\d+)\s+(\d+)\s+(\d+)\s+(\w+)\s+(\w+)\s+(\d+)")
ROW_MARKER = re.compile(r"^\s+(\d+)\s+(\d+)\s+(\d+)\s+(-?\d+)\s+([0-9a-f]{8})\b")
VERDICT = re.compile(r"VERDICT:\s*(?:\*\*\s*)?(\w+)")
# Lines of MAIN's own log that mean the firmware refused or failed the track.
# The log is Shift-JIS; these are its ASCII parts.
ERR_LOG = re.compile(rb"ErrEnd|E-8\d{3}|CANNOT PLAY")
# A run that has not ended this long after its film should have is stopped.
SLACK_S = 420


def frame_index(path):
    m = re.search(r"-f(\d+)\.", os.path.basename(path))
    return int(m.group(1)) if m else -1


def run_stem(prefix, pid=None, rng=random):
    """A tag stem no other run on this host shares: the prefix, this process's
    id in base 36 and three random letters. The tag names a run's monitor
    socket, film and logs, so two checks started in the same minute must
    never get the same one."""
    n, digits = os.getpid() if pid is None else pid, ""
    while True:
        n, d = divmod(n, 36)
        digits = "0123456789abcdefghijklmnopqrstuvwxyz"[d] + digits
        if not n:
            break
    return prefix + digits + "".join(rng.choice(string.ascii_lowercase) for _ in range(3))


def stick_image(stick, out, rows=1):
    """The image to boot: the stick itself, or one built from a folder or
    drive, sized as setup sizes its own and built with the Python setup found
    pyfatfs in. Of a folder too large to copy whole, only what a check of the
    first `rows` rows of its track list needs is copied (partial_stick), and
    partial_of says so for the image."""
    if os.path.isfile(stick):
        return os.path.abspath(stick)
    if not os.path.isdir(stick):
        raise SystemExit("no stick image or folder at %s" % stick)
    from . import conf, partial_stick, pythons, setup
    lay = Layout()
    img = os.path.join(out, "stick.img")
    source, partial = stick, None
    if partial_stick.larger_than(stick):
        source = os.path.join(out, "stick-copy")
        chain.err("%s is too large to copy whole: copying its database and the first tracks" % stick)
        shutil.rmtree(source, ignore_errors=True)
        try:
            partial = partial_stick.copy(stick, source, rows)
        except (ValueError, OSError) as e:
            raise SystemExit(str(e))
    values = conf.load(lay.conf, warn=chain.err) if os.path.isfile(lay.conf) else {}
    py = pythons.Pythons(lay.emu, "", values.get("CDJ_TOOLS_PYTHON", "")).first_with("pyfatfs")
    chain.err("building a FAT16 image of %s" % stick)
    tool = os.path.join(lay.scripts, "media", "make_usb_image.py")
    r = subprocess.run((pythons.argv_of(py) if py else host.python_argv()) +
                       [tool, source, img, str(setup.stick_size_mb(source)[1])])
    if partial:
        shutil.rmtree(source, ignore_errors=True)
        with open(img + PARTIAL, "w") as f:
            json.dump(partial, f)
    else:
        chain.remove(img + PARTIAL)
    if r.returncode or not os.path.isfile(img):
        raise SystemExit("could not build an image of %s (make_usb_image.py needs pyfatfs)" % stick)
    return img


# Beside an image that holds only a part of its stick: partial_stick.copy's counts.
PARTIAL = ".partial.json"


def partial_of(img):
    """{"tracks", "copied"} of an image stick_image built from a part of a
    stick, else None."""
    try:
        with open(img + PARTIAL) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def score(lay, model_id, frames, crops):
    """score_playhead.py's rows and verdict, and read_fields.py's fields.
    `frames` is one folder of f0000.ppm, f0001.ppm, ... in film order: the
    scorer reads each argument as a run of its own."""
    scorer = os.path.join(lay.run, "score_playhead.py")
    r = subprocess.run(host.python_argv() + ["-W", "ignore", scorer, "--model", model_id, frames],
                       capture_output=True, text=True)
    rows = [(ROW.match(l) or ROW_MARKER.match(l)).groups() for l in r.stdout.splitlines()
            if ROW.match(l) or ROW_MARKER.match(l)]
    m = VERDICT.search(r.stdout)
    verdict = m.group(1) if m else "NONE"
    reader = os.path.join(lay.run, "read_fields.py")
    f = subprocess.run(host.python_argv() + ["-W", "ignore", reader, "--model", model_id, "--crops", crops] +
                       sorted(glob.glob(os.path.join(frames, "f*.ppm"))),
                       capture_output=True, text=True)
    try:
        fields = json.loads(f.stdout)
    except ValueError:
        fields = {"error": (f.stdout + f.stderr).strip()[-400:]}
    return rows, verdict, fields, r.stdout


def log_errors(path):
    """The lines of a firmware log that mean it refused or failed the track."""
    out = []
    if os.path.isfile(path):
        with open(path, "rb") as f:
            for line in f:
                if ERR_LOG.search(line):
                    out.append(line.decode("ascii", "replace").strip()[:200])
    return out


def stop_after(p, t0, budget, tag):
    """Wait for p, at most `budget` seconds from t0; then ask the run to stop.
    True when it had to be stopped."""
    while p.poll() is None and time.time() < t0 + budget:
        time.sleep(2)
    if p.poll() is None:
        chain.err("[%s] still running after %d s: stopping it" % (tag, time.time() - t0))
        stop = chain.stop_file()
        if stop:
            open(stop, "a").close()
        try:
            p.wait(120)
        except subprocess.TimeoutExpired:
            p.kill()
        return True
    return False


# --- the functions check ------------------------------------------------------
#
# After the load and its film a run can press the player's own controls, in
# the order its check.json lists them, with the panel datagrams the virtual
# deck app sends (midi/cdj_actions.py), and judge each control from the
# screen alone: the overview strip's playhead column and the signatures of
# named screen regions. A step polls the screen and passes the moment its
# condition is seen; its within_s is only the bound for a FAIL. The first
# FAIL ends the sequence, since every later step starts from the state the
# one before it left.

def read_ppm(path):
    """(width, height, RGB bytes) of a binary PPM, None when it is not one."""
    try:
        with open(path, "rb") as f:
            return ppm.parse(f.read())
    except OSError:
        return None


def marker_column(img, box, lit=False, rgb=None):
    """(pixels, x) of the column in box with the most playhead pixels, as
    score_playhead.py's marker_x counts them: white while playing and red
    while paused, and yellow while SLIP is on, on a lit glass (lit) any dot
    with a bright blue channel, or the screen map's own marker colour (rgb)."""
    w, _h, px = img
    x0, y0, x1, y1 = box
    best, at = 0, -1
    for x in range(x0, x1):
        n = 0
        for y in range(y0, y1):
            i = (y * w + x) * 3
            r, g, b = px[i], px[i + 1], px[i + 2]
            if (max(abs(r - rgb[0]), abs(g - rgb[1]), abs(b - rgb[2])) <= MARKER_TOL if rgb else
                    b > LIT if lit else r > 200 and ((g > 200 and (b > 200 or b < 80)) or (g < 80 and b < 80))):
                n += 1
        if n > best:
            best, at = n, x
    return best, at


# score_playhead.py's THR: a lit dot's blue channel is above this.
LIT = 150
# And its MARKER_TOL: how far each channel of a marker pixel may be from the map's "marker_rgb".
MARKER_TOL = 16


def playhead(img, box, need, lit=False, rgb=None):
    """x of the strip column with the most playhead pixels; -1 when no column
    has `need`."""
    best, at = marker_column(img, box, lit, rgb)
    return at if best >= need else -1


def region_sig(img, box):
    """A short digest of the pixels in box."""
    w, _h, px = img
    x0, y0, x1, y1 = box
    h = hashlib.sha1()
    for y in range(y0, y1):
        h.update(px[(y * w + x0) * 3:(y * w + x1) * 3])
    return h.hexdigest()[:8]


def observe(path, view, t):
    """What one screen shows: {"t", "x", "sigs": {region: digest}, "img",
    "boxes": {region: box}}, or None.
    x is -1 on a player without a strip. With a view["wav"] (wavcheck.Tail)
    "peak" is the loudest sample written since the last look."""
    img = read_ppm(path)
    if not img:
        return None
    box = view.get("head") or view.get("wave")
    x = playhead(img, box, view["marker"], view.get("lit", False), view.get("marker_rgb")) if box else -1
    seen = {"t": t, "x": x,
            "sigs": {k: region_sig(img, b) for k, b in view["regions"].items()},
            "img": img, "boxes": view["regions"]}
    if view.get("wav"):
        seen["peak"] = view["wav"].peak()
    return seen


# A step's knobs, check.json's values over these, a step's own over both.
STEP_DEFAULTS = {
    "move_px": 4,       # the playhead moved: this many pixels past where it was
    "tol_px": 2,        # the playhead held: within this many pixels
    "back_px": 3,       # the playhead jumped back: this many pixels behind its furthest point
    "still_s": 1.5,     # the playhead held at least this long, and long enough to have moved move_px at the
                        # rate it played at before the steps
    "hold_s": 0.3,      # how long a key is held down
    "within_s": 30,     # the bound for a step (or three of its holds, if longer); it passes as soon as its
                        # condition is seen
    "poll_s": 0.3,      # the pause between two looks at the screen
    "jog_s": 2.0,       # a "jog" control turns the platter this long
    "near_px": 6,       # "near": the playhead came within this many pixels of the mark
    "rate_ratio": 1.3,  # "faster" / "slower": the playhead's speed against its speed before the steps,
                        # over at least still_s of looks
    "slow": 1,          # how many times longer than a real-time deck a step may take: a deck without its
                        # DSP module runs the track at a fraction of real time (SLOW_NO_MODULE)
    "blink": False,     # the playhead blinks: a look that does not show it says nothing about where it is
    "colour_tol": 16,   # "shows": a pixel is the colour when no channel differs by more than this
    "lit_share": 0.02,  # "lit" / "dark": the share of a key's box its lamp has to change on the face; less
                        # where the lamp is a dot on a large key
    "looks": 4,         # "runs": the region showed this many different digests, so one redraw is not a readout that runs
    "colour_px": 40,    # "shows": this many such pixels in the region
    "never": False,     # the step passes when its conditions are not met within its bound
}
# The needle search strip in report bytes 0x0C-0x0D, big-endian: the touch bit and the position, up to
# NEEDLE_MAX unless the player's face gives its own end ("needle_report").
NEEDLE_TOUCH = 0x80
NEEDLE_MAX = 511
KEY_GAP_S = 1.0         # between the keys or taps of a step that works several, for the deck to take each one
SLOW_NO_MODULE = 2.5    # slow: a DSP program run without its module plays at 0.4 to 0.7 of real time on a CI runner
CONDITIONS = ("moves", "jumps", "stops", "returns", "back", "changes", "restores", "faster", "slower", "near",
              "runs", "holds", "sounds", "silent",
              "shows", "sends")
# What of the DSP's output the sound check wants, in the machine's time, and the longest to wait for it.
DSP_SOUND_S, DSP_WAIT_S = 2.0, 60


def held(seen, at, q):
    """True when the playhead has stayed within tol_px of `at` (of where it is
    now, when at is None) for window_s up to the last look. On a blinking
    playhead (q["blink"]) the looks that do not show it are passed over."""
    if q.get("blink"):
        seen = [o for o in seen if o["x"] >= 0]
    if not seen or seen[-1]["x"] < 0:
        return False
    ref = seen[-1]["x"] if at is None else at
    i = len(seen)
    while i > 0 and seen[i - 1]["x"] >= 0 and abs(seen[i - 1]["x"] - ref) <= q["tol_px"]:
        i -= 1
    if i == len(seen):
        return False
    return seen[-1]["t"] - seen[i]["t"] >= q["window_s"]


def steady(seen, same, window_s):
    """True when same(look) has held for window_s up to the last look."""
    since = None
    for o in reversed(seen):
        if not same(o):
            break
        since = o["t"]
    return since is not None and seen[-1]["t"] - since >= window_s


def add_look(seen, o):
    """Add a look to a step's list, where only the newest keeps its picture."""
    if seen:
        seen[-1].pop("img", None)
    seen.append(o)


def colour_pixels(img, box, rgb, tol):
    """How many pixels in box are within tol of rgb on every channel."""
    w, _h, px = img
    x0, y0, x1, y1 = box
    n = 0
    for y in range(y0, y1):
        row = px[(y * w + x0) * 3:(y * w + x1) * 3]
        n += sum(1 for i in range(0, len(row), 3)
                 if all(abs(row[i + c] - rgb[c]) <= tol for c in range(3)))
    return n


def condition(cond, before, seen, marks, q):
    """Whether the looks since a step's control met one of its conditions.
    `before` is the last look ahead of the control, `marks` the looks earlier
    steps saved by name, `q` the step's knobs with window_s.

      moves              the playhead got move_px past where it was
      jumps              it got move_px further from one look to the next: more than playing covers there
      stops              it held still for window_s
      returns:<mark>     it holds within tol_px of where it was at <mark>
      back               it jumped back_px behind its furthest point
      near:<mark>        it came within near_px of where it was at <mark> (the look before the control was
                         further away)
      faster / slower    over the looks it moved rate_ratio times faster / slower than q["rate"], the
                         px a second it moved at before the steps (at least three looks)
      changes:<region>   the region's digest changed and kept its new value for two looks
      restores:<region>@<mark>   it is back to its digest at <mark>, for two looks
      runs:<region>      the region showed q["looks"] different digests: a counter that counts
      holds:<region>     its digest stayed the same for window_s
      sounds             the player's sound output carried sound
      silent             it carried none for window_s
      shows:<region>=<rrggbb>    colour_px pixels of the region have that colour, or with <rrggbb>|<rrggbb>
                                 one of the two: a readout the deck draws in another one when it is the master
      sends:<port>=<payload>     since the step's control the deck sent a UDP datagram to <port> holding
      sends:usb=<payload>        <payload> (text, or 0x hex), or its USB port a packet (see wire)
    """
    kind, _, arg = cond.partition(":")
    xs = [o["x"] for o in seen if o["x"] >= 0]
    if kind == "shows":
        region, _, colours = arg.partition("=")
        if not seen:
            return False
        o = seen[-1]
        return any(colour_pixels(o["img"], o["boxes"][region], bytes.fromhex(c), q["colour_tol"]) >= q["colour_px"]
                   for c in colours.split("|"))
    if kind == "sends":
        where, _, payload = arg.partition("=")
        heard = q.get("wire")
        return bool(heard) and heard.heard(q["sent_from"], where, wire.payload_bytes(payload))
    if kind == "moves":
        return before["x"] >= 0 and any(x >= before["x"] + q["move_px"] for x in xs)
    if kind == "jumps":
        path = [before["x"]] + xs
        return any(a >= 0 and b >= a + q["move_px"] for a, b in zip(path, path[1:]))
    if kind == "stops":
        return held(seen, None, q)
    if kind == "returns":
        return held(seen, marks[arg]["x"], q)
    if kind == "back":
        peak = before["x"]
        for x in xs:
            if x <= peak - q["back_px"]:
                return True
            peak = max(peak, x)
        return False
    if kind == "near":
        return abs(before["x"] - marks[arg]["x"]) > q["near_px"] and any(
            0 <= o["x"] and abs(o["x"] - marks[arg]["x"]) <= q["near_px"] for o in seen)
    if kind in ("faster", "slower"):
        run = [o for o in seen if o["x"] >= 0]
        # A coarse playhead steps several pixels at once: a short run of looks has no rate.
        if len(run) < 3 or run[-1]["t"] - run[0]["t"] < q["still_s"]:
            return False
        ratio = (run[-1]["x"] - run[0]["x"]) / (run[-1]["t"] - run[0]["t"]) / q["rate"]
        return ratio >= q["rate_ratio"] if kind == "faster" else ratio <= 1 / q["rate_ratio"]
    if kind in ("changes", "restores"):
        region, _, mark = arg.partition("@")
        sigs = [o["sigs"].get(region) for o in seen]
        if len(sigs) < 2 or sigs[-1] != sigs[-2]:
            return False
        return sigs[-1] != before["sigs"].get(region) if kind == "changes" else sigs[-1] == marks[mark]["sigs"].get(region)
    if kind == "runs":
        return len({o["sigs"].get(arg) for o in seen}) >= q["looks"]
    if kind == "holds":
        return steady(seen, lambda o: o["sigs"].get(arg) == seen[-1]["sigs"].get(arg), q["window_s"])
    if kind == "sounds":
        return any(o.get("peak", 0) > wavcheck.SILENT for o in seen)
    if kind == "silent":
        return steady(seen, lambda o: o.get("peak", wavcheck.SILENT + 1) <= wavcheck.SILENT, q["window_s"])
    raise ValueError("unknown condition %r" % cond)


def watched_rate(seen):
    """px a second the playhead moved over the looks of a step (at least three
    that show it, going forward), or None."""
    run = [o for o in seen if o["x"] >= 0]
    if len(run) < 3 or run[-1]["t"] <= run[0]["t"] or run[-1]["x"] <= run[0]["x"]:
        return None
    return (run[-1]["x"] - run[0]["x"]) / (run[-1]["t"] - run[0]["t"])


def track(seen):
    """The playhead's path in a step's detail: its distinct positions in order."""
    out = []
    for o in seen:
        if not out or out[-1] != o["x"]:
            out.append(o["x"])
    return " ".join(map(str, out[-8:]))


def shown(seen, q):
    """The last look, with the playhead where it was last drawn when it blinks."""
    xs = [o["x"] for o in seen if o["x"] >= 0]
    return dict(seen[-1], x=xs[-1]) if q.get("blink") and xs else seen[-1]


def hold_window(q, rate):
    """How long a hold must last: still_s, and on a player judged by its
    playhead (rate, px a second) long enough to have moved move_px."""
    return max(q["still_s"], (q["tol_px"] + q["move_px"]) / rate) if rate else q["still_s"]


def play_rate(first, last, q):
    """px a second the playhead moved between two looks; 0 on a player judged
    by its counter."""
    return 0 if q.get("counter") else (last["x"] - first["x"]) / (last["t"] - first["t"])


def not_playing(q, o):
    """The detail of a run whose deck did not play before the first step."""
    return "the %s before the first step (x %s)" % (
        "counter did not run" if q.get("counter") else "playhead did not move", o["x"] if o else "none")


def wait_playing(look, q, now, nap):
    """Watch the screen until the playhead has gone move_px past the first look
    that shows it: (that look, the last one). (None, the last one) when it has
    not in within_s, times slow on a deck far below real time. A player with no
    playhead plays once its counter (the region q["counter"]) runs."""
    t0, first, seen = now(), None, []
    while True:
        o = look()
        if o and q.get("counter"):
            add_look(seen, o)
            if condition("runs:" + q["counter"], seen[0], seen, {}, q):
                return seen[0], o
        elif o and o["x"] >= 0:
            if first is None:
                first = o
            elif o["x"] >= first["x"] + q["move_px"] and o["t"] > first["t"]:
                return first, o
        if now() - t0 > q["within_s"] * q["slow"]:
            return None, o
        nap(q["poll_s"])


def run_functions(steps, look, act, knobs, now=time.time, nap=time.sleep, heard=None):
    """Run the steps on a loaded, playing deck: [{"step", "result", "s",
    "detail"}], result pass, FAIL or "not run". look() is the screen now
    (observe's dict) or None, act(step) works the step's control. The
    playhead's rate before the first step sets how long a hold must last, and
    is measured again over each step that is only watched. A PLAY/PAUSE press
    that has to stop the deck waits until the playhead moves. A step named in
    knobs["without"] is run without its control and passes when its
    conditions are never met: the control a step has to fail on. A "never"
    step's control is worked and its conditions still must not be met. act()
    may return why its control could not be worked, which fails the step."""
    q0 = dict(STEP_DEFAULTS, **{k: v for k, v in knobs.items() if k in STEP_DEFAULTS or k == "counter"})
    out = []
    t0 = now()
    first, o = wait_playing(look, q0, now, nap)
    if first is None:
        return [{"step": "playing", "result": "FAIL", "s": round(now() - t0, 1),
                 "detail": not_playing(q0, o)}] + [
            {"step": s["name"], "result": "not run", "s": 0, "detail": ""} for s in steps]
    rate = play_rate(first, o, q0)
    before, marks = o, {}
    for n, step in enumerate(steps):
        q = dict(q0, **{k: v for k, v in step.items() if k in STEP_DEFAULTS})
        q["rate"] = rate
        q["window_s"] = hold_window(q, rate)
        # A deck far below real time (no DSP module) needs longer to show anything.
        bound = max(q["within_s"] * q["slow"], 3 * q["window_s"])
        if n and "jog" in steps[n - 1] and hasattr(act, "settle"):
            # The turn ran on while the last step's condition was being met: the next step starts
            # from where the platter left the playhead, not from the look that met it.
            act.settle()
            o = look()
            if o:
                before = shown([before, o], q)
        if n and step.get("press") == "play_pause" and {"stops", "holds:%s" % q.get("counter")} & set(step["expect"]):
            # A deck that goes back to its track's start or to a cue reloads there and plays on by
            # itself: a press before it does so is lost, and the deck starts after it.
            t = now()
            playing, o = wait_playing(look, q, now, nap)
            if playing is None:
                out.append({"step": step["name"], "result": "FAIL", "s": round(now() - t, 1),
                            "detail": "the deck was not playing before the press (x %s)" % (o["x"] if o else "none")})
                out += [{"step": s["name"], "result": "not run", "s": 0, "detail": ""} for s in steps[n + 1:]]
                break
            before = o
        t = now()
        if heard:
            q["wire"], q["sent_from"] = heard, len(heard.packets)
        absent = step["name"] in knobs.get("without", ())
        broken = None if absent else act(step)
        seen = []
        while True:
            nap(q["poll_s"])
            o = look()
            if o:
                add_look(seen, o)
            met = bool(seen) and all(condition(c, before, seen, marks, q) for c in step["expect"])
            if met or broken or now() - t > bound:
                ok = not broken and met != (absent or q["never"])
                break
        out.append({"step": step["name"], "result": ("control" if absent else "pass") if ok else "FAIL",
                    "s": round(now() - t, 1),
                    "detail": broken or "x %s -> %s" % (before["x"], track(seen)),
                    "looks": [[round(o["t"] - t, 1), o["x"]] + sorted(o["sigs"].items())
                              for o in seen]})
        if not ok:
            out += [{"step": s["name"], "result": "not run", "s": 0, "detail": ""} for s in steps[n + 1:]]
            break
        if step.get("mark"):
            marks[step["mark"]] = shown(seen, q)
        before = shown([before] + seen, q)
        if rate and not any(k in step for k in ("press", "slide", "tap", "jog", "level", "stick", "load")):
            rate = watched_rate(seen) or rate
    return out


def _actions():
    """midi/cdj_actions.py, the one table of panel report bits."""
    midi = os.path.join(Layout().emu, "midi")
    if midi not in sys.path:
        sys.path.insert(0, midi)
    import cdj_actions
    return cdj_actions


KEY_BIT = re.compile(r"^0x([0-9a-fA-F]{1,2}):0x([0-9a-fA-F]{1,2})$")


def press_name(action, keys):
    """The cdj_actions name a step's "press" sends: the player's own report
    bit when its check.json "key_bits" gives one for the action ("0xOFF:0xMASK",
    where the player reports the key elsewhere than the NXS2), else the
    action itself."""
    bit = keys.get(action)
    if bit is None:
        return action
    m = KEY_BIT.match(bit)
    if not m:
        raise ValueError("key %s: %r is not 0xOFF:0xMASK" % (action, bit))
    return "key_0x%02x_0x%02x" % (int(m.group(1), 16), int(m.group(2), 16))


def live_mod(m, mod, port, log):
    """work(what) for a "memory" step: modtools/install_mod.py on the running deck
    over its USB port, `what` being "install" or "remove"; None, or the last
    line it said when it failed."""
    lay = Layout()

    def work(what):
        argv = [sys.executable, os.path.join(lay.emu, "modtools", "install_mod.py"), "--model", m.id, "--install", "memory",
                "--emulator", str(port), mod] + (["--remove"] if what == "remove" else [])
        t = time.time()
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        with open(log, "a", encoding="utf-8") as f:
            f.write("%s: code %d in %.1f s\n%s\n" % (what, r.returncode, time.time() - t, r.stdout))
        return (r.stdout.strip().splitlines() or ["install_mod said nothing"])[-1] if r.returncode else None
    return work


class Stick:
    """The stick of a deck with a QEMU monitor, pulled and put back, and the
    keys that load a track from it again. `do`(command) is one monitor
    command, `keys`(steps) presses load steps."""

    def __init__(self, m, img, do, keys):
        self.m, self.img, self.do, self.keys = m, img, do, keys
        self.times = 0

    def work(self, step):
        """None, or why the step could not be worked."""
        if "load" in step:
            self.keys(deck_steps(step["load"], self.m.load_steps))
            return None
        if step["stick"] == "out":
            said = self.do("device_del stick")
        else:
            self.times += 1
            drive = "stick%d" % self.times
            said = self.do("drive_add 0 if=none,id=%s,file=%s,format=raw,snapshot=on" % (drive, host.native(self.img)))
            if b"OK" in said:
                said = self.do("device_add usb-storage,id=stick,drive=%s,port=1" % drive)
        return said.decode("utf-8", "replace").strip()[-160:] if b"rror" in said or b"not found" in said else None


def actor(m, send, fn, touch=None, live=None, stick=None):
    """act(step) for run_functions: `send` takes one panel datagram. A step
    names one control: "press" an action (held hold_s; "a+b" holds a while b
    is pressed), "hold" an action down until a later step's "release" of it,
    for what a key does only while it is held, "slide" the tempo
    slider to a position 0..1 (the 16-bit word at report byte "slider" and
    its centre reference after it, as the app's WordSlider sends), or "tap"
    the touch screen at [x, y]; a step with none of them only waits. "press"
    and "tap" also take a list, worked in turn (a hot cue's record mode
    around its key). A press
    uses fn["key_bits"]'s bit for its action when the player has one there.
    A "jog" turns the platter at that many times nominal speed (negative:
    back) for jog_s seconds, from a thread, so the looks run through the turn;
    with "touch" a hand is on the platter's top meanwhile (VINYL scratches).
    A "needle" touches the needle search strip at that share of its length for
    hold_s seconds (report bytes 0x0C-0x0D of the panel frame). A "level"
    turns an analogue knob: [its report byte, 0-255], which it keeps.
    "stick" pulls the USB stick ("out") or puts it back ("in"), and "load"
    loads that row of its track list again (`stick`, a Stick).
    "memory" puts the mod into the running deck or takes it out (`live`, see
    live_mod).
    A Linux player's sender takes the step's "deck" (1 without it) after the
    datagram, its slider is its own "tempo" action, and `touch`(x, y, seconds)
    taps its screen."""
    A = _actions()
    platter, turning = [None], []

    def stop_turn():
        """End the turn the last jog step started, so two never run at once."""
        for thread, stop in turning:
            stop.set()
            thread.join()
        turning.clear()

    def act(step):
        stop_turn()
        out = (lambda datagram: send(datagram, step["deck"])) if "deck" in step else send
        hold = step.get("hold_s", fn.get("hold_s", STEP_DEFAULTS["hold_s"]))
        if "press" in step:
            presses = step["press"]
            for n, press in enumerate([presses] if isinstance(presses, str) else presses):
                if n:
                    time.sleep(KEY_GAP_S)
                keys = [A.resolve(press_name(x, fn.get("key_bits", {})), model=m.id) for x in press.split("+")]
                for a in keys:
                    out(a.hold_datagram())
                    time.sleep(hold)
                for a in reversed(keys):
                    out(a.release_datagram())
        elif "hold" in step or "release" in step:
            key = A.resolve(press_name(step.get("hold") or step["release"], fn.get("key_bits", {})), model=m.id)
            out(key.hold_datagram() if "hold" in step else key.release_datagram())
        elif "slide" in step and A.player_actions(m.id):
            out(A.resolve("tempo", model=m.id).at(step["slide"]))
        elif "slide" in step:
            off, word = fn["slider"], round(step["slide"] * 0xFFFF)
            for at, v in ((off + 2, 0x8000), (off, word)):
                send("0x%02x:%d:0:lvl" % (at, v >> 8))
                send("0x%02x:%d:0:lvl" % (at + 1, v & 0xFF))
        elif "tap" in step:
            points = step["tap"]
            for n, (x, y) in enumerate(points if isinstance(points[0], list) else [points]):
                if n:
                    time.sleep(hold + KEY_GAP_S)        # a tap is sent whole; wait for its release too
                if touch:
                    touch(x, y, hold)
                else:
                    send("%d:%d:%d:tap" % (x, y, hold * 1000))
        elif "needle" in step:
            position = round(step["needle"] * needle_end(m))
            send("0x0d:%d:0:lvl" % (position & 0xFF))
            send("0x0c:%d:0:lvl" % (NEEDLE_TOUCH | position >> 8))
            time.sleep(hold)
            for at in (0x0C, 0x0D):
                send("0x%02x:0:0:lvl" % at)
        elif "level" in step:
            off, value = step["level"]
            out("0x%02x:%d:0:lvl" % (int(off, 16), value))
        elif "jog" in step:
            seconds = step.get("jog_s", fn.get("jog_s", STEP_DEFAULTS["jog_s"]))
            if platter[0] is None:
                # one platter for the deck: its position counter goes on from where the last turn left it
                platter[0] = deck_platter(m, A)
            stop = threading.Event()
            thread = threading.Thread(target=turn_jog, daemon=True,
                                      args=(platter[0], send, step["jog"], seconds, stop, step.get("touch", False)))
            turning.append((thread, stop))
            thread.start()
        elif "stick" in step or "load" in step:
            return stick.work(step) if stick else "this player's stick cannot be pulled here"
        elif "memory" in step:
            return live(step["memory"])
        return None
    act.settle = stop_turn
    return act


def face_facts(m):
    """The player's face.json, {} when it has none."""
    path = os.path.join(units.folder(m.id), "face.json")
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def needle_end(m):
    """The position the needle search strip reports at its far end."""
    return face_facts(m).get("needle_report", {}).get("max", NEEDLE_MAX)


def deck_platter(m, A):
    """The platter a player's jog turns: its face's own counter where that says
    which report bytes it uses (face.json "jog"), else the model's action."""
    counter = face_facts(m).get("jog", {}).get("counter") or {}
    if "pos_off" in counter:
        return A.Platter(**counter)
    return A.resolve("jog", model=m.id).platter()


def turn_jog(platter, send, speed, seconds, stop=None, touch=False, now=time.monotonic, nap=time.sleep):
    """Turn a deck's platter for `seconds` at `speed` times its nominal speed,
    forward when positive and back when negative, the way the app's jog does:
    ticks at a steady 10 ms into the platter's own datagrams, then until it
    reads as stopped. `stop`, an Event, ends the turn early."""
    if touch:
        send(platter.touch_key.hold_datagram())
    t0 = last = now()
    carry = 0.0
    sign = 1 if speed >= 0 else -1
    while now() - t0 < seconds and not (stop and stop.is_set()):
        t = now()
        carry += abs(speed) * platter.nominal_tps * (t - last)
        last = t
        whole = int(carry)
        if whole:
            carry -= whole
            platter.tick(sign * whole, t)
        for datagram in platter.datagrams(t):
            send(datagram)
        nap(0.01)
    while True:
        nap(0.02)
        out = platter.datagrams(now())
        for datagram in out:
            send(datagram)
        if not platter.moving:
            break
    if touch:
        send(platter.touch_key.release_datagram())


def function_view(m, fn, wav=None):
    """The screen geometry the steps read: the player's screen map with the
    check's marker and regions over it, and the WAV the player's sound goes to."""
    view = screen.load(m.id)
    box = view.get("head") or view.get("wave")
    return {"head": tuple(box) if box else None, "lit": bool(view.get("lit")),
            "wav": wavcheck.Tail(wav) if wav else None,
            "marker": fn.get("marker") or view.get("marker") or 1, "marker_rgb": view.get("marker_rgb"),
            "regions": {k: tuple(b) for k, b in fn.get("regions", {}).items()}}


def panel_sender(name):
    """send(datagram) to a deck's panel key socket (a port or a name)."""
    sock = _scripts_panelsock()
    return lambda datagram: sock.send(name, datagram)


def _scripts_panelsock():
    lay = Layout()
    sys.path.insert(0, lay.run)
    try:
        import cdj_panelsock
    finally:
        sys.path.remove(lay.run)
    return cdj_panelsock


# The NXS2's browse starts on the stick's root menu with [ARTIST] under the
# cursor; [TRACK], two rows down, is every track sorted by title, the list
# the CDJ-2000NXS's MODEL_LOAD_STEPS open too. load_track.py's own default
# walk goes through [ARTIST] to one artist's only album instead, where every
# track number would load the same track.
def rig_walk(track):
    """The walk that loads row `track` of [TRACK]: down two rows, push, one
    turn of the rotary per row after the first, push to load."""
    return ",".join(["rot+1", "rot+1", "push"] + ["rot+1"] * (track - 1) + ["push"])


def deck_steps(track, steps):
    """MODEL_LOAD_STEPS without their closing wait, loading row `track`: one
    more cursor-down per row before the last ret (the load)."""
    steps = re.sub(r";\s*wait\s+[\d.]+\s*$", "", steps)
    parts = [p.strip() for p in steps.split(";")]
    loads = [i for i, p in enumerate(parts) if p.startswith("sendkey ret")]
    if not loads:
        # A deck driven by panel keys: its steps open the first track only.
        if track > 1:
            raise SystemExit("this deck's load steps are panel keys, which load only the first track")
        return "; ".join(parts)
    last = max(loads)
    return "; ".join(parts[:last] + ["sendkey down 400; wait 2"] * (track - 1) + parts[last:])


def rig_djlink(m):
    """DJLINK for a probe's rig run: off, unless the model's browse keys go to
    a tablet over Pro DJ Link (MODEL_TABLET_PEER), whose peer must hand the
    browsing back to the deck or nothing is ever loaded."""
    return "1" if m.tablet_peer else "0"


def app_after(facts, functions):
    """Whether the app steps run: the functions passed, or there were none
    (the first failing check ends the run)."""
    steps = facts.get("functions")
    if functions and not steps:
        return False
    return all(s["result"] == "pass" for s in steps or ())


def rig_capture(lay, m, img, deck, nframes, rundir, track=1, sound=False, functions=None, app=None):
    """The NXS2 through rig.sh: it boots, walks to the first track, loads it
    and films. With `sound` its audio goes to <rundir>/audio.wav instead of
    nowhere. With `functions` (the check's knobs and "steps") the film goes on
    after its nframes while the steps run on its frames, and ends when they
    are done. Returns (frames in film order, run facts, error lines)."""
    tag = deck[:-1]
    for stale in glob.glob(os.path.join(lay.tmp, deck)) + glob.glob(os.path.join(lay.tmp, "run-%s.txt" % deck)):
        shutil.rmtree(stale, ignore_errors=True) if os.path.isdir(stale) else os.remove(stale)
    env = dict(os.environ, CDJ_MODEL=m.id, GUI_DISPLAY="none", NDECKS="1", DJLINK=rig_djlink(m), NOSOUND="1",
               REPORTS="0", MOTION_MS="1000", MEDIA_MODE="img", MEDIA_IMG_SRC=host.native(img))
    wav = os.path.join(rundir, "audio.wav")
    if sound:
        env.update(NOSOUND="0", AUDIODEV="driver=wav,path=%s" % host.native(wav))
    env.setdefault("PRIO", "Normal")
    env["WALK"] = rig_walk(track)
    # Steps that read what the deck sends get a segment and a USB port of their own.
    heard = None
    if functions and any(c.startswith("sends:") for s in functions["steps"] for c in s["expect"]):
        heard = wire.Wire()
        env.update(heard.env())
    live = None
    if functions and any("memory" in s for s in functions["steps"]):
        port = host.pick_udp_port(random.randrange(45000, 46000))
        env["CDJ_USBF_HOST"] = str(port)
        live = live_mod(m, functions["mod"], port, os.path.join(rundir, "install-mod.log"))
    film_dir = os.path.join(lay.tmp, deck)
    film = lambda: sorted(glob.glob(os.path.join(film_dir, "z89-%s-b*-f*.ppm" % deck)), key=frame_index)
    budget = SLACK_S + nframes
    # The module the rig will load, by the rig's own lookup.
    from . import rig
    facts = {"dsp_module": bool(rig.jit_module(env, m))}
    extra = (functions_budget(functions) if functions else 0) + (app.budget() if app else 0)
    if functions or app:
        # The film's frames are the steps' screen; a stop file ends it.
        stop = os.path.join(rundir, "film-stop")
        chain.remove(stop)
        env["STOPFILE"] = host.native(stop)
        budget += extra
    if app:
        app.prepare(env)
    t0 = time.time()
    with open(os.path.join(rundir, "rig.log"), "wb") as log:
        p = chain.start_script("rig", [tag, nframes + extra], env, stdout=log)
        if functions:
            facts.update(rig_functions(m, deck, p, film, nframes, functions, t0, t0 + budget, facts, wav, heard, live))
        if app:
            try:
                facts.update(rig_app(m, deck, p, film, nframes, app, functions, facts, t0, t0 + budget, wav))
            finally:
                app.stop()
        if functions or app:
            open(stop, "a").close()
        timed_out = stop_after(p, t0, budget, tag)
    facts.update({"wall_s": round(time.time() - t0, 1), "timed_out": timed_out})
    txt = os.path.join(lay.tmp, "run-%s.txt" % deck)
    driver = open(txt, encoding="utf-8", errors="replace").read() if os.path.isfile(txt) else ""
    facts["title_bar_loaded"] = "VERDICT LOADED" in driver
    facts["from_snapshot"] = "started from the saved" in driver
    main_log = os.path.join(lay.tmp, "bridge-main-%s.log" % deck)
    errors = log_errors(main_log)
    for name in (txt, main_log):
        if os.path.isfile(name):
            shutil.copy(name, rundir)
    # The playhead is scored on the film up to the steps.
    frames = film()[:nframes + 1]
    return frames, facts, errors, lambda: shutil.rmtree(film_dir, ignore_errors=True)


def functions_budget(fn):
    """Seconds the film may run on for the steps: their bounds, the look before
    them, and room for a deck far below real time; the steps end it sooner."""
    each = fn.get("within_s", STEP_DEFAULTS["within_s"])
    return 2 * max(fn.get("slow", 1), 1) * (each + sum(s.get("within_s", each) + 2 for s in fn["steps"]))


def rig_functions(m, deck, p, film, nframes, fn, t0, deadline, facts, wav, heard=None, live=None):
    """The steps on a rig deck, once its film has its nframes: the screen is
    the film's newest frame, the controls go to the deck's panel key socket."""
    while len(film()) <= nframes and p.poll() is None and time.time() < deadline and not chain.stop_requested():
        time.sleep(0.5)
    if len(film()) <= nframes:
        return {}
    view = function_view(m, fn, wav)
    seen = set()

    def look():
        frames = film()
        if not frames or frames[-1] in seen:
            return None
        seen.add(frames[-1])
        return observe(frames[-1], view, os.path.getmtime(frames[-1]))
    t = time.time()
    knobs = fn if facts["dsp_module"] else dict(fn, slow=max(fn.get("slow", 1), SLOW_NO_MODULE))
    act = actor(m, panel_sender("/tmp/cdj-panel-keys-%s.sock" % deck), fn, live=live)
    steps = run_functions(fn["steps"], look, act, knobs, heard=heard)
    if heard:
        heard.close()
    return {"functions": steps, "functions_s": round(time.time() - t, 1), "sound_until_s": round(t - t0, 1)}


def rig_app(m, deck, p, film, nframes, app, functions, facts, t0, deadline, wav):
    """The app steps on a rig deck once its film has its nframes and the
    functions (if any) passed: the screen is the film's newest frame."""
    while len(film()) <= nframes and p.poll() is None and time.time() < deadline and not chain.stop_requested():
        time.sleep(0.5)
    if len(film()) <= nframes:
        return {}
    if not app_after(facts, functions):
        return {"app_note": "not run: a functions step failed"}
    view = function_view(m, app.spec, wav)
    seen = set()

    def look():
        frames = film()
        if not frames or frames[-1] in seen:
            return None
        seen.add(frames[-1])
        return observe(frames[-1], view, os.path.getmtime(frames[-1]))
    out = {} if "sound_until_s" in facts else {"sound_until_s": round(time.time() - t0, 1)}
    app.start(deck)
    out.update(app.steps(look, 1 if facts["dsp_module"] else SLOW_NO_MODULE))
    return out


def _scripts(lay):
    """scripts/run's monitor socket and key-step helpers (standard library)."""
    sys.path.insert(0, lay.run)
    try:
        import cdj_monsock
        import snapshot_deck
    finally:
        sys.path.remove(lay.run)
    return cdj_monsock, snapshot_deck


# Seconds a deck may take from its load keys to the player view.
LOAD_WAIT_S = 90

# A deck whose screen.json has a "ready" box is waited for as long as its
# screen keeps changing (its WAIT hourglass turns), up to READY_LIMIT times its
# MODEL_IDLE_S, the idle the same deck needs on an unloaded host: a starved
# host has held that screen for over ten times the idle. A screen that stays
# the same for READY_STILL times the idle is a deck that is not coming up.
READY_LIMIT = 30

# How long a start that saves its ready screen waits for the save before it
# presses the load keys.
SAVE_WAIT_S = 240
READY_STILL = 15


def player_view(path, model_id):
    """True when the frame at path shows the player view, told by the playhead
    marker column in the overview strip (in the playhead row under it, on a
    glass whose screen map has a "head"): the browse list and its NO DISC
    readout, and the browser's track preview, have none. Not by the waveform:
    a CDJ-2000NXS with no analysis file for the track plays it with an empty
    strip that it fills in only up to the playhead as it goes. A frame of
    another size than the screen map's is not the player's screen. Needs no
    PIL: QEMU's screendump is a binary PPM. A player without a strip (a
    sampler) shows it by its screen map's "loaded" box, drawn once a sample is
    assigned."""
    view = screen.load(model_id)
    img = read_ppm(path)
    if not img or not size_fits(img, view):
        return False
    if view.get("loaded"):
        return lit_pixels(img, view["loaded"]["box"], view.get("lit", False)) >= view["loaded"]["min"]
    lit = view.get("lit", False)
    if view.get("dark") and lit_pixels(img, view["dark"], lit):
        # A list whose divider or scroll bar runs down through the playhead row.
        return False
    best, _x = marker_column(img, view.get("head") or view["wave"], lit, view.get("marker_rgb"))
    return best >= view["marker"]


def deck_ready(path, model_id):
    """True when the frame at path shows the deck up and taking keys, told by
    screen.json's "ready" box: the power-on screen leaves it undrawn and the
    deck's idle screen draws at least "min" pixels in it. A key pressed
    before that is lost, and the deck then sits on its WAIT screen for good.
    False for a frame of another size than the screen map's, or when the map
    has no "ready"."""
    view = screen.load(model_id) or {}
    ready = view.get("ready")
    img = read_ppm(path)
    if not ready or not img or not size_fits(img, view):
        return False
    return lit_pixels(img, ready["box"], view.get("lit", False)) >= ready["min"]


def lit_pixels(img, box, lit=False):
    """How many pixels in box are drawn: on a lit glass a dot with a bright
    blue channel, else any pixel with a channel above 80."""
    w, _h, px = img
    x0, y0, x1, y1 = box
    n = 0
    for y in range(y0, y1):
        row = px[(y * w + x0) * 3:(y * w + x1) * 3]
        n += sum(1 for i in range(0, len(row), 3)
                 if (row[i + 2] > LIT if lit else max(row[i], row[i + 1], row[i + 2]) > 80))
    return n


def size_fits(img, view):
    """True when the frame (read_ppm's) has the screen map's size, or the map
    gives none."""
    size = (view or {}).get("size")
    return not size or tuple(img[:2]) == tuple(size)


def ppm_size(path):
    """(width, height) from a binary PPM's header, None when it is not one."""
    try:
        with open(path, "rb") as f:
            return ppm.size(f.read(64))
    except OSError:
        return None


def qemu_fate(q, log_path):
    """What became of a deck's QEMU, for a run that never showed a screen: it
    exited with a code (a negative one is the signal that killed it), or it
    still runs and answered no screendump; with the last line of its log."""
    code = q.poll()
    fate = "the QEMU still runs but gave no screendump" if code is None else "the QEMU exited with code %s" % code
    try:
        with open(log_path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 2000))
            lines = [l.strip() for l in f.read().decode("utf-8", "replace").splitlines() if l.strip()]
    except OSError:
        lines = []
    return fate + (": " + lines[-1][:160] if lines else " (its log is empty)")


def deck_capture(lay, m, img, deck, nframes, rundir, track=1, sound=False, functions=None, app=None):
    """A one-board deck (MODEL_LAUNCH=deck) booted cold on the stick: wait
    until its screen shows it ready (screen.json "ready"; MODEL_IDLE_S
    seconds when the map has none), press MODEL_LOAD_STEPS (without their
    closing wait), take a screendump every 2 s until the player view is up,
    then film nframes one a second. Its audio always goes to
    <rundir>/audio.wav. Returns (frames, run facts, error lines, cleanup)."""
    from . import deck as cdj_deck, vm
    monsock, steps = _scripts(lay)
    wav = os.path.join(rundir, "audio.wav")
    env = dict(os.environ, CDJ_MODEL=m.id, GUI_DISPLAY="none", CDJ_REPORT="1",
               MEDIA_IMG_SRC=host.native(img), AUDIODEV="driver=wav,path=%s" % host.native(wav))
    # The older decks' boards also write what their DSP sends the DAC, in the machine's own time.
    dsp_wav = os.path.join(rundir, "dsp.wav")
    env["CDJ_DSP_WAV"] = host.native(dsp_wav)
    # Its own panel key port: a deck another check started beside this one
    # holds the default, and would get this run's keys.
    env.setdefault("CDJ_PANEL_KEYSOCK", str(cdj_deck.free_udp_block(
        cdj_deck.PANEL_KEY_PORT - random.randrange(0, 1000, 8))))
    # Likewise its own MCU link ports, below the defaults.
    env.setdefault("CDJ_MCU_PORT", str(host.pick_tcp_port(vm.MCU_PORT - random.randrange(0, 1000, 64), keep=False)))
    # And its own serial log: the QEMU of the run before can still hold the
    # shared one for a moment after it quits, and this one then exits at once.
    serial = os.path.join(rundir, "serial.log")
    env["CDJ_SERIAL_LOG"] = serial
    if app:
        app.prepare(env)
    view = screen.load(m.id) or {}
    drawn = drawn_screen.DrawnScreen(lay, m, rundir) if view.get("panel") else None
    if drawn:
        drawn.prepare(env)
    argv, env = cdj_deck.command(lay, m, env)
    # The deck starts from its saved ready screen; the first run boots and saves it.
    reach = cdj_deck.plan_snapshot(lay, m, argv, env)
    size = view.get("size")
    if m.has_dsp_module and not env.get("C66X_JIT"):
        chain.err("[%s] no DSP module for the %s: it will run far below real time" % (deck, m.title))
    mon = os.path.join(lay.tmp, "cdj-probe-%s-mon.sock" % deck)
    argv += ["-monitor", monsock.spec(mon), "-msg", "timestamp=on"]
    keysock = int(env["CDJ_PANEL_KEYSOCK"])
    shots = os.path.join(rundir, "shots")
    os.makedirs(shots, exist_ok=True)
    facts = {"timed_out": False,
             "dsp_module": not m.has_dsp_module or bool(env.get("C66X_JIT"))}
    frames = []
    t0 = time.time()
    with open(os.path.join(rundir, "qemu.log"), "wb") as log:
        q = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, env=env)
    facts["from_snapshot"] = bool(env.get("SNAPSHOT")) and reach is None
    saver = None
    if reach:
        snapshot.claim(env["SNAPSHOT_ROOT"], m.id)
        with open(os.path.join(rundir, "save.log"), "wb") as log:
            saver = subprocess.Popen(reach, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, env=env)
    n = [0]

    def shot():
        path = os.path.join(shots, "s%04d.ppm" % n[0])
        for _ in range(8):
            try:
                if drawn:
                    drawn.dump(host.native(path))
                else:
                    monsock.command(mon, "screendump " + host.native(path))
            except OSError:
                time.sleep(1)
                continue
            if os.path.isfile(path) and os.path.getsize(path) > 1000:
                facts["screen_up"] = True
                if size and ppm_size(path) != tuple(size):
                    # Not the player's screen yet (a boot console of
                    # another size): neither a look nor a film frame.
                    facts["skipped_frames"] = facts.get("skipped_frames", 0) + 1
                    return None
                n[0] += 1
                return path
            time.sleep(1)
        return None

    try:
        if not monsock.wait_up(mon):
            facts["note"] = "the deck's monitor never came up"
            facts["no_screen"] = qemu_fate(q, os.path.join(rundir, "qemu.log"))
            return frames, facts, [], lambda: None
        idle = float(m.idle_s or 60)
        if view.get("ready"):
            # Keys go in as soon as the idle screen is up, not after a fixed
            # idle; MODEL_IDLE_S only sets how long a deck may take.
            t_up = last_change = time.time()
            ready = seen = None
            while (time.time() < t_up + idle * READY_LIMIT and time.time() < last_change + idle * READY_STILL
                   and q.poll() is None and not chain.stop_requested()):
                path = shot()
                if path:
                    if deck_ready(path, m.id):
                        ready = round(time.time() - t_up, 1)
                        break
                    with open(path, "rb") as f:
                        look = hashlib.md5(f.read()).digest()
                    if look != seen:
                        seen, last_change = look, time.time()
                time.sleep(1)
            facts["ready_s"] = ready
        else:
            chain.sleep(idle)
        if saver:
            # The keys wait for the save: a state saved after them would hold them half done.
            try:
                saver.wait(timeout=SAVE_WAIT_S)
            except subprocess.TimeoutExpired:
                facts["note"] = "the saved start was not written in %d s" % SAVE_WAIT_S
        # A key pressed before the deck takes keys is lost, and the deck then
        # sits on its empty "Not Loaded." view: press the steps once more.
        loaded = None
        for attempt in range(2):
            steps.run_steps(mon, deck_steps(track, m.load_steps), keysock)
            t_keys = time.time()
            while time.time() < t_keys + LOAD_WAIT_S and not chain.stop_requested():
                path = shot()
                if path and player_view(path, m.id):
                    loaded = path
                    break
                time.sleep(2)
            if loaded or chain.stop_requested():
                break
        facts["load_attempts"] = attempt + 1
        facts["load_s"] = round(time.time() - t_keys, 1) if loaded else None
        if loaded:
            frames.append(loaded)
            for _ in range(nframes):
                time.sleep(1)
                path = shot()
                if path:
                    frames.append(path)
        if loaded and functions:
            steps_view = function_view(m, functions, wav)

            def look():
                path = shot()
                return observe(path, steps_view, time.time()) if path else None
            t = time.time()
            facts["sound_until_s"] = round(t - t0, 1)
            facts["dsp_until_s"] = dsp_window(dsp_wav)
            knobs = dict(functions, slow=SLOW_NO_MODULE) if not facts["dsp_module"] else functions
            stick = Stick(m, img, lambda c: monsock.command(mon, c), lambda s: steps.run_steps(mon, s, keysock))
            facts["functions"] = run_functions(functions["steps"], look, actor(
                m, panel_sender(env["CDJ_PANEL_KEYSOCK"]), functions, stick=stick), knobs)
            facts["functions_s"] = round(time.time() - t, 1)
        if loaded and app and not app_after(facts, functions):
            facts["app_note"] = "not run: a functions step failed"
        elif loaded and app:
            app_view = function_view(m, app.spec, wav)

            def look():
                path = shot()
                return observe(path, app_view, time.time()) if path else None
            facts.setdefault("sound_until_s", round(time.time() - t0, 1))
            if "dsp_until_s" not in facts:
                facts["dsp_until_s"] = dsp_window(dsp_wav)
            app.start(deck, keysock)
            facts.update(app.steps(look, 1 if facts["dsp_module"] else SLOW_NO_MODULE))
    finally:
        if saver and saver.poll() is None:
            saver.terminate()
        if app:
            app.stop()
        if drawn:
            drawn.stop()
        if not facts.get("screen_up"):
            facts["no_screen"] = qemu_fate(q, os.path.join(rundir, "qemu.log"))
        try:
            monsock.command(mon, "quit")
            q.wait(60)
        except Exception:
            pass
        if q.poll() is None:
            q.kill()
    facts["wall_s"] = round(time.time() - t0, 1)
    errors = log_errors(serial)
    return frames, facts, errors, lambda: shutil.rmtree(shots, ignore_errors=True)


def qmp_screendump(port, path):
    """One screendump of a VM player's screen through its QMP port (TCP, on
    loopback). OSError when the player does not answer or refuses."""
    qmp = Qmp.tcp(port)
    try:
        qmp.sock.settimeout(30)
        qmp.call("screendump", filename=host.native(path))
    finally:
        qmp.close()


def qmp_quit(port):
    try:
        qmp = Qmp.tcp(port, 5)
        try:
            qmp.call("quit")
        finally:
            qmp.close()
    except OSError:
        pass


class VmPanel:
    """The controls of a Linux player's functions steps: the datagrams of its
    actions as lines on the panel port, on one connection (the guest lets go of
    held keys when it closes), and taps on the screen through QMP."""

    def __init__(self, m, env):
        self.size = [int(v) for v in m.screen.split("x")]
        self.qmp_port = int(env["CDJ_VM_QMP_PORT"])
        self.sock = socket.create_connection(("127.0.0.1", int(env["CDJ_VM_PANEL_PORT"])), 10)

    def send(self, datagram, deck=1):
        self.sock.sendall("".join("check%d %s\n" % (deck, d) for d in datagram.split("\n")).encode())

    def touch(self, x, y, seconds):
        qmp = Qmp.tcp(self.qmp_port)
        try:
            vm_snapshot.touch(qmp, self.size, x, y, True)
            time.sleep(seconds)
            vm_snapshot.touch(qmp, self.size, x, y, False)
        finally:
            qmp.close()

    def close(self):
        self.sock.close()


# A first start boots the player and saves the loaded point; a start from the
# saved point needs a fraction of that.
VM_FIRST_BOOT_S = 3600
VM_RESTORE_S = 600


def vm_capture(lay, m, img, deck, nframes, rundir, track=1, sound=False, functions=None):
    """A Linux player the way vm.start runs it, headless and from its saved
    'loaded' point: the first run boots, loads a track and saves the point,
    every later one restores it. Films nframes one every two seconds once
    the player view is up, then runs the functions steps, if any. The load
    steps wait for pixels of their own stick's screens: when one never shows
    (run["load_error"]) nothing is filmed, since what is on the screen then
    says nothing about the stick. An MCU whose program stopped is named in
    run["mcu_stopped"]: the stand-in answered for it. Returns
    (frames, run facts, error lines, cleanup)."""
    from . import conf, mods, vm
    values = conf.load(lay.conf, warn=chain.err) if os.path.isfile(lay.conf) else {}
    c = conf.with_start_defaults(values)
    env = dict(os.environ, GUI_DISPLAY="none", SNAPSHOT="loaded", MEDIA_IMG_SRC=host.native(img))
    for k in ("QEMU_BUILD", "CDJ_CABINET"):
        if c[k] and not env.get(k):
            env[k] = c[k]
    wav = os.path.join(rundir, "audio.wav")
    if sound:
        env["AUDIODEV"] = "wav,path=%s" % host.native(wav)
    else:
        env["NOSOUND"] = "1"
    mods.apply(mods.load(lay, m.id), c, env)
    facts = {"timed_out": False}
    # A saved start cannot hold the MCUs that read the deck's controls: the
    # stand-in answers for them, as start says when it drops SNAPSHOT.
    for _ in range(2):
        argv, env = vm.command(lay, m, env)
        links, mcus = vm.mcu_links(lay, m, argv[0], env)
        if all(row.display for row in vm.deck_mcus(m, mcus).values()):
            break
        env["CDJ_MCU"] = "0"
        facts["mcu"] = "stand-in"
    controls, panels = vm.deck_controls(m, mcus, env)
    argv += links + controls
    mcus += panels
    vm.prepare(lay, m, env)
    reach = vm.plan_snapshot(lay, m, argv, env)
    facts["from_snapshot"] = reach is None
    port = int(env["CDJ_VM_QMP_PORT"])
    shots = os.path.join(rundir, "shots")
    os.makedirs(shots, exist_ok=True)
    frames, n, t0 = [], [0], time.time()
    budget = VM_RESTORE_S if reach is None else VM_FIRST_BOOT_S

    def shot():
        path = os.path.join(shots, "s%04d.ppm" % n[0])
        try:
            qmp_screendump(port, path)
        except (OSError, ValueError) as e:
            facts["no_screen"] = "no screenshot through QMP port %d: %s" % (port, e)
            return None
        if os.path.isfile(path) and os.path.getsize(path) > 1000:
            n[0] += 1
            return path
        return None

    with open(os.path.join(rundir, "qemu.log"), "wb") as log:
        q = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    running = vm._start_mcus(lay, m, mcus, env)
    if reach:
        reach.start()
    t_view = None
    try:
        while time.time() < t0 + budget and q.poll() is None and not chain.stop_requested():
            time.sleep(3)
            if reach and not reach.done():
                continue
            if reach and reach.failed:
                # One last look, kept with the run's shots.
                facts["screen_up"] = bool(shot()) or facts.get("screen_up", False)
                break
            path = shot()
            if path and not frames and "screen_up" not in facts:
                facts["screen_up"] = True
            if path and player_view(path, m.id):
                frames.append(path)
                t_view = time.time()
                facts["sound_from_s"] = wavcheck.written_s(wav)
                break
        else:
            facts["timed_out"] = q.poll() is None and not chain.stop_requested()
        facts["load_s"] = round(t_view - t0, 1) if t_view else None
        if reach and reach.failed:
            facts["load_error"] = reach.failed
        while frames and len(frames) <= nframes and q.poll() is None:
            time.sleep(2)
            path = shot()
            if path:
                frames.append(path)
        if frames and functions and q.poll() is None:
            view = function_view(m, functions, wav)

            def look():
                path = shot()
                return observe(path, view, time.time()) if path else None
            t = time.time()
            facts["sound_until_s"] = wavcheck.written_s(wav)
            panel = VmPanel(m, env)
            try:
                facts["functions"] = run_functions(functions["steps"], look,
                                                   actor(m, panel.send, functions, panel.touch), functions)
            finally:
                panel.close()
            facts["functions_s"] = round(time.time() - t, 1)
    finally:
        # Looked at while the player still runs: its end stops them too.
        gone = vm.stopped_mcus(running) if q.poll() is None else []
        if gone:
            facts["mcu_stopped"] = "; ".join(message for _name, message in gone)
        qmp_quit(port)
        try:
            q.wait(60)
        except subprocess.TimeoutExpired:
            q.kill()
        for _name, proc, _log in running:
            proc.terminate()
        if reach:
            reach.clean()
        host.finish_wav(env.get("AUDIODEV"))
    facts.setdefault("screen_up", False)
    facts["wall_s"] = round(time.time() - t0, 1)
    errors = log_errors(os.path.join(lay.logs, m.id + ".log"))
    return frames, facts, errors, lambda: shutil.rmtree(shots, ignore_errors=True)


CAPTURE = {"rig": rig_capture, "deck": deck_capture, "vm": vm_capture}


def is_sampler(m):
    """True for a player that loads samples: its screen map tells a loaded
    one by its "loaded" box."""
    return bool((screen.load(m.id) or {}).get("loaded"))


def can_probe(m, samples=False):
    """(True, "") when the probe can boot, load and film player m, else
    (False, why in plain words). A sampler loads samples and not the stick's
    tracks, so only a caller that brings such a stick (samples) can use one."""
    if m.launch not in CAPTURE:
        return False, "the emulator starts the %s in a way the probe cannot drive yet" % m.title
    if m.launch == "rig" and not (screen.load(m.id) or {}).get("wave"):
        return False, "the probe cannot yet read the screen of the %s" % m.title
    if m.launch == "deck" and m.id not in screen.players("loaded_view"):
        return False, "the probe cannot yet tell when the %s has loaded a track" % m.title
    if m.launch == "vm":
        # It loads a track through the profile's steps, which only a saved
        # start runs, and it tells the player view by the screen map.
        if not (m.supports("snapshot") and m.idle_s and m.load_steps):
            return False, "the %s has no saved start to load a track with, so the probe cannot drive it yet" % m.title
        if is_sampler(m) and not samples:
            return False, "the %s plays samples, so the probe cannot load a track on it" % m.title
        if not (is_sampler(m) or (screen.load(m.id) or {}).get("wave")):
            return False, "the probe cannot yet tell when the %s has loaded a track" % m.title
    return True, ""


def banner_frames(rows):
    """How many of the scorer's rows show the red error banner. A track the
    player cannot play has a clock that stands still; under a running one, red
    across the banner's band is a bass-heavy track's colour overview."""
    return sum(int(r[5]) > 100 and r[4] == before[4] for before, r in zip(rows, rows[1:]))


def playhead_moves(rows):
    """True when the marker column of a deck's rows moves. A film starts at the
    player view, so that is the track playing, also where the scorer sees no
    blue in the strip: on an unanalysed track, or under a bass-heavy one's dark
    blue."""
    return len({r[3] for r in rows if len(r) == 5 and r[3] != "-1"}) > 1


def dsp_window(path):
    """Seconds of the DSP's own WAV to judge. Waits until it holds DSP_SOUND_S from the first sound on,
    as the deck may only just have started to sound. None on a deck that writes no such file."""
    deadline = time.time() + DSP_WAIT_S
    while True:
        sounded = wavcheck.sounded_s(path)
        if sounded is None or sounded >= DSP_SOUND_S or time.time() > deadline:
            return wavcheck.written_s(path)
        time.sleep(1)


def one_run(lay, m, img, tag, nframes, out, keep, track=1, sound=False, functions=None, app=None):
    """One boot, load and film. With `sound` the player's audio is written to
    a WAV and judged (wavcheck), the result in run["sound"]. With `functions`
    (a check's knobs and its "steps") the steps run after the film, in the
    same boot, their results in run["functions"]; a player whose capture does
    not run them has none. With `app` (an app_check.AppRun) the virtual deck
    app starts beside the deck once the functions passed and works its steps,
    their results in run["app"]."""
    deck = tag + "1"
    rundir = os.path.join(out, deck)
    os.makedirs(rundir, exist_ok=True)
    capture = CAPTURE[m.launch]
    if app is not None and m.launch in ("rig", "deck"):
        frames, facts, errors, cleanup = capture(lay, m, img, deck, nframes, rundir, track, sound, functions, app)
    else:
        frames, facts, errors, cleanup = capture(lay, m, img, deck, nframes, rundir, track, sound, functions)
    run = dict({"tag": deck}, **facts)
    run["frames"] = len(frames)
    run.setdefault("screen_up", bool(frames))
    wav = os.path.join(rundir, "audio.wav")
    if sound and os.path.isfile(wav):
        # Up to the steps: a deck paused on purpose is silent.
        run["sound"] = wavcheck.judge(wav, run.get("sound_until_s"), run.get("sound_from_s"))
        if not keep:
            os.remove(wav)
    dsp_wav = os.path.join(rundir, "dsp.wav")
    if sound and os.path.isfile(dsp_wav) and os.path.getsize(dsp_wav) > 44 and "sound" in run:
        run["sound"]["dsp"] = wavcheck.judge(dsp_wav, run.get("dsp_until_s"))
        if not keep:
            os.remove(dsp_wav)
    if not frames:
        if not keep:
            cleanup()
        run.update(loaded=False, played=None, verdict="NOFRAMES", errors=errors,
                   note=run.get("note") or "no film frames: the load never reached the player view, "
                   "so this run measures nothing")
        return run
    film = os.path.join(rundir, "frames")
    shutil.rmtree(film, ignore_errors=True)
    os.makedirs(film)
    for i, fr in enumerate(frames):
        shutil.copy(fr, os.path.join(film, "f%04d.ppm" % i))
    if not keep:
        cleanup()
    rows, verdict, fields, scored = score(lay, m.id, film, os.path.join(rundir, "crops"))
    with open(os.path.join(rundir, "score.txt"), "w") as f:
        f.write(scored)
    banner = banner_frames(rows) if m.id == cdj_model.DEFAULT else 0
    if banner:
        errors.append("error banner on the screen in %d of %d frames" % (banner, len(rows)))
    if verdict == "NOWAVE" and playhead_moves(rows):
        verdict = "MOTION"
    remain = {r[4] for r in rows}
    mapped = bool(fields.get("regions"))
    run.update(
        loaded=True,
        verdict=verdict,
        played=verdict == "MOTION",
        playhead_moved=verdict == "MOTION",
        wave_present=fields.get("wave_overview", "none") != "none" if mapped else any(int(r[2]) > 0 for r in rows),
        time_counted_down=len(remain) > 1,
        remain_distinct=len(remain),
        fields=fields,
        errors=errors,
    )
    if not keep:
        shutil.rmtree(film, ignore_errors=True)
    return run


AGREE = ("loaded", "played", "wave_present", "time_counted_down")


def summarise(runs):
    """One answer per question when the runs agree; 'disagree' when they do not,
    which says run it again, not that the answer is no."""
    s = {}
    scored = [r for r in runs if r.get("loaded")]
    for k in AGREE:
        vals = {r.get(k) for r in runs}
        s[k] = vals.pop() if len(vals) == 1 else "disagree"
    for k in ("wave_detail", "wave_overview", "wave_overview_fills_while_playing"):
        vals = {r["fields"].get(k) for r in scored if r.get("fields", {}).get("regions")}
        s[k] = (vals.pop() if len(vals) == 1 else "disagree") if vals else None
    s["wave_overview_fills"] = s.pop("wave_overview_fills_while_playing")
    for k in ("title", "key", "bpm"):
        got = [r["fields"].get(k) for r in scored if isinstance(r.get("fields", {}).get(k), dict)]
        if got:
            sigs = {g["sig"] for g in got}
            shown = {g["shown"] for g in got}
            s[k] = {"shown": shown.pop() if len(shown) == 1 else "disagree",
                    "sig": sigs.pop() if len(sigs) == 1 else "disagree",
                    "first_frame": [g.get("first_frame") for g in got],
                    "right_x": got[0]["right_x"], "crop": got[0].get("crop")}
    s["errors"] = sorted({e for r in runs for e in r.get("errors", [])})
    s["runs"] = len(runs)
    s["agree"] = all(s[k] != "disagree" for k in AGREE)
    s["fields_agree"] = all(s[k]["shown"] != "disagree" for k in ("title", "key", "bpm") if k in s)
    return s


def parse_tracks(spec):
    """'1', '1-4' or '1,3,5' -> [1], [1, 2, 3, 4], [1, 3, 5]."""
    out = []
    try:
        for part in spec.split(","):
            lo, _, hi = part.partition("-")
            out += range(int(lo), int(hi or lo) + 1)
    except ValueError:
        raise argparse.ArgumentTypeError("tracks are 1, 1-4 or 1,3,5, not %r" % spec)
    if not out or min(out) < 1:
        raise argparse.ArgumentTypeError("track numbers start at 1")
    return sorted(set(out))


def text_report(rep, track=None):
    s = track["summary"] if track else rep["summary"]
    runs = track["runs"] if track else rep["runs"]
    lines = ["%s  stick %s  track %s  %d run(s)%s" % (
        rep["model"], rep["stick"], track["track"] if track else 1, s["runs"], "" if s["agree"] else
                                             "  -- THE RUNS DISAGREE: run again before reading anything into it")]
    for k in AGREE:
        lines.append("  %-18s %s" % (k, s[k]))
    for k in ("wave_detail", "wave_overview", "wave_overview_fills"):
        lines.append("  %-18s %s" % (k, s[k] if s[k] is not None else "(no screen map for this player)"))
    for k in ("title", "key", "bpm"):
        if k in s:
            shown = {True: "shown", False: "NOT SHOWN"}.get(s[k]["shown"], "disagree")
            lines.append("  %-18s %-9s sig %s  first frame %s  ends x=%s  %s" % (
                k, shown, s[k]["sig"], s[k]["first_frame"], s[k]["right_x"], s[k]["crop"] or ""))
    for e in s["errors"]:
        lines.append("  error: %s" % e)
    for r in runs:
        lines.append("  run %-8s %-9s frames %-3s %5.0f s%s" % (r["tag"], r["verdict"], r["frames"], r["wall_s"],
                                                               "  TIMED OUT" if r["timed_out"] else ""))
    return "\n".join(lines)


def main(argv):
    ap = argparse.ArgumentParser(prog="probe.sh", description=__doc__.split("\n\n")[0])
    ap.add_argument("model")
    ap.add_argument("stick")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--frames", type=int, default=20)
    ap.add_argument("--tracks", type=parse_tracks, default=[1])
    ap.add_argument("--out")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--report", choices=("json", "text"), default="text")
    a = ap.parse_args(argv)
    try:
        m = cdj_model.load(a.model)
    except cdj_model.ModelError as e:
        raise SystemExit(str(e))
    ok, why = can_probe(m)
    if not ok:
        raise SystemExit(why)
    if m.launch == "vm" and a.tracks != [1]:
        raise SystemExit("the probe loads only the first track on the %s" % m.title)
    lay = Layout()
    out = os.path.abspath(a.out or "probe-%s-%s" % (m.id, time.strftime("%Y%m%d-%H%M%S")))
    os.makedirs(out, exist_ok=True)
    img = stick_image(a.stick, out, max(a.tracks))
    stem = run_stem("pb")
    tracks = []
    for track in a.tracks:
        runs = []
        for i in range(a.runs):
            tag = "%s%d%d" % (stem, track, i + 1)
            chain.err("[%s] track %d, run %d of %d: %s on %s" % (tag, track, i + 1, a.runs, m.id, a.stick))
            runs.append(one_run(lay, m, img, tag, a.frames, out, a.keep, track))
            if chain.stop_requested():
                break
        tracks.append({"track": track, "summary": summarise(runs), "runs": runs})
        if chain.stop_requested():
            break
    # summary and runs at the top are the first track's, as for a probe of one track
    rep = {"model": m.id, "stick": os.path.abspath(a.stick), "image": img, "frames": a.frames,
           "summary": tracks[0]["summary"], "runs": tracks[0]["runs"], "tracks": tracks}
    if partial_of(img):
        rep["partial"] = partial_of(img)
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump(rep, f, indent=1)
    print(json.dumps(rep, indent=1) if a.report == "json" else
          "\n".join(text_report(rep, t) for t in tracks))
    chain.err("report: %s" % os.path.join(out, "report.json"))
    if not all(t["summary"]["agree"] for t in tracks):
        return 3
    return 0

