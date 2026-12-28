# SPDX-License-Identifier: GPL-2.0-or-later
"""Check every player the way a user starts it, one after the other, and
write what each one did to a folder: a JSON file and a short table.

  usage: bash scripts/dev/test/release_check.sh [options]
    --stick PATH     the stick image or folder holding the tracks to load
                     (default: the one setup made); a sampler always gets
                     the check's own stick with a tone (sample_stick.py)
    --only a,b       these players only (default: every listed player)
    --checks a,b     these checks only: start load playhead sound functions app
    --out DIR        where result.json, result.txt and each run's logs go
                     (default ./release-check-<commit>-<time>)
    --frames N       film frames after the load, over the player's check.json
    --jobs N         players side by side (default 1)
    --keep           keep each run's film frames in DIR (a run that did not
                     start or load leaves a few of its screens there anyway,
                     and one with a failed step its last, in
                     <run>/failed-screens)
    --strict         a player that cannot be checked here (no firmware, no
                     build) or has no check to make (every one n/a) fails the
                     run instead of being skipped
    --allow-others   start although other QEMUs are running
    --mod NAME       check the player with that mod switched on, on the
                     mod's own steps (mods/NAME/check.json, see mod_regress)
    --without A,B    run these function or app steps (by name) without their
                     control: each passes only when its conditions are never
                     met, the control a step has to fail on
    --mod-off        with --mod: the same steps on the stock player (the mod's
                     knobs at their off value), the control a step has to fail on
    --install memory with --mod: put the mod into the running player's memory
                     over its USB port instead of patching its firmware, on
                     the mod's "memory" steps, then start the player once
                     more on its "restarted" steps
    --cache          run MAIN under the model of its CPU's caches
                     (scripts/cache/) and fail where the real chip would have
                     read other bytes than the emulator; several times slower
    --watch REMOTE   poll REMOTE's tags (git ls-remote) and check the
                     checkout whenever a new one appears; --every S (default
                     600), --pattern GLOB (default 'v*')

What is checked, per player, in one start (probe.py's run):

  start     the player's screen came up
  load      a track was loaded and its player view is up
  playhead  the minimap playhead moved (score_playhead.py's MOTION)
  sound     the audio written to a WAV has sound: its level and its speed,
            the share of the time after the first sound that carries sound
            (up to the functions, which pause the deck on purpose)
  functions in the same boot, after the playhead's film: the player's own
            controls, pressed in the order its check.json lists them, each
            judged on the screen or on the sound (see probe.run_functions)
  app       in the same boot, after the functions: the virtual deck app
            (SDL's dummy video driver) beside the deck, its face worked by
            the clicks, drags and keys of the player's check.json "app"
            list, each judged on the deck's screen and on what the app
            draws (see app_check); a player with no such list gets one more
            start, with the app, that must show every screen of the player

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
import glob
import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback

from . import app_check as cdj_app_check
from . import cache_check, chain, host, mod_regress, mods, probe, sample_stick, screen, setup, units
from . import model as cdj_model
from .layout import Layout

CHECKS = ("start", "load", "playhead", "sound", "functions", "app")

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
    # The functions: "steps" in order, each {"name", a control ("press" an
    # action of midi/cdj_actions.py or a list of them, "hold" one down until a later step's "release", "slide" the tempo
    # slider 0..1, "tap" [x, y] or a list of those, "jog" the platter at that many times nominal speed, negative
    # back, for jog_s seconds, with "touch" a hand on its top, "needle" the needle search strip at 0..1,
    # "level" an analogue knob as [its report byte "0xOFF", 0-255],
    # "stick" the USB stick pulled ("out") or put back ("in"), "load" that row of its track list loaded again)
    # or none (the step waits for its conditions), "expect"
    # [conditions of probe.condition], optionally "deck" (a Linux player's 2,
    # whose key it is) and "mark"
    # (save the look it passed on under that name) and its own step knobs}.
    "steps": [],
    # The regions of the screen the conditions name, [x0, y0, x1, y1].
    "regions": {},
    # On a player without a playhead, or with one too coarse to time a step by: the region of the
    # counter that runs while it plays.
    "counter": "",
    # Playhead pixels a strip column needs (0: the screen map's "marker").
    "marker": 0,
    # The report byte of the tempo slider's 16-bit position word.
    "slider": 4,
    # false: the hosted check (CI) leaves the player out; it is checked here
    # only when named with --only.
    "ci": True,
    # The player's own report bits for actions it reports elsewhere than the
    # NXS2 does, {action: "0xOFF:0xMASK"}: only bits measured on the player.
    "key_bits": {},
    # The app steps, worked through the virtual deck app's face in the same
    # boot after the functions: each {"name", a control ("click" a key of the
    # face by its name, "key" a keyboard key by pygame's name, "slide" the
    # face's tempo slider 0..1) or none, "expect" [conditions of
    # probe.condition, or "lit:<key>" / "dark:<key>": the key drawn lit or
    # unlit on the face], optionally "mark" and its own step knobs}. See
    # app_check. Empty: the app check only starts the app and waits for its
    # screen, in a start of its own.
    "app": [],
}
# The step knobs (probe.STEP_DEFAULTS) may be given for every step.
DEFAULT_SPEC.update(probe.STEP_DEFAULTS)


# The screens kept of a run that did not start or load, spread over it.
FAILED_SCREENS = 6

# The steps --without leaves their control out of.
WITHOUT = ()


def check_spec(model_id):
    """The defaults with players/<id>/check.json over them. The file is
    plain JSON with any of DEFAULT_SPEC's keys; "checks" names the checks
    that apply to the player."""
    spec = dict(DEFAULT_SPEC)
    path = os.path.join(units.folder(model_id), "check.json")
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
    check_steps(path, spec)
    cdj_app_check.check_app_steps(path, spec)
    names = {s["name"] for s in spec["steps"] + spec["app"]}
    if set(WITHOUT) - names:
        raise ValueError("--without: no step %s in %s" % (", ".join(sorted(set(WITHOUT) - names)), path))
    spec["without"] = list(WITHOUT)
    return spec


# What a step works of the deck, one at most (probe.actor).
CONTROLS = ("press", "slide", "tap", "jog", "needle", "hold", "release", "level", "stick", "load")


def check_steps(path, spec):
    """ValueError naming the first step that cannot be run as written."""
    for action, bit in spec["key_bits"].items():
        if not probe.KEY_BIT.match(str(bit)):
            raise ValueError("%s: key %s: %r is not 0xOFF:0xMASK" % (path, action, bit))
    if spec["counter"] and spec["counter"] not in spec["regions"]:
        raise ValueError("%s: counter: no region %s" % (path, spec["counter"]))
    marks = set()
    for i, step in enumerate(spec["steps"]):
        where = "%s: step %d (%s)" % (path, i + 1, step.get("name", "no name"))
        controls = [k for k in CONTROLS if k in step]
        if step.get("memory", "install") not in ("install", "remove") or ("memory" in step and controls):
            raise ValueError("%s: \"memory\" is install or remove, and the step's only control" % where)
        unknown = (set(step) - {"name", "touch", "memory", "deck", "expect", "mark"} - set(CONTROLS)
                   - set(probe.STEP_DEFAULTS))
        if "name" not in step or len(controls) > 1 or not step.get("expect") or unknown:
            raise ValueError("%s: needs a name, at most one of %s and an expect list%s" % (
                where, "/".join(CONTROLS), "; unknown key %s" % ", ".join(sorted(unknown)) if unknown else ""))
        for cond in step["expect"]:
            kind, _, arg = cond.partition(":")
            region, _, mark = arg.partition("@")
            if kind not in probe.CONDITIONS:
                raise ValueError("%s: unknown condition %s" % (where, cond))
            if kind in ("changes", "restores", "runs", "holds") and region not in spec["regions"]:
                raise ValueError("%s: no region %s" % (where, region))
            needed = arg if kind in ("returns", "near") else mark if kind == "restores" else None
            if needed is not None and needed not in marks:
                raise ValueError("%s: no earlier step marks %s" % (where, needed or "?"))
        if step.get("mark"):
            marks.add(step["mark"])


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
    cells["start"] = ("pass", "") if run.get("screen_up") else (
        "FAIL", "no screen" + (": " + run["no_screen"] if run.get("no_screen") else ""))
    if run.get("mcu_stopped"):
        cells["start"] = ("FAIL", run["mcu_stopped"])
    errors = error_codes(run.get("errors") or [])
    if not loaded:
        cells["load"] = ("FAIL", run.get("load_error") or run.get("note") or "the player view never came up")
    elif run.get("load_error"):
        cells["load"] = ("FAIL", run["load_error"])
    elif errors:
        cells["load"] = ("FAIL", "the firmware logged " + ", ".join(errors))
    else:
        cells["load"] = ("pass", "%.0f s" % run["load_s"] if run.get("load_s") else "")
    if not loaded and run.get("load_error"):
        # The probe films nothing after a load step that missed.
        cells["playhead"] = ("not run", "the load step missed")
    elif not loaded:
        cells["playhead"] = ("FAIL", "not loaded")
    else:
        cells["playhead"] = (("pass" if run.get("played") else "FAIL"), run.get("verdict", ""))
    heard = run.get("sound")
    if heard is None:
        cells["sound"] = ("FAIL", "no WAV written")
    elif "error" in heard:
        cells["sound"] = ("FAIL", heard["error"])
    elif heard["rms"] >= spec["min_rms"] and run.get("dsp_module") is False:
        # Without its DSP module the DSP runs far below real time on any host,
        # so the speed says nothing about the package: only the level counts.
        cells["sound"] = ("pass", "rms %.0f, speed %.2f (no DSP module, not judged)" % (
            heard["rms"], heard["speed"]))
    elif heard["rms"] >= spec["min_rms"] and heard["speed"] >= spec["min_speed"]:
        cells["sound"] = ("pass", "rms %.0f, speed %.2f" % (heard["rms"], heard["speed"]))
    else:
        cells["sound"] = ("FAIL", "rms %.0f (needs %g), speed %.2f (needs %g)" % (
            heard["rms"], spec["min_rms"], heard["speed"], spec["min_speed"]))
    dsp = (heard or {}).get("dsp")
    if dsp and "error" not in dsp:
        # What the DSP sent the DAC, in the machine's own time: its level and how much of it, from the
        # first sound on, is not silence. The host's speed does not reach it, so it is held to both
        # bounds where the host's WAV cannot be held to a speed.
        result, detail = cells["sound"]
        if dsp["rms"] < spec["min_rms"] or dsp["speed"] < spec["min_speed"]:
            result = "FAIL"
        cells["sound"] = (result, "%s; DSP output rms %.0f, unbroken %.2f" % (detail, dsp["rms"], dsp["speed"]))
    cells["functions"] = judge_functions(run, spec)
    return cells


def judge_functions(run, spec):
    """(result, detail) of the steps: pass when every step passed, FAIL
    naming the first that did not, n/a when the run could not make them,
    not run after a load step that missed."""
    steps = run.get("functions")
    if not spec["steps"]:
        return "n/a", "no steps listed for this player"
    if not run.get("loaded"):
        return ("not run", "the load step missed") if run.get("load_error") else ("FAIL", "not loaded")
    if steps is None:
        return "n/a", "the probe cannot run the steps on this player yet"
    failed = [s for s in steps if s["result"] == "FAIL"]
    if failed:
        s = failed[0]
        return "FAIL", "%s after %g s (%s)" % (s["step"], s["s"], s["detail"])
    if len(steps) < len(spec["steps"]):
        return "FAIL", "%d of %d steps ran" % (len(steps), len(spec["steps"]))
    left_out = sum(s["result"] == "control" for s in steps)
    return "pass", "%d steps in %.0f s%s" % (len(steps), sum(s["s"] for s in steps),
                                              ", %d without their control" % left_out if left_out else "")


def tidy_run(lay, rundir, deck, failed, keep):
    """After a probe run told to keep its files: when it did not start or
    load (a check in `failed`), copy FAILED_SCREENS of its screens (the first,
    the last and evenly between) to <rundir>/<deck>/failed-screens, and the
    last one when a step failed; then, without `keep`, remove what the probe
    itself would have removed."""
    run = os.path.join(rundir, deck)
    film = os.path.join(lay.tmp, deck)     # the rig's screens; a board's are in shots
    whole = {"start", "load"} & set(failed)
    if whole or {"functions", "app"} & set(failed):
        screens = sorted(glob.glob(os.path.join(run, "shots", "*.ppm")) or glob.glob(os.path.join(film, "*.ppm")),
                         key=os.path.getmtime)
        picked = sorted({round(i * (len(screens) - 1) / (FAILED_SCREENS - 1))
                         for i in range(FAILED_SCREENS)}) if screens else []
        picked = picked if whole else picked[-1:]
        if picked:
            os.makedirs(os.path.join(run, "failed-screens"), exist_ok=True)
        for i in picked:
            shutil.copy(screens[i], os.path.join(run, "failed-screens"))
    if not keep:
        for d in (os.path.join(run, "shots"), os.path.join(run, "frames"), film):
            shutil.rmtree(d, ignore_errors=True)
        chain.remove(os.path.join(run, "audio.wav"))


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
    """The checkout's short commit; where there is no git (a CI step has
    GITHUB_SHA) the environment's."""
    try:
        r = subprocess.run(["git", "-C", lay.root, "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
        if r.stdout.strip():
            return r.stdout.strip()
    except OSError:
        pass
    return os.environ.get("GITHUB_SHA", "")[:8]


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
    # STALE_CHECK=0: the check runs the binaries that are there. A start whose
    # source changed since the build would otherwise run build.sh on a build
    # tree other runs share, from whatever the checkout holds.
    env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy", NOSOUND="1",
               CDJ_APP_LOG=host.native(app_log), CDJ_DECKS="1", STALE_CHECK="0")
    stale = stale_builds(lay, m, env)
    if stale and os.environ.get("RELEASE_CHECK_STALE") != "run":
        return "n/a", ("the build is older than its source (%s): not checked on it; build, or set "
                       "RELEASE_CHECK_STALE=run to check the existing binaries" % ", ".join(
                           os.path.basename(p.rstrip("/")) for p in stale[:3]))
    if not m.is_rig:
        # Its own panel key and state ports: a deck of another check holds the defaults.
        from . import deck as cdj_deck
        base = cdj_deck.free_udp_block(cdj_deck.PANEL_KEY_PORT - random.randrange(0, 1000, 8))
        env.setdefault("CDJ_PANEL_KEYSOCK", str(base))
        env.setdefault("CDJ_PANEL_STATESOCK", str(cdj_deck.free_udp_block(
            cdj_deck.PANEL_STATE_PORT - random.randrange(0, 1000, 8))))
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
            if "screen connected" in host.read_text(app_log):
                break
        else:
            return "FAIL", ("the start ended with code %s" % p.returncode if p.poll() is not None
                            else "no screen connected in %d s" % spec["app_within_s"])
        connected = time.time() - t0
        time.sleep(spec["app_alive_s"])
        text = host.read_text(app_log)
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


def stale_builds(lay, m, env):
    """The build trees and a Linux player's guest pieces older than their
    source; empty in a package."""
    from . import start
    return sum(start.stale_builds(lay, m, env).values(), [])


def ci_players(only=()):
    """The players the hosted check runs: the profile has an update URL and no
    key, the probe can drive it, it has a screen map and its check.json does
    not say "ci": false (a new player is checked once it has all of those)."""
    out = []
    for i in cdj_model.list_models():
        m = cdj_model.load(i)
        if (m.upd_url and m.key != "byok" and probe.can_probe(m)[0] and screen.load(i)
                and check_spec(i)["ci"] and (not only or i in only)):
            out.append(i)
    return out


def mod_spec(lay, mod, model_id, arm="on"):
    """(spec, why): the player's spec for a run with `mod` (arm: see
    check_player), or None and why the mod is not checked on that player."""
    check = mod_regress.mod_check(lay, mod)
    if model_id not in check["players"]:
        return None, "%s is not checked on this player (mods/%s/check.json)" % (mod.key, mod.key)
    entry = check["players"][model_id]
    if arm in mod_regress.MEMORY_ARMS and arm not in entry:
        return None, "no \"%s\" steps for this player (mods/%s/check.json)" % (arm, mod.key)
    spec = mod_regress.spec_for(check_spec(model_id), entry, arm)
    spec["mod"] = mod.key
    check_steps("mods/%s/check.json (%s)" % (mod.key, model_id), spec)
    return spec, ""


def check_player(lay, m, img, out, wanted, keep, tag, frames=0, mod=None, arm="on", cache=False):
    """One player's row: the probe's run for start, load, playhead and sound,
    then the app. `wanted` is the set of checks asked for. With `mod` (a
    mods.Mod) the run has the mod's knobs on (arm "off": off) and the mod's steps; the
    arms "memory" and "restarted" have them off, and the steps of that name.
    With `cache` MAIN runs under the model of its caches, a check of its own."""
    if mod:
        spec, why = mod_spec(lay, mod, m.id, arm)
        if spec is None:
            return {"player": m.id, "title": m.title, "cells": {}, "result": "skip", "fault": why, "load_before": "?"}
        # The probe's runs start from this process's environment.
        os.environ.update(mod_regress.knobs_on({}, mod, arm))
    else:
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
    cache_report = os.path.join(rundir, tag + "-cache.txt")
    if cache:
        why = cache_check.unavailable(lay, m)
        if why:
            return dict(row, result="skip", fault=why)
        spec = cache_check.slow(spec)
        os.environ.update(cache_check.knobs(lay, m, cache_report))
    probed = [c for c in mine if c != "app"]
    ok, why = probe.can_probe(m, samples=True)
    if ok and probe.is_sampler(m):
        img = sample_stick.image(lay)
    # The app steps run in the probe's boot, beside the deck it loaded.
    app_run = None
    if "app" in mine and ok and m.supports("app") and cdj_app_check.same_boot(m, spec):
        python = app_python(lay)
        if python is None:
            row["cells"]["app"] = ("FAIL", "no Python with pygame and Pillow for the app")
        else:
            app_run = cdj_app_check.AppRun(lay, m, spec, os.path.join(rundir, tag + "1"), python)
    if (probed or app_run) and ok:
        functions = spec if "functions" in mine and spec["steps"] else None
        run = probe.one_run(lay, m, img, tag, spec["frames"], rundir, True, spec["track"], sound=True,
                            functions=functions, app=app_run)
        run_cells = judge(run, spec)
        judged = dict(run_cells, app=cdj_app_check.judge(run, spec)) if app_run else run_cells
        tidy_run(lay, rundir, run["tag"], [c for c, cell in judged.items() if cell[0] == "FAIL"], keep)
        row["cells"].update({c: run_cells[c] for c in probed})
        row["wall_s"] = run.get("wall_s")
        row["from_snapshot"] = run.get("from_snapshot")
        row["ready_s"] = run.get("ready_s")
        row["sound"] = run.get("sound")
        row["errors"] = error_codes(run.get("errors", []))
        if mod:
            row["mod"] = mod.key
            row["arm"] = arm
            left_out = mod_regress.patch_failures(rundir)
            if left_out:
                row["cells"]["mod"] = ("FAIL", "; ".join(left_out))
        if cache:
            row["cells"]["cache"] = cache_check.judge(cache_report)
        row["functions"] = run.get("functions")
        row["functions_s"] = run.get("functions_s")
        if app_run:
            row["cells"]["app"] = cdj_app_check.judge(run, spec)
            row["app"] = run.get("app")
            row["app_s"] = run.get("app_s")
            row["app_start_s"] = run.get("app_start_s")
    else:
        row["cells"].update({c: ("n/a", why) for c in probed})
    if "app" in mine and "app" not in row["cells"]:
        if not spec.get("app"):
            # A window that only comes up proves little for a whole second
            # boot: the app is checked where check.json lists its face steps.
            row["cells"]["app"] = ("n/a", "no app steps in check.json for the %s yet" % m.title)
        elif m.supports("app") and (m.app_face or m.is_rig):
            row["cells"]["app"] = app_check(lay, m, img, spec, rundir)
        else:
            row["cells"]["app"] = ("n/a", "no virtual deck app face for the %s yet" % m.title)
    failed = [c for c, (r, _d) in row["cells"].items() if r == "FAIL"]
    row["result"] = "FAIL" if failed else "pass" if any(r == "pass" for r, _d in row["cells"].values()) else "n/a"
    row["fault"] = "; ".join("%s: %s" % (c, row["cells"][c][1]) for c in failed if row["cells"][c][1])
    row["load_after"] = host_load()
    row["seconds"] = round(time.time() - t0)
    return row


def app_python(lay):
    """The Python the app runs on (start's choice), None when it lacks pygame."""
    from . import start
    return start._app_python(lay, {"CDJ_APP_PYTHON": _conf_values(lay).get("CDJ_APP_PYTHON", "")})


def _conf_values(lay):
    from . import conf
    return conf.load(lay.conf, warn=chain.err) if os.path.isfile(lay.conf) else {}


def table(commit, rows):
    """The short text table: commit, player, start, load, playhead,
    sound/speed, functions (steps passed of those listed), app, host load, fault."""
    head = ("commit", "player", "start", "load", "playhead", "sound/speed", "functions", "app", "host load", "fault")
    lines = []
    for r in rows:
        cells = r["cells"]

        def cell(name):
            return cells[name][0] if name in cells else "-"
        heard = r.get("sound")
        sound = cell("sound")
        if heard and "rms" in heard:
            sound += " %.2f" % heard["speed"]
        steps = r.get("functions")
        functions = cell("functions")
        if steps:
            functions += " %d/%d" % (sum(s["result"] == "pass" for s in steps), len(steps))
        app = cell("app")
        if r.get("app"):
            app += " %d/%d" % (sum(s["result"] == "pass" for s in r["app"]), len(r["app"]))
        if r["result"] == "skip":
            lines.append((commit, r["player"], "skip", "", "", "", "", "", r["load_before"], r["fault"]))
        else:
            lines.append((commit, r["player"], cell("start"), cell("load"), cell("playhead"), sound, functions,
                          app, "%s>%s" % (r["load_before"], r.get("load_after", "?")), r["fault"]))
    widths = [max(len(str(x[i])) for x in [head] + lines) for i in range(len(head) - 1)]
    fmt = lambda row: "  ".join(str(v).ljust(w) for v, w in zip(row, widths)) + "  " + str(row[-1])
    steps = ["%s functions: %s" % (r["player"], ", ".join(
        "%s %s%s" % (s["step"], s["result"], " %g s" % s["s"] if s["result"] != "not run" else "")
        for s in r["functions"])) for r in rows if r.get("functions")]
    steps += ["%s app (up in %s s): %s" % (r["player"], r.get("app_start_s"), ", ".join(
        "%s %s%s" % (s["step"], s["result"], " %g s" % s["s"] if s["result"] != "not run" else "")
        for s in r["app"])) for r in rows if r.get("app")]
    steps += ["%s cache: %s, %s" % ((r["player"],) + tuple(r["cells"]["cache"])) for r in rows if "cache" in r["cells"]]
    return "\n".join([fmt(head)] + [fmt(x) for x in lines] + ([""] + steps if steps else []))


MARK = {"pass": "\u2705", "FAIL": "\u274c", "n/a": "\u2796", "skip": "\u23ed\ufe0f", "not run": "\u2796"}


def markdown(results):
    """One Markdown table over every result.json given (a CI run has one per
    player), then each player's function steps folded under it: verdicts,
    speeds and error codes only, as in the text table."""
    rows = sorted((r for res in results for r in res["rows"]), key=lambda r: r["player"])
    commits = sorted({res.get("commit") or "?" for res in results})
    names = {}
    for r in rows:
        try:
            names[r["player"]] = cdj_model.load(r["player"]).title
        except (OSError, KeyError, ValueError, SystemExit):
            names[r["player"]] = r["player"]

    def mark(cell):
        return MARK.get(cell[0], cell[0]) if cell else "\u2796"
    modded = sorted({res["mod"] for res in results if res.get("mod")})
    out = ["### Release check%s, commit %s" % (", mod " + ", ".join("`%s`" % x for x in modded) if modded else "",
                                              ", ".join("`%s`" % c[:8] for c in commits)), "",
           "| player | result | start | load | playhead | sound | functions | app | fault |",
           "|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|---|"]
    for r in rows:
        cells = r.get("cells") or {}
        if r["result"] == "skip":
            out.append("| %s | %s | | | | | | | %s |" % (names[r["player"]], MARK["skip"], r.get("fault", "")))
            continue
        heard = r.get("sound") or {}
        sound = mark(cells.get("sound"))
        if "speed" in heard:
            sound += " %.2f\u00d7" % heard["speed"]
        steps = r.get("functions") or []
        functions = mark(cells.get("functions"))
        if steps:
            functions += " %d/%d" % (sum(x["result"] == "pass" for x in steps), len(steps))
        app = mark(cells.get("app"))
        if r.get("app"):
            app += " %d/%d" % (sum(x["result"] == "pass" for x in r["app"]), len(r["app"]))
        out.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            names[r["player"]], MARK.get(r["result"], r["result"]), mark(cells.get("start")), mark(cells.get("load")),
            mark(cells.get("playhead")), sound, functions, app, r.get("fault", "")))
    for r, kind in [(r, k) for r in rows for k in ("functions", "app")]:
        steps = r.get(kind) or []
        if not steps:
            continue
        total = sum(x.get("s", 0) for x in steps if x["result"] != "not run")
        out += ["", "<details><summary>%s: %d %ssteps, %.0f s</summary>" % (
            names[r["player"]], len(steps), "" if kind == "functions" else "app ", total), "",
                "| step | result | seconds |", "|---|:-:|--:|"]
        out += ["| %s | %s | %s |" % (x["step"], MARK.get(x["result"], x["result"]),
                                     "%g" % x["s"] if x["result"] != "not run" else "") for x in steps]
        out.append("</details>")
    return "\n".join(out)


def players(only):
    """The players to check: every listed one that plays a track, so no mixer,
    or those named in `only`, listed or not (a player not yet in the list is
    checked by name)."""
    ids = cdj_model.list_models()
    loaded = [] if only else [cdj_model.load(i) for i in ids]
    out = [i for i in ids if i in only] if only else [m.id for m in loaded if m.listed and not m.is_mixer]
    unknown = set(only) - set(ids)
    if unknown:
        raise SystemExit("unknown player(s): %s" % ", ".join(sorted(unknown)))
    return out


def run_all(lay, ids, img, out, wanted, keep, jobs, strict, frames=0, mod=None, arms=("on",), cache=False):
    commit = tree_commit(lay)
    stem = probe.run_stem("rc")
    rows = []
    lock = threading.Lock()

    todo = [(model_id, arm) for model_id in ids for arm in arms]

    def one(i, model_id, arm):
        m = cdj_model.load(model_id)
        chain.err("[release-check] %s (%d of %d)" % (m.id, i + 1, len(todo)))
        try:
            row = check_player(lay, m, img, out, wanted, keep, "%s%02d" % (stem, i), frames, mod, arm, cache)
        except Exception as e:     # one player's failure must not hide the others
            os.makedirs(os.path.join(out, m.id), exist_ok=True)
            with open(os.path.join(out, m.id, "error.txt"), "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
            row = {"player": m.id, "title": m.title, "cells": {}, "result": "FAIL",
                   "fault": "%s: %s" % (type(e).__name__, e), "load_before": "?"}
        with lock:
            rows.append(row)
        return row

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        list(pool.map(lambda a: one(a[0], *a[1]), enumerate(todo)))
    rows.sort(key=lambda r: ids.index(r["player"]))
    result = {"commit": commit, "when": datetime.datetime.now().isoformat(timespec="seconds"),
              "host": {"system": sys.platform, "load": host_load()}, "rows": rows}
    if mod:
        result["mod"] = mod.key if arms == ("on",) else "%s (%s)" % (mod.key, ", ".join(arms))
    with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    text = table(commit, rows)
    with open(os.path.join(out, "result.txt"), "w", encoding="utf-8") as f:
        f.write(text + "\n")
    with open(os.path.join(out, "result.md"), "w", encoding="utf-8") as f:
        f.write(markdown([result]) + "\n")
    print(text)
    bad = [r for r in rows if r["result"] == "FAIL" or (strict and r["result"] in ("skip", "n/a"))]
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
    ap.add_argument("--mod", default="")
    ap.add_argument("--without", default="")
    ap.add_argument("--mod-off", action="store_true")
    ap.add_argument("--install", choices=("update", "memory"), default="update")
    ap.add_argument("--cache", action="store_true")
    ap.add_argument("--watch", metavar="REMOTE")
    ap.add_argument("--every", type=int, default=600)
    ap.add_argument("--pattern", default="v*")
    ap.add_argument("--markdown", nargs="+", metavar="RESULT_JSON",
                    help="print one Markdown table over these result.json files and exit")
    a = ap.parse_args(argv)
    if a.markdown:
        results = []
        for path in a.markdown:
            with open(path, encoding="utf-8") as f:
                results.append(json.load(f))
        # UTF-8 whatever the console's code page: the marks are not in cp1252.
        sys.stdout.buffer.write((markdown(results) + "\n").encode("utf-8"))
        return 0
    global WITHOUT
    WITHOUT = tuple(n for n in a.without.split(",") if n)
    wanted = {c for c in a.checks.split(",") if c}
    if wanted - set(CHECKS):
        raise SystemExit("unknown check(s): %s (known: %s)" % (", ".join(sorted(wanted - set(CHECKS))), ", ".join(CHECKS)))
    lay = Layout()
    mod = None
    if a.mod:
        found = [m for m in mods.load(lay) if m.key == a.mod]
        if not found:
            raise SystemExit("no mod %r (known: %s)" % (a.mod, ", ".join(m.key for m in mods.load(lay))))
        mod = found[0]
    if a.install == "memory" and (not mod or a.mod_off or a.jobs > 1):
        raise SystemExit("--install memory goes with --mod, one player at a time, and not with --mod-off")
    if a.cache:
        if a.jobs > 1:
            raise SystemExit("--cache goes one player at a time")
        probe.SLACK_S *= cache_check.SLOWER
    arms = mod_regress.MEMORY_ARMS if a.install == "memory" else ("off",) if a.mod_off else ("on",)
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
            rc = run_all(lay, ids, img, out, wanted, a.keep, a.jobs, a.strict, a.frames, mod, arms, a.cache)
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

