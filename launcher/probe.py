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
                  1,3; each track is its own --runs boots. The report keeps
                  one entry per track in "tracks"; "summary" and "runs" are
                  the first track's
    --out DIR     where the report, the per-run logs and the field crops go
                  (default ./probe-<model>-<time>)
    --keep        keep each run's frames in DIR
    --report json|text   what goes to stdout (default text); DIR/report.json
                  is always written

A folder is turned into a FAT16 image first (scripts/media/make_usb_image.py,
which needs pyfatfs). The probe never touches the stick itself: the run boots
on a snapshot copy of the image.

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
import json
import os
import random
import re
import shutil
import socket
import string
import subprocess
import sys
import time

from . import chain, host, screen, wavcheck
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


def stick_image(stick, out):
    """The image to boot: the stick itself, or one built from a folder."""
    if os.path.isfile(stick):
        return os.path.abspath(stick)
    if not os.path.isdir(stick):
        raise SystemExit("no stick image or folder at %s" % stick)
    img = os.path.join(out, "stick.img")
    tool = os.path.join(Layout().scripts, "media", "make_usb_image.py")
    chain.err("building a FAT16 image of %s" % stick)
    r = subprocess.run(host.python_argv() + [tool, stick, img])
    if r.returncode or not os.path.isfile(img):
        raise SystemExit("could not build an image of %s (make_usb_image.py needs pyfatfs)" % stick)
    return img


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
    last = max(i for i, p in enumerate(parts) if p.startswith("sendkey ret"))
    return "; ".join(parts[:last] + ["sendkey down 400; wait 2"] * (track - 1) + parts[last:])


def rig_capture(lay, m, img, deck, nframes, rundir, track=1, sound=False):
    """The NXS2 through rig.sh: it boots, walks to the first track, loads it
    and films. With `sound` its audio goes to <rundir>/audio.wav instead of
    nowhere. Returns (frames in film order, run facts, error lines)."""
    tag = deck[:-1]
    for stale in glob.glob(os.path.join(lay.tmp, deck)) + glob.glob(os.path.join(lay.tmp, "run-%s.txt" % deck)):
        shutil.rmtree(stale, ignore_errors=True) if os.path.isdir(stale) else os.remove(stale)
    env = dict(os.environ, CDJ_MODEL=m.id, GUI_DISPLAY="none", NDECKS="1", DJLINK="0", NOSOUND="1",
               REPORTS="0", MOTION_MS="1000", MEDIA_MODE="img", MEDIA_IMG_SRC=host.native(img))
    if sound:
        env.update(NOSOUND="0", AUDIODEV="driver=wav,path=%s" % host.native(os.path.join(rundir, "audio.wav")))
    env.setdefault("PRIO", "Normal")
    env["WALK"] = rig_walk(track)
    t0 = time.time()
    with open(os.path.join(rundir, "rig.log"), "wb") as log:
        p = chain.start_script("rig", [tag, nframes], env, stdout=log)
        timed_out = stop_after(p, t0, SLACK_S + nframes, tag)
    facts = {"wall_s": round(time.time() - t0, 1), "timed_out": timed_out}
    txt = os.path.join(lay.tmp, "run-%s.txt" % deck)
    driver = open(txt, encoding="utf-8", errors="replace").read() if os.path.isfile(txt) else ""
    facts["title_bar_loaded"] = "VERDICT LOADED" in driver
    main_log = os.path.join(lay.tmp, "bridge-main-%s.log" % deck)
    errors = log_errors(main_log)
    for name in (txt, main_log):
        if os.path.isfile(name):
            shutil.copy(name, rundir)
    frames = sorted(glob.glob(os.path.join(lay.tmp, deck, "z89-%s-b*-f*.ppm" % deck)), key=frame_index)
    return frames, facts, errors, lambda: shutil.rmtree(os.path.join(lay.tmp, deck), ignore_errors=True)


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


def player_view(path, model_id):
    """True when the frame at path shows the player view, told by the playhead
    marker column in the overview strip: the browse list and its NO DISC
    readout, and the browser's track preview, have none. Not by the waveform:
    a CDJ-2000NXS with no analysis file for the track plays it with an empty
    strip that it fills in only up to the playhead as it goes. Needs no PIL:
    QEMU's screendump is a binary PPM."""
    view = screen.load(model_id)
    box, marker = view["wave"], view["marker"]
    with open(path, "rb") as f:
        data = f.read()
    parts = data.split(maxsplit=4)
    if len(parts) < 5 or parts[0] != b"P6":
        return False
    w = int(parts[1])
    px = parts[4]
    x0, y0, x1, y1 = box
    head = 0
    for x in range(x0, x1):
        col = 0
        for y in range(y0, y1):
            i = (y * w + x) * 3
            r, g, b = px[i], px[i + 1], px[i + 2]
            # white while playing, red while paused (score_playhead.py marker_x)
            if r > 200 and (min(r, g, b) > 200 or max(g, b) < 80):
                col += 1
        head = max(head, col)
    return head >= marker


def deck_capture(lay, m, img, deck, nframes, rundir, track=1, sound=False):
    """A one-board deck (MODEL_LAUNCH=deck) booted cold on the stick: wait
    MODEL_IDLE_S, press MODEL_LOAD_STEPS (without their closing wait), take a
    screendump every 2 s until the player view is up, then film nframes one a
    second. Its audio always goes to <rundir>/audio.wav. Returns (frames,
    run facts, error lines, cleanup)."""
    from . import deck as cdj_deck
    monsock, steps = _scripts(lay)
    env = dict(os.environ, CDJ_MODEL=m.id, GUI_DISPLAY="none", CDJ_REPORT="1", SNAPSHOT="",
               MEDIA_IMG_SRC=host.native(img),
               AUDIODEV="driver=wav,path=%s" % host.native(os.path.join(rundir, "audio.wav")))
    argv, env = cdj_deck.command(lay, m, env)
    if m.has_dsp_module and not env.get("C66X_JIT"):
        chain.err("[%s] no DSP module for the %s: it will run far below real time" % (deck, m.title))
    mon = os.path.join(lay.tmp, "cdj-probe-%s-mon.sock" % deck)
    argv += ["-monitor", monsock.spec(mon), "-msg", "timestamp=on"]
    keysock = int(env["CDJ_PANEL_KEYSOCK"])
    shots = os.path.join(rundir, "shots")
    os.makedirs(shots, exist_ok=True)
    facts = {"timed_out": False}
    frames = []
    t0 = time.time()
    with open(os.path.join(rundir, "qemu.log"), "wb") as log:
        q = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, env=env)
    n = [0]

    def shot():
        path = os.path.join(shots, "s%04d.ppm" % n[0])
        for _ in range(8):
            try:
                monsock.command(mon, "screendump " + host.native(path))
            except OSError:
                time.sleep(1)
                continue
            if os.path.isfile(path) and os.path.getsize(path) > 1000:
                n[0] += 1
                return path
            time.sleep(1)
        return None

    try:
        if not monsock.wait_up(mon):
            facts["note"] = "the deck's monitor never came up"
            return frames, facts, [], lambda: None
        chain.sleep(float(m.idle_s or 60))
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
    finally:
        try:
            monsock.command(mon, "quit")
            q.wait(60)
        except Exception:
            pass
        if q.poll() is None:
            q.kill()
    facts["wall_s"] = round(time.time() - t0, 1)
    serial = os.path.join(lay.logs, cdj_deck.deck_tag(m, 1) + ".log")
    errors = log_errors(serial)
    if os.path.isfile(serial):
        shutil.copy(serial, os.path.join(rundir, "serial.log"))
    return frames, facts, errors, lambda: shutil.rmtree(shots, ignore_errors=True)


def qmp_screendump(port, path):
    """One screendump of a VM player's screen through its QMP port (TCP, on
    loopback). OSError when the player does not answer or refuses."""
    with socket.create_connection(("127.0.0.1", port), 10) as s:
        s.settimeout(30)
        io = s.makefile("rw")
        io.readline()
        for cmd in ({"execute": "qmp_capabilities"},
                    {"execute": "screendump", "arguments": {"filename": host.native(path)}}):
            io.write(json.dumps(cmd) + "\n")
            io.flush()
            while True:
                reply = json.loads(io.readline() or '{"error": {"desc": "closed"}}')
                if "return" in reply:
                    break
                if "error" in reply:
                    raise OSError(reply["error"].get("desc", "QMP error"))


def qmp_quit(port):
    try:
        with socket.create_connection(("127.0.0.1", port), 5) as s:
            io = s.makefile("rw")
            io.readline()
            for cmd in ("qmp_capabilities", "quit"):
                io.write(json.dumps({"execute": cmd}) + "\n")
                io.flush()
                io.readline()
    except OSError:
        pass


# A first start boots the player and saves the loaded point; a start from the
# saved point needs a fraction of that.
VM_FIRST_BOOT_S = 3600
VM_RESTORE_S = 600


def vm_capture(lay, m, img, deck, nframes, rundir, track=1, sound=False):
    """A Linux player the way vm.start runs it, headless and from its saved
    'loaded' point: the first run boots, loads a track and saves the point,
    every later one restores it. Films nframes one every two seconds once
    the player view is up. Returns (frames, run facts, error lines, cleanup)."""
    from . import conf, mods, vm
    values = conf.load(lay.conf, warn=chain.err) if os.path.isfile(lay.conf) else {}
    c = conf.with_start_defaults(values)
    env = dict(os.environ, GUI_DISPLAY="none", SNAPSHOT="loaded", MEDIA_IMG_SRC=host.native(img))
    for k in ("QEMU_BUILD", "CDJ_CABINET"):
        if c[k] and not env.get(k):
            env[k] = c[k]
    if sound:
        env["AUDIODEV"] = "driver=wav,path=%s" % host.native(os.path.join(rundir, "audio.wav"))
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
    controls, panels = vm.deck_controls(m, mcus)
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
        except (OSError, ValueError):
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
            path = shot()
            if path and not frames and "screen_up" not in facts:
                facts["screen_up"] = True
            if path and player_view(path, m.id):
                frames.append(path)
                t_view = time.time()
                break
        else:
            facts["timed_out"] = q.poll() is None and not chain.stop_requested()
        facts["load_s"] = round(t_view - t0, 1) if t_view else None
        while frames and len(frames) <= nframes and q.poll() is None:
            time.sleep(2)
            path = shot()
            if path:
                frames.append(path)
    finally:
        qmp_quit(port)
        try:
            q.wait(60)
        except subprocess.TimeoutExpired:
            q.kill()
        for _name, proc, _log in running:
            proc.terminate()
        if reach:
            reach.clean()
    facts.setdefault("screen_up", False)
    facts["wall_s"] = round(time.time() - t0, 1)
    errors = log_errors(os.path.join(lay.logs, m.id + ".log"))
    return frames, facts, errors, lambda: shutil.rmtree(shots, ignore_errors=True)


CAPTURE = {"rig": rig_capture, "deck": deck_capture, "vm": vm_capture}


def can_probe(m):
    """(True, "") when the probe can boot, load and film player m, else
    (False, why in plain words)."""
    if m.launch not in CAPTURE:
        return False, "the emulator starts the %s in a way the probe cannot drive yet" % m.title
    if m.launch == "deck" and m.id not in screen.players("loaded_view"):
        return False, "the probe cannot yet tell when the %s has loaded a track" % m.title
    if m.launch == "vm":
        # It loads a track through the profile's steps, which only a saved
        # start runs, and it tells the player view by the screen map.
        if not (m.supports("snapshot") and m.idle_s and m.load_steps):
            return False, "the %s has no saved start to load a track with, so the probe cannot drive it yet" % m.title
        if not (screen.load(m.id) or {}).get("wave"):
            return False, "the probe cannot yet tell when the %s has loaded a track" % m.title
    return True, ""


def one_run(lay, m, img, tag, nframes, out, keep, track=1, sound=False):
    """One boot, load and film. With `sound` the player's audio is written to
    a WAV and judged (wavcheck), the result in run["sound"]."""
    deck = tag + "1"
    rundir = os.path.join(out, deck)
    os.makedirs(rundir, exist_ok=True)
    frames, facts, errors, cleanup = CAPTURE[m.launch](lay, m, img, deck, nframes, rundir, track, sound)
    run = dict({"tag": deck}, **facts)
    run["frames"] = len(frames)
    run.setdefault("screen_up", bool(frames))
    wav = os.path.join(rundir, "audio.wav")
    if sound and os.path.isfile(wav):
        run["sound"] = wavcheck.judge(wav)
        if not keep:
            os.remove(wav)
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
    banner = [int(r[5]) for r in rows if len(r) > 5] if m.id == cdj_model.DEFAULT else []
    if any(b > 100 for b in banner):
        errors.append("error banner on the screen in %d of %d frames" % (sum(b > 100 for b in banner), len(banner)))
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
    lay = Layout()
    out = os.path.abspath(a.out or "probe-%s-%s" % (m.id, time.strftime("%Y%m%d-%H%M%S")))
    os.makedirs(out, exist_ok=True)
    img = stick_image(a.stick, out)
    stem = "pb" + "".join(random.choice(string.ascii_lowercase) for _ in range(3))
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
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump(rep, f, indent=1)
    print(json.dumps(rep, indent=1) if a.report == "json" else
          "\n".join(text_report(rep, t) for t in tracks))
    chain.err("report: %s" % os.path.join(out, "report.json"))
    if not all(t["summary"]["agree"] for t in tracks):
        return 3
    return 0

