# SPDX-License-Identifier: GPL-2.0-or-later
"""The dynamic check of a mod before it is flashed: does the player still
boot, load a track and play it with the mod switched on, as it does with the
mod switched off on the same stick in the same session?

  usage: bash scripts/run/mod_gate.sh <mod> <stick.img | stick folder> [options]
    --runs N      runs per arm, each a fresh boot (default 2)
    --frames N    film frames after the load, one a second (default 20)
    --out DIR     where both arms' probe reports and gate.json go
                  (default ./mod-gate-<mod>-<time>)

Two arms, each one probe.sh of N runs: first every knob of the mod at its
MOD_OFF value (the control), then every knob at its MOD_ON value. Every other
mod keeps what the caller's environment, else the registry default, gives it,
the same in both arms. The gate passes only when both arms loaded and played
(the minimap playhead moved, score_playhead.py's MOTION) in every run and the
runs of each arm agree. A run that disagrees with its twin says run it again,
not pass. The waveform and REMAIN readouts are reported but decide nothing:
REMAIN can change on screen without the deck playing.

For a mod that patches firmware (a CDJ_MAIN_<NAME> or CDJ_GUI_<NAME> knob of
a routine patch_main.py or patch_gui.py lists), the on arm's logs must also
show the patcher doing something the off arm's do not, and no "not applied"
line the off arm lacks: a patch left out would make the on arm a second
control and pass by default.

Exit 0 when the gate passes, 1 when it fails or refuses the mod. gate.json in
DIR has the verdict and the reasons; DIR/off and DIR/on hold each arm's probe
report and run logs.

Needs the player's own firmware, installed by setup, so it runs on the
author's machine or a self-hosted runner, never on a hosted CI runner. Only
the CDJ-2000NXS2 can be probed so far (probe.sh drives the players launched
through the rig), so a mod that does not list it in MOD_MODELS is refused.
"""

import argparse
import glob
import json
import os
import re
import subprocess
import time

from . import chain, host, mods
from .layout import Layout

# The players the gate can boot: probe.sh's, and of those the one whose
# screen map score_playhead.py and read_fields.py are calibrated on.
MODELS = ("cdj2000nxs2",)
ARMS = ("off", "on")
# The patcher's lines land in the deck driver's log (run-<deck tag>.txt, which
# probe.sh copies into each run's folder) as "[<deck tag>] <line>", e.g.
# "[pbcko11] patch_main: beat jumps of 2 and 4 beats lengthened to 32 and 64
# rewritten at 0xea3e4"; the tag differs per run, so lines are compared
# without it.
TAG = re.compile(r"^\[[^\]]*\]\s*")
PATCHER = ("patch_main:", "patch_gui:")


def find(mod_list, name):
    for m in mod_list:
        if m.key == name:
            return m
    raise SystemExit("no mod %r: the mods are %s" % (name, ", ".join(sorted(m.key for m in mod_list))))


def refusal(mod):
    """Why the gate cannot check `mod`, or None when it can."""
    if any(mods.supports(mod, model_id) for model_id in MODELS):
        return None
    return ("%s is made for %s (MOD_MODELS), and the gate can only boot the %s so far: "
            "probe.sh drives only the players launched through the rig, and its playhead score is "
            "calibrated on the CDJ-2000NXS2's screen. Check it on the player itself instead."
            % (mod.key, mod.models.replace(",", ", "), " and ".join(MODELS)))


def arm_env(env, mod, arm):
    """`env` with every knob of `mod` set to its value for `arm` ('on' or
    'off'). MOD_OFF is set explicitly, not left unset: the rig would give an
    unset knob the registry default, which is 'on' for some mods."""
    value = mod.on if arm == "on" else mod.off
    out = dict(env)
    for name in mods.env_names(mod.env):
        out[name] = value
    return out


def arm_failures(report, runs):
    """What keeps one arm's probe report (report.json, as a dict, or None when
    the probe wrote none) from passing; empty when it passes."""
    if report is None:
        return ["no report.json: the probe did not finish"]
    s = report.get("summary", {})
    out = []
    if s.get("runs") != runs:
        out.append("%s of %d runs" % (s.get("runs"), runs))
    if s.get("agree") is not True:
        out.append("the runs disagree (loaded %s, played %s): run the gate again" % (s.get("loaded"), s.get("played")))
    else:
        if s.get("loaded") is not True:
            out.append("the track did not load")
        if s.get("played") is not True:
            out.append("the track did not play (the playhead did not move)")
    return out


def patcher_lines(text):
    """The patch_main/patch_gui lines of a run log, without the deck tag."""
    lines = set()
    for line in text.splitlines():
        line = TAG.sub("", line.strip())
        if line.startswith(PATCHER):
            lines.add(line)
    return lines


def patch_failures(off_logs, on_logs, patches):
    """For a mod that patches firmware (`patches` true): what the on arm's
    logs show against the off arm's. `off_logs` and `on_logs` are the text of
    each run's log."""
    if not patches:
        return []
    off = set().union(*(patcher_lines(t) for t in off_logs)) if off_logs else set()
    out = []
    for i, text in enumerate(on_logs):
        new = patcher_lines(text) - off
        left_out = sorted(l for l in new if " not applied" in l)
        if left_out:
            out.append("on run %d: %s" % (i + 1, "; ".join(left_out)))
        elif not new:
            out.append("on run %d: the log shows no patch_main/patch_gui line the off arm lacks, "
                       "so the mod may not have gone in" % (i + 1))
    if not on_logs:
        out.append("no run log in the on arm to show the patch went in")
    return out


def decide(runs, reports, logs, patches):
    """The gate's verdict: (passed, reasons). `reports` and `logs` map 'off'
    and 'on' to that arm's report dict (or None) and its run logs' text."""
    reasons = []
    for arm in ARMS:
        reasons += ["%s arm: %s" % (arm, r) for r in arm_failures(reports[arm], runs)]
    if reports["on"] is not None:
        reasons += ["on arm: %s" % r for r in patch_failures(logs["off"], logs["on"], patches)]
    return not reasons, reasons


def patch_knobs(lay, model_id):
    """The knobs that switch a firmware routine of `model_id` in: CDJ_MAIN_<NAME>
    and CDJ_GUI_<NAME> for each name the patchers list (as boot_deck.py
    selects them)."""
    knobs = set()
    for tool, prefix in (("patch_main.py", "CDJ_MAIN_"), ("patch_gui.py", "CDJ_GUI_")):
        out = subprocess.run(host.python_argv() + [os.path.join(lay.emu, "modtools", tool), "--model", model_id, "--list"],
                             capture_output=True, text=True, check=True).stdout
        knobs |= {prefix + line.split()[0].upper() for line in out.splitlines() if line.strip()}
    return knobs


def read_report(folder):
    try:
        with open(os.path.join(folder, "report.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def read_logs(folder):
    """Per run of one arm, the text of its rig output and its deck driver's
    log together: the patcher reports in the second."""
    texts = []
    for run in sorted(os.path.dirname(p) for p in glob.glob(os.path.join(folder, "*", "rig.log"))):
        text = ""
        for log in [os.path.join(run, "rig.log")] + sorted(glob.glob(os.path.join(run, "run-*.txt"))):
            with open(log, encoding="utf-8", errors="replace") as f:
                text += f.read()
        texts.append(text)
    return texts


def main(argv):
    ap = argparse.ArgumentParser(prog="mod_gate.sh", description=__doc__.split("\n\n")[0])
    ap.add_argument("mod")
    ap.add_argument("stick")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--frames", type=int, default=20)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    if a.runs < 2:
        raise SystemExit("--runs %d: the gate needs at least 2 runs per arm, so a single run cannot decide it" % a.runs)
    lay = Layout()
    mod = find(mods.load(lay), a.mod)
    why = refusal(mod)
    if why:
        raise SystemExit(why)
    model_id = next(model_id for model_id in MODELS if mods.supports(mod, model_id))
    patches = bool(set(mods.env_names(mod.env)) & patch_knobs(lay, model_id))
    out = os.path.abspath(a.out or "mod-gate-%s-%s" % (mod.key, time.strftime("%Y%m%d-%H%M%S")))
    os.makedirs(out, exist_ok=True)
    stick = os.path.abspath(a.stick)

    reports, logs, envs = {}, {}, {}
    for arm in ARMS:
        env = arm_env(os.environ, mod, arm)
        envs[arm] = {name: env[name] for name in mods.env_names(mod.env)}
        folder = os.path.join(out, arm)
        chain.err("[gate] %s %s: %s" % (mod.key, arm, " ".join("%s=%s" % kv for kv in envs[arm].items())))
        rc = chain.run_script("probe", [model_id, stick, "--runs", a.runs, "--frames", a.frames,
                                        "--out", folder, "--report", "text"], env)
        reports[arm], logs[arm] = read_report(folder), read_logs(folder)
        chain.err("[gate] %s %s: probe exit %d" % (mod.key, arm, rc))
        if chain.stop_requested():
            raise SystemExit("[gate] stopped: no verdict")

    passed, reasons = decide(a.runs, reports, logs, patches)
    verdict = {"mod": mod.key, "model": model_id, "stick": stick, "runs": a.runs, "frames": a.frames,
               "patches_firmware": patches, "passed": passed, "reasons": reasons,
               "arms": {arm: {"env": envs[arm], "report": os.path.join(out, arm, "report.json"),
                              "summary": (reports[arm] or {}).get("summary")} for arm in ARMS}}
    with open(os.path.join(out, "gate.json"), "w") as f:
        json.dump(verdict, f, indent=1)
    chain.say("%s on the %s: %s" % (mod.key, model_id, "PASS" if passed else "FAIL"))
    for r in reasons:
        chain.say("  " + r)
    chain.say("gate.json: %s" % os.path.join(out, "gate.json"))
    return 0 if passed else 1
