# SPDX-License-Identifier: GPL-2.0-or-later
"""Check every player the way a user starts it, one after the other, and
write what each one did to a folder: a JSON file and a short table.

  usage: bash scripts/dev/test/release_check.sh [options]
    --stick PATH     the stick image or folder holding the tracks to load
                     (default: the one setup made)
    --only a,b       these players only (default: every listed player)
    --checks a,b     these checks only: start load playhead sound app
    --out DIR        where result.json, result.txt and each run's logs go
                     (default ./release-check-<commit>-<time>)
    --frames N       film frames after the load, over the player's check.json
    --jobs N         players side by side (default 1)
    --keep           keep each run's film frames in DIR
    --strict         a player that cannot be checked here (no firmware, no
                     build) fails the run instead of being skipped
    --allow-others   start although other QEMUs are running
    --watch REMOTE   poll REMOTE's tags (git ls-remote) and check the
                     checkout whenever a new one appears; --every S (default
                     600), --pattern GLOB (default 'v*')

What is checked, per player, in one start (probe.py's run) and one more
start for the app:

  start     the player's screen came up
  load      a track was loaded and its player view is up
  playhead  the minimap playhead moved (score_playhead.py's MOTION)
  sound     the audio written to a WAV has sound: its level and its speed,
            the share of the time after the first sound that carries sound
  app       the virtual deck app opens its window (hidden: SDL's dummy
            video driver) and gets every screen of the player

A player the probe cannot drive yet shows "n/a" for the checks it cannot
make. players/<id>/check.json says what applies to a player; see
check_spec(). A Linux player that has a saved start boots once, saves its
loaded point on that run, and the app start restores it.

Needs each player's own firmware, installed by setup, so it runs on the
machine that has it. Exit 0 when no check failed.
"""

import argparse
import concurrent.futures
import datetime
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

from . import chain, host, probe, screen, setup
from . import model as cdj_model
from .layout import Layout

CHECKS = ("start", "load", "playhead", "sound", "app")

# players/<id>/check.json overrides these, key by key.
DEFAULT_SPEC = {
    "checks": list(CHECKS),
    # The row of the title-sorted track list to load.
    "track": 1,
    # Film frames after the load, one every one to two seconds.
    "frames": 12,
    # The level (RMS of the 16-bit samples) and speed the WAV needs.
    "min_rms": 300,
    "min_speed": 0.6,
    # The app: seconds the window must stay up with its screens connected, and
    # seconds to wait for the screens (a first start boots the player).
    "app_alive_s": 30,
    "app_within_s": 900,
}


def check_spec(model_id):
    """The defaults with players/<id>/check.json over them. The file is
    plain JSON with any of DEFAULT_SPEC's keys; "checks" names the checks
    that apply to the player."""
    spec = dict(DEFAULT_SPEC)
    path = os.path.join(screen.PLAYERS, model_id, "check.json")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            given = json.load(f)
        unknown = set(given) - set(DEFAULT_SPEC)
        if unknown:
            raise ValueError("%s: unknown key %s (known: %s)" % (path, ", ".join(sorted(unknown)), ", ".join(DEFAULT_SPEC)))
        bad = set(given.get("checks", ())) - set(CHECKS)
        if bad:
            raise ValueError("%s: unknown check %s (known: %s)" % (path, ", ".join(sorted(bad)), ", ".join(CHECKS)))
        spec.update(given)
    return spec


# The firmware's own log lines say what failed; only the code in them goes
# into a result, so a published table carries none of its text.
ERROR_CODE = re.compile(r"ErrEnd|E-8\d{3}|CANNOT PLAY")


def error_codes(lines):
    """The distinct error codes in the firmware's error log lines, in order."""
    found = []
    for line in lines:
        m = ERROR_CODE.search(line)
        if m and m.group() not in found:
            found.append(m.group())
    return found


def judge(run, spec):
    """{check: (result, detail)} of one probe run, result being pass, FAIL or
    n/a. Pure: the run is probe.one_run's dict."""
    cells = {}
    loaded = bool(run.get("loaded"))
    cells["start"] = ("pass", "") if run.get("screen_up") else ("FAIL", "no screen")
    errors = error_codes(run.get("errors") or [])
    if not loaded:
        cells["load"] = ("FAIL", run.get("note") or "the player view never came up")
    elif errors:
        cells["load"] = ("FAIL", "the firmware logged " + ", ".join(errors))
    else:
        cells["load"] = ("pass", "%.0f s" % run["load_s"] if run.get("load_s") else "")
    if not loaded:
        cells["playhead"] = ("FAIL", "not loaded")
    else:
        cells["playhead"] = (("pass" if run.get("played") else "FAIL"), run.get("verdict", ""))
    heard = run.get("sound")
    if heard is None:
        cells["sound"] = ("FAIL", "no WAV written")
    elif "error" in heard:
        cells["sound"] = ("FAIL", heard["error"])
    elif heard["rms"] >= spec["min_rms"] and heard["speed"] >= spec["min_speed"]:
        cells["sound"] = ("pass", "rms %.0f, speed %.2f" % (heard["rms"], heard["speed"]))
    else:
        cells["sound"] = ("FAIL", "rms %.0f (needs %g), speed %.2f (needs %g)" % (
            heard["rms"], spec["min_rms"], heard["speed"], spec["min_speed"]))
    return cells


def running_qemus():
    """Names of the QEMU processes running on this host."""
    try:
        if host.is_windows():
            out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
            names = [line.split('","')[0].strip('"') for line in out.splitlines()]
        else:
            names = subprocess.run(["ps", "-eo", "comm"], capture_output=True, text=True).stdout.split()
    except OSError:
        return []
    return sorted(n for n in names if n.lower().startswith("qemu-system"))


def host_load():
    """The host's load as the table shows it: on Windows the processor's busy
    share (Python there reads a load average of 0), elsewhere the load average."""
    if host.is_windows():
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-CimInstance Win32_Processor | Measure-Object LoadPercentage -Average).Average"],
                capture_output=True, text=True, timeout=30).stdout.strip()
            return "%s%%" % out if out else "?"
        except (OSError, subprocess.SubprocessError):
            return "?"
    avg = chain.loadavg()
    return avg.split()[0] if avg else "?"


def tree_commit(lay):
    try:
        r = subprocess.run(["git", "-C", lay.root, "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
        return r.stdout.strip()
    except OSError:
        return ""


def kill_tree(p):
    """End a process and what it started: a start that is stopped by
    killing only its launcher leaves the player's QEMU running."""
    if p.poll() is not None:
        return
    if host.is_windows():
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except OSError:
            p.terminate()
    try:
        p.wait(30)
    except subprocess.TimeoutExpired:
        p.kill()


def app_check(lay, m, img, spec, rundir):
    """Start the player with --app the way a user does, under SDL's dummy
    video driver, and require every screen of the player connected in the
    app's log and the window still up spec["app_alive_s"] seconds later.
    Returns (result, detail)."""
    app_log = os.path.join(rundir, "app.log")
    env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy", NOSOUND="1",
               CDJ_APP_LOG=host.native(app_log), CDJ_DECKS="1")
    if m.supports("stick_image"):
        env["MEDIA_IMG_SRC"] = host.native(img)
    if m.supports("snapshot") and m.launch in ("vm", "deck"):
        env["SNAPSHOT"] = "loaded"
    argv = chain.launcher_argv() + ["start", "--app", "--model", m.id]
    t0 = time.time()
    with open(os.path.join(rundir, "app-start.log"), "wb") as log:
        p = subprocess.Popen(argv, env=chain.launcher_env(env), stdin=subprocess.DEVNULL, stdout=log,
                             stderr=subprocess.STDOUT, start_new_session=not host.is_windows())
    try:
        while time.time() < t0 + spec["app_within_s"] and p.poll() is None and not chain.stop_requested():
            time.sleep(3)
            if "screen connected" in _read(app_log):
                break
        else:
            return "FAIL", ("the start ended with code %s" % p.returncode if p.poll() is not None
                            else "no screen connected in %d s" % spec["app_within_s"])
        connected = time.time() - t0
        time.sleep(spec["app_alive_s"])
        text = _read(app_log)
        if p.poll() is not None:
            return "FAIL", "the app ended with code %s after its screen connected" % p.returncode
        if "Traceback" in text:
            return "FAIL", "the app logged a traceback"
        return "pass", "screen connected after %.0f s, window up %g s later" % (connected, spec["app_alive_s"])
    finally:
        # A rig start stops its decks in order when its stop file appears.
        stop = os.path.join(lay.tmp, "cdj-stop-%d" % p.pid)
        if m.is_rig and p.poll() is None:
            open(stop, "a").close()
            try:
                p.wait(120)
            except subprocess.TimeoutExpired:
                pass
        kill_tree(p)
        chain.remove(stop)


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def check_player(lay, m, img, out, wanted, keep, tag, frames=0):
    """One player's row: the probe's run for start, load, playhead and sound,
    then the app. `wanted` is the set of checks asked for."""
    spec = check_spec(m.id)
    if frames:
        spec["frames"] = frames
    mine = [c for c in CHECKS if c in spec["checks"] and c in wanted]
    row = {"player": m.id, "title": m.title, "firmware": m.fw_version, "launch": m.launch,
           "cells": {}, "fault": "", "load_before": host_load()}
    gaps = setup.gaps(lay, m, setup.start_env(_conf_values(lay)))
    gaps.pop("stick", None)
    if gaps:
        row["result"] = "skip"
        row["fault"] = "not set up: " + "; ".join("%s %s" % (part, ", ".join(os.path.basename(p) for p in paths))
                                                  for part, paths in gaps.items())
        return row
    t0 = time.time()
    rundir = os.path.join(out, m.id)
    os.makedirs(rundir, exist_ok=True)
    probed = [c for c in mine if c != "app"]
    ok, why = probe.can_probe(m)
    if probed and ok:
        run = probe.one_run(lay, m, img, tag, spec["frames"], rundir, keep, spec["track"], sound=True)
        run_cells = judge(run, spec)
        row["cells"].update({c: run_cells[c] for c in probed})
        row["wall_s"] = run.get("wall_s")
        row["from_snapshot"] = run.get("from_snapshot")
        row["sound"] = run.get("sound")
        row["errors"] = error_codes(run.get("errors", []))
    else:
        row["cells"].update({c: ("n/a", why) for c in probed})
    if "app" in mine:
        if m.supports("app") and (m.app_face or m.is_rig):
            row["cells"]["app"] = app_check(lay, m, img, spec, rundir)
        else:
            row["cells"]["app"] = ("n/a", "no virtual deck app face for the %s yet" % m.title)
    failed = [c for c, (r, _d) in row["cells"].items() if r == "FAIL"]
    row["result"] = "FAIL" if failed else "pass" if any(r == "pass" for r, _d in row["cells"].values()) else "n/a"
    row["fault"] = "; ".join("%s: %s" % (c, row["cells"][c][1]) for c in failed if row["cells"][c][1])
    row["load_after"] = host_load()
    row["seconds"] = round(time.time() - t0)
    return row


def _conf_values(lay):
    from . import conf
    return conf.load(lay.conf, warn=chain.err) if os.path.isfile(lay.conf) else {}


def table(commit, rows):
    """The short text table: commit, player, start, load, playhead,
    sound/speed, app, host load, fault."""
    head = ("commit", "player", "start", "load", "playhead", "sound/speed", "app", "host load", "fault")
    lines = []
    for r in rows:
        cells = r["cells"]

        def cell(name):
            return cells[name][0] if name in cells else "-"
        heard = r.get("sound")
        sound = cell("sound")
        if heard and "rms" in heard:
            sound += " %.2f" % heard["speed"]
        if r["result"] == "skip":
            lines.append((commit, r["player"], "skip", "", "", "", "", r["load_before"], r["fault"]))
        else:
            lines.append((commit, r["player"], cell("start"), cell("load"), cell("playhead"), sound, cell("app"),
                          "%s>%s" % (r["load_before"], r.get("load_after", "?")), r["fault"]))
    widths = [max(len(str(x[i])) for x in [head] + lines) for i in range(len(head) - 1)]
    fmt = lambda row: "  ".join(str(v).ljust(w) for v, w in zip(row, widths)) + "  " + str(row[-1])
    return "\n".join([fmt(head)] + [fmt(x) for x in lines])


def players(only):
    ids = cdj_model.list_models()
    out = [i for i in ids if cdj_model.load(i).listed and (not only or i in only)]
    unknown = set(only) - set(ids)
    if unknown:
        raise SystemExit("unknown player(s): %s" % ", ".join(sorted(unknown)))
    return out


def run_all(lay, ids, img, out, wanted, keep, jobs, strict, frames=0):
    commit = tree_commit(lay)
    stem = "rc" + time.strftime("%H%M")
    rows = []
    lock = threading.Lock()

    def one(i, model_id):
        m = cdj_model.load(model_id)
        chain.err("[release-check] %s (%d of %d)" % (m.id, i + 1, len(ids)))
        try:
            row = check_player(lay, m, img, out, wanted, keep, "%s%02d" % (stem, i), frames)
        except Exception as e:     # one player's failure must not hide the others
            row = {"player": m.id, "title": m.title, "cells": {}, "result": "FAIL",
                   "fault": "%s: %s" % (type(e).__name__, e), "load_before": "?"}
        with lock:
            rows.append(row)
        return row

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        list(pool.map(lambda a: one(*a), enumerate(ids)))
    rows.sort(key=lambda r: ids.index(r["player"]))
    result = {"commit": commit, "when": datetime.datetime.now().isoformat(timespec="seconds"),
              "host": {"system": sys.platform, "load": host_load()}, "rows": rows}
    with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    text = table(commit, rows)
    with open(os.path.join(out, "result.txt"), "w", encoding="utf-8") as f:
        f.write(text + "\n")
    print(text)
    bad = [r for r in rows if r["result"] == "FAIL" or (strict and r["result"] == "skip")]
    return 1 if bad else 0


def tags(remote, pattern):
    """{tag: commit} of the remote's tags, from git ls-remote (peeled where the tag is annotated)."""
    r = subprocess.run(["git", "ls-remote", "--tags", remote, pattern, pattern + "^{}"],
                       capture_output=True, text=True)
    found = {}
    for line in r.stdout.splitlines():
        sha, _, ref = line.partition("\t")
        name = ref[len("refs/tags/"):]
        found[name[:-3] if name.endswith("^{}") else name] = sha if name.endswith("^{}") or name not in found else found[name]
    return found


def watch(lay, args, run):
    """Run `run(tag_info)` once for each tag that appears after this started.
    Only asks the remote for its tags: nothing connects in."""
    seen = set(tags(args.watch, args.pattern))
    chain.err("[release-check] watching %s for tags matching %s (%d already there)" % (args.watch, args.pattern, len(seen)))
    while not chain.stop_requested():
        time.sleep(args.every)
        now = tags(args.watch, args.pattern)
        for tag in sorted(set(now) - seen):
            seen.add(tag)
            chain.err("[release-check] new tag %s at %s" % (tag, now[tag][:8]))
            run({"tag": tag, "tag_commit": now[tag]})
    return 0


def main(argv):
    ap = argparse.ArgumentParser(prog="release_check", description=__doc__.split("\n\n")[0])
    ap.add_argument("--stick")
    ap.add_argument("--only", default="")
    ap.add_argument("--checks", default=",".join(CHECKS))
    ap.add_argument("--out")
    ap.add_argument("--frames", type=int, default=0)
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--allow-others", action="store_true")
    ap.add_argument("--watch", metavar="REMOTE")
    ap.add_argument("--every", type=int, default=600)
    ap.add_argument("--pattern", default="v*")
    a = ap.parse_args(argv)
    wanted = {c for c in a.checks.split(",") if c}
    if wanted - set(CHECKS):
        raise SystemExit("unknown check(s): %s (known: %s)" % (", ".join(sorted(wanted - set(CHECKS))), ", ".join(CHECKS)))
    lay = Layout()
    ids = players({p for p in a.only.split(",") if p})
    others = running_qemus()
    if others and not a.allow_others:
        raise SystemExit("QEMU is already running here (%s): a check started beside it would measure the host's "
                         "load, and could stop someone's run. Stop it, or pass --allow-others." % ", ".join(sorted(set(others))))
    stick = a.stick or lay.usb_image

    def once(info=None):
        out = os.path.abspath(a.out or "release-check-%s-%s" % (tree_commit(lay) or "tree", time.strftime("%Y%m%d-%H%M%S")))
        if info and a.out:
            out = os.path.join(out, info["tag"])
        os.makedirs(out, exist_ok=True)
        scratch = os.path.join(out, "stick")
        os.makedirs(scratch, exist_ok=True)
        try:
            img = probe.stick_image(stick, scratch)
            rc = run_all(lay, ids, img, out, wanted, a.keep, a.jobs, a.strict, a.frames)
        finally:
            # The image built from a folder is this run's own; setup's image is not copied.
            shutil.rmtree(scratch, ignore_errors=True)
        if info:
            with open(os.path.join(out, "tag.json"), "w", encoding="utf-8") as f:
                json.dump(dict(info, checkout=tree_commit(lay)), f)
        chain.err("[release-check] results in %s" % out)
        return rc

    if a.watch:
        return watch(lay, a, once)
    return once()

