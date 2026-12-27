# SPDX-License-Identifier: GPL-2.0-or-later
"""Run a player's MAIN under the cache model (scripts/cache/sh_cache.c) and
judge its report: what the real chip's caches would have made of the same run.
release_check --cache uses it.

The emulator has no caches, so code or data that is changed without the
write-back and invalidation the chip needs works here and fails on the player.
The profile's MODEL_MAIN_CACHE names the chip's file in scripts/cache/; a
player without one has no such check yet.
"""
import os
import re
import sys

from . import host

# A deck under the model runs this many times longer; the checks' bounds with it.
SLOWER = 4


FINDING = re.compile(r"^finding (\S+) pc=0x([0-9a-f]+) addr=0x([0-9a-f]+) count=(\d+)", re.M)


def folder(lay):
    return os.path.join(lay.emu, "scripts", "cache")


def plugin(lay):
    """The built plugin: CDJ_CACHE_PLUGIN, else where build_plugin.sh puts it."""
    ext = {"win32": "dll", "darwin": "dylib"}.get(sys.platform, "so")
    return os.environ.get("CDJ_CACHE_PLUGIN") or os.path.join(lay.extract, "cache", "sh_cache." + ext)


def unavailable(lay, m):
    """Why this player cannot be run under the model, or ""."""
    if not m.main_cache:
        return "no cache description for the %s's MAIN CPU yet" % m.title
    if not os.path.isfile(plugin(lay)):
        return "the cache model is not built: bash scripts/cache/build_plugin.sh"
    return ""


def slow(spec):
    """`spec` for a deck under the model: keys held and steps bounded longer."""
    hold = spec["hold_s"] * SLOWER
    steps = [dict(s, hold_s=s["hold_s"] * SLOWER) if "hold_s" in s else s for s in spec["steps"]]
    return dict(spec, slow=spec["slow"] * SLOWER, hold_s=hold, steps=steps)


def knobs(lay, m, report):
    """The environment a deck needs to run MAIN under the model."""
    chip = os.path.join(folder(lay), m.main_cache + ".ini")
    args = "-plugin %s,chip=%s,out=%s" % tuple(host.native(p) for p in (plugin(lay), chip, report))
    # memcmp and strlen as host code would hide their loads, and the launcher's
    # own MAC address in the deck's memory is a write no CPU or device made
    return {"MAIN_ARGS": args, "CDJ_NATIVE_LIBC": "0", "OWNMAC": "0"}


def judge(report):
    """(result, detail) of a report file."""
    if not os.path.isfile(report):
        return "FAIL", "no report: MAIN did not run under the cache model, or did not end in order"
    with open(report, encoding="utf-8") as f:
        text = f.read()
    warned = re.findall(r"^WARNING: (.*)", text, re.M)
    found = FINDING.findall(text)
    if not re.search(r"^findings \d+$", text, re.M):
        return "FAIL", "the report is cut off"
    if found:
        first = ", ".join("%s at 0x%s" % (kind, pc) for kind, pc, _, _ in found[:4])
        return "FAIL", "%d place%s where the chip would differ: %s%s" % (
            len(found), "" if len(found) == 1 else "s", first, ", ..." if len(found) > 4 else "")
    if warned:
        return "FAIL", "; ".join(warned)
    return "pass", "no difference"
