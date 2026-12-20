# SPDX-License-Identifier: GPL-2.0-or-later
"""A batch of boot_decks.sh runs with firmware taps, a RAMSNAP region and the
load poke, followed by the verdict, error, tap and snapshot reports.

  usage: ./scripts/run/instrumented_batch.sh <tag-prefix> [n]    (n runs, default 9)

Knobs (environment):
  TAPS      comma-separated MAIN addresses to trace (CDJ_FWTRACE). The batch
            traces nothing without them: addresses are specific to one
            firmware image, so the caller names its own. FWTRACE reports
            absence by printing nothing, so include one tap known to fire as
            a positive control. Only used on an image the board knows
            (sites found) or when TAPS is set explicitly.
  LOGPCS    comma-separated addresses whose registers are logged (CDJ_FWLOG).
  SNAP      the RAMSNAP region, <addr>:<len>, or "none" (default: the model's
            MODEL_RAM_SNAPSHOT). Each run takes three snapshots of that size,
            so clean /tmp afterwards.
  WORDS     addresses report_snapshots.sh prints from each snapshot; a word
            outside SNAP is warned about, as its column would be dashes.
  DUMP, WATCH, MPOKE   passed on as CDJ_FWDUMP, CDJ_MWATCH and CDJ_MPOKE.
  NOPOKE=1  omit the load poke; W1 sets its value (default 1); PPOKEX appends
            more poke specs to it.
  KEYBYTE, KEYBITS     the key the load presses (default 0x10, 0x01).
  FILMN, JOBS, RETRIES film frames (3), runs side by side (3), load retries (0).
  REPORTS=0 skip the reports; PREFLIGHT=0 skip the checkout's tap preflight.
"""

import os
import subprocess

from . import chain, host, model, sites
from .chain import export_default, nonempty
from .layout import Layout


def batch_env(env, found, m):
    chain.unset(env, "CDJ_MWATCH", "CDJ_FWDUMP", "CDJ_MPOKE", "CDJ_PPOKE_N")
    # DUMP, WATCH and MPOKE pass CDJ_FWDUMP, CDJ_MWATCH and CDJ_MPOKE through;
    # the unset above only drops stale exports.
    for knob, var in (("DUMP", "CDJ_FWDUMP"), ("WATCH", "CDJ_MWATCH"), ("MPOKE", "CDJ_MPOKE")):
        if env.get(knob):
            env[var] = env[knob]
    # PPOKEX appends a spec to the load poke (CDJ_PPOKE holds up to four).
    # NOPOKE=1 omits the load poke; W1=0 does not, it forces the branch the
    # other way. So does a firmware that has no load poke site.
    ppokex = env.get("PPOKEX", "")
    if nonempty(env, "NOPOKE", "0") == "1" or not found.has("load_poke_pc", "load_poke_addr"):
        env["CDJ_PPOKE"] = ppokex
    else:
        env["CDJ_PPOKE"] = "0x%08x:0x%08X:%s:0%s" % (found.get("load_poke_pc"), found.get("load_poke_addr"),
                                                     nonempty(env, "W1", "1"), "," + ppokex if ppokex else "")
    # Tap addresses belong to one firmware image, so they come from the caller.
    for knob, var in (("LOGPCS", "CDJ_FWLOG"), ("TAPS", "CDJ_FWTRACE")):
        if env.get(knob):
            env[var] = env[knob]
        else:
            chain.unset(env, var)
    env["MAIN_MON"] = "1"
    # SNAP=none takes no snapshots (each memsave holds the machine while it
    # copies), and neither does a model whose profile names no region.
    env["RAMSNAP"] = nonempty(env, "SNAP", m.ram_snapshot or "none")
    if env["RAMSNAP"] == "none":
        env["RAMSNAP"] = ""
    # Defaults only, so a caller's key is the key that gets pressed.
    export_default(env, "KEYBYTE", "0x10")
    export_default(env, "KEYBITS", "0x01")
    # RETRIES: load retries in load_track.py (default 0).
    export_default(env, "FILMN", "3")
    export_default(env, "JOBS", "3")
    env["PRIVATE_MEDIA"] = "1"
    export_default(env, "RETRIES", "0")


def main(argv):
    if not argv:
        chain.err("usage: instrumented_batch.sh <prefix> [n]")
        return 1
    prefix = argv[0]
    n = argv[1] if len(argv) > 1 else "9"
    lay = Layout()
    env = dict(os.environ)
    m = model.load()
    batch_env(env, sites.find(lay, m), m)

    # A checkout may vet the tap list before a batch: $CDJ_ROOT/.cdj/preflight,
    # if present, gets the taps as its argument. Advisory only; PREFLIGHT=0
    # silences it.
    preflight = os.path.join(lay.root, ".cdj", "preflight")
    bash = host.find_bash()
    if nonempty(env, "PREFLIGHT", "1") == "1" and os.path.isfile(preflight) and bash and env.get("CDJ_FWTRACE"):
        chain.say("--- preflight (prior art for these taps)")
        if subprocess.run([bash, host.posix(preflight), env["CDJ_FWTRACE"]], env=env).returncode:
            chain.say("  (preflight flagged the taps above -- read it before believing this batch)")

    # Warn before the batch when a word in WORDS lies outside RAMSNAP, since
    # its column would otherwise be dashes.
    if env.get("WORDS") and env["RAMSNAP"] and ":" in env["RAMSNAP"]:
        sb, ss = env["RAMSNAP"].split(":", 1)
        for w in env["WORDS"].split():
            try:
                inside = int(sb, 0) <= int(w, 0) < int(sb, 0) + int(ss, 0)
            except ValueError:
                inside = False
            if not inside:
                chain.say("  !! %s IS OUTSIDE RAMSNAP (%s + %s) -- widen SNAP or drop it; its column will "
                          "be dashes, NOT a measurement" % (w, sb, ss))

    with open(os.path.join(lay.tmp, prefix + ".txt"), "wb") as out:
        chain.run_script("boot_decks", [prefix, n], env, out)

    if nonempty(env, "REPORTS", "1") == "0":
        return 0
    chain.say("--- verdicts (ppoke = %s)" % env["CDJ_PPOKE"])
    chain.bash_report("report_load.sh", [prefix, n], env)
    chain.bash_report("report_errors.sh", [prefix, n], env)
    chain.say("--- taps (fwtrace = %s)" % env.get("CDJ_FWTRACE", ""))
    chain.bash_report("report_taps.sh", [prefix, n], env)
    if not env.get("WORDS") or not env["RAMSNAP"]:
        return 0
    chain.say("--- ramsnap (region = %s)" % env["RAMSNAP"])
    return chain.bash_report("report_snapshots.sh", [prefix, n], env)
