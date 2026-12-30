# SPDX-License-Identifier: GPL-2.0-or-later
"""Regression checks for mods: the release check run with one mod switched
on, for the mods a push added or edited.

  usage: python -m launcher.mod_regress plan [--base SHA] [--head SHA]
                                             [--mods a,b] [--hosted]
         bash scripts/dev/test/release_check.sh --mod <mod> --only <player> ...

`plan` prints the work as JSON, one {"mod", "player"} pair per run: the mods
whose files changed between --base and --head (every mod when the shared
patch tools or the check itself changed, or when there is no base), against
the players each one is checked on. --mods names mods instead of a diff.
--hosted limits the pairs to the players a hosted runner can fetch firmware for.

What a mod is checked on, from mods/<mod>/check.json (plain JSON; a mod
without the file is checked on every player of its MOD_MODELS, boot only):

  {"players": {"<player>": {"steps": [...], "regions": {...}}, ...}}

"players" may also be a list of player ids (boot only). A player's entry
holds steps, regions and any of the player's own check.json keys that are
worth changing for the mod (frames, track, min_rms, min_speed, marker, the
step knobs). The steps are release_check's: pressed on a loaded, playing
deck, each judged on the screen. They replace the player's own steps, which
the plain release check already runs on every player; the mod's run adds the
switch (every knob of the mod at its MOD_ON value, the other mods at their
defaults) and the mod's steps. So a mod that bricks a player fails on start,
load, playhead or sound whatever steps it lists, and a mod that lists steps
also has to do what they say. "ci": false leaves the mod out of the hosted
check (it is run only when named). A mod that can go into the memory of a
running player (MOD_MEMORY) lists the steps of that check as "memory": the
player starts without the mod and a step {"memory": "install"} or "remove"
runs modtools/install_mod.py on it; "restarted" are the steps of the start after
it, without the mod again. release_check --install memory runs both. A mod whose check needs data the test
stick lacks has a mods/<mod>/stick.py, which the hosted check runs on the
export before it sets the player up.

A player is checked in CI when its update is public and unencrypted (see
release_check.ci_players); the keys of the other players never leave the
machine they are on.
"""

import argparse
import json
import os
import re
import subprocess
import sys

from . import mod_gate, mods, probe
from .layout import Layout

# A change to one of these can break any mod, so the whole set is checked:
# the patch tools every mod's routines go through, the registry that switches
# them, and the checks themselves.
SHARED = (r"modtools/.+", "launcher/mods.py", "launcher/mod_regress.py", "launcher/release_check.py",
          "launcher/probe.py", "launcher/wire.py", "launcher/deck.py", "launcher/rig.py", "launcher/sites.py",
          r"\.github/workflows/mod-check\.yml", r"\.github/actions/(?:package|setup-player|test-stick|find-package)/.+")
# A mod's folder is mods/<key>/; a change to its README alone does not move a patch.
DOC_ONLY = ("README.md",)

# What a player's entry in a mod's check.json may change of the player's own
# release-check spec.
ENTRY_KEYS = {"steps", "regions", "frames", "track", "min_rms", "min_speed", "marker", "slider", "key_bits",
              "memory", "restarted"} | \
    set(probe.STEP_DEFAULTS)


def changed(paths, mod_keys):
    """The mod keys among `mod_keys` that `paths` (repo paths, forward
    slashes, as git diff prints them) touch: the mods whose folder holds a
    changed file (a README alone is no change to the patch), all of them when a
    path matches SHARED."""
    keys = set(mod_keys)
    if any(re.fullmatch(pat, p) for p in paths for pat in SHARED):
        return sorted(keys)
    found = set()
    for p in paths:
        m = re.match(r"mods/([^/]+)/(.+)$", p)
        if m and m.group(1) in keys and m.group(2) not in DOC_ONLY:
            found.add(m.group(1))
    return sorted(found)


def touched_players(paths, key, models):
    """The players among `models` that the changed `paths` touch in the mod
    `key`: a file in mods/<key>/<player>/ touches that player alone, any other
    file of the mod (its mod.conf, check.json, a helper) touches them all."""
    only = set()
    for p in paths:
        m = re.match(r"mods/%s/(.+)$" % re.escape(key), p)
        if not m or m.group(1) in DOC_ONLY:
            continue
        head, _, rest = m.group(1).partition("/")
        if not rest or head not in models:
            return set(models)
        only.add(head)
    return only


def parse_check(path, text, mod):
    """The mod's check.json as {"players": {id: entry}, "ci": bool}, or
    ValueError naming the file and what is wrong. `mod` is the mods.Mod, whose
    MOD_MODELS the players must be among."""
    try:
        given = json.loads(text)
    except ValueError as e:
        raise ValueError("%s: not JSON (%s)" % (path, e))
    if not isinstance(given, dict):
        raise ValueError("%s: the file is one JSON object" % path)
    unknown = set(given) - {"players", "ci"}
    if unknown:
        raise ValueError("%s: unknown key %s (known: players, ci)" % (path, ", ".join(sorted(unknown))))
    players = given.get("players")
    if isinstance(players, list):
        players = {p: {} for p in players}
    if not isinstance(players, dict) or not players:
        raise ValueError("%s: \"players\" names the players to check, a list or an object of their entries" % path)
    for player, entry in players.items():
        if not mods.supports(mod, player):
            raise ValueError("%s: %s is not among the players %s is made for (%s)" % (path, player, mod.key, mod.models))
        if not isinstance(entry, dict):
            raise ValueError("%s: %s: the entry is an object" % (path, player))
        bad = set(entry) - ENTRY_KEYS
        if bad:
            raise ValueError("%s: %s: unknown key %s (known: %s)" % (
                path, player, ", ".join(sorted(bad)), ", ".join(sorted(ENTRY_KEYS))))
    if not isinstance(given.get("ci", True), bool):
        raise ValueError("%s: \"ci\" is true or false" % path)
    return {"players": players, "ci": given.get("ci", True)}


def mod_check(lay, mod):
    """The check of `mod`: its check.json, or boot-only on its models."""
    path = os.path.join(lay.emu, "mods", mod.key, "check.json")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            return parse_check(path, f.read(), mod)
    models = [i for i in model_ids() if mods.supports(mod, i)]
    return {"players": {p: {} for p in models}, "ci": True}


def model_ids():
    from . import model
    return model.list_models()


# The arms of a check of the mod in memory: the entry's list of steps each one runs.
MEMORY_ARMS = ("memory", "restarted")


def spec_for(base, entry, arm="on"):
    """A player's release-check spec (`base`, release_check.check_spec's) for
    a mod's run: the mod's steps instead of the player's, its regions over the
    player's, the app check left out (it starts the deck again, without the
    mod), and the functions check only when the mod has steps. `arm` is one of
    MEMORY_ARMS for the steps of that check."""
    spec = dict(base)
    spec.update({k: v for k, v in entry.items() if k not in ("steps", "regions", "key_bits") + MEMORY_ARMS})
    spec["steps"] = list(entry.get(arm if arm in MEMORY_ARMS else "steps", []))
    spec["regions"] = dict(base["regions"], **entry.get("regions", {}))
    spec["key_bits"] = dict(base["key_bits"], **entry.get("key_bits", {}))
    spec["app"] = []
    spec["checks"] = [c for c in base["checks"] if c != "app" and (c != "functions" or spec["steps"])]
    return spec


def knobs_on(env, mod, arm="on", needed=None):
    """`env` with every knob of `mod` at its MOD_ON value (any other arm:
    MOD_OFF, set explicitly because an unset knob gets the registry default).
    `needed` is the mod it works only together with (MOD_NEEDS), on in every
    arm: what differs between them is `mod` alone."""
    out = dict(env) if needed is None else knobs_on(env, needed)
    for name in mods.env_names(mod.env):
        out[name] = mod.on if arm == "on" else mod.off
    return out


def patch_failures(rundir):
    """The patcher's "not applied" lines in a run's logs (patch_main: and
    patch_gui: say which site they did not find): a mod that did not go in
    would otherwise pass as a second plain boot."""
    left_out = set()
    for root, _dirs, files in os.walk(rundir):
        for name in files:
            if name.endswith((".log", ".txt")):
                with open(os.path.join(root, name), encoding="utf-8", errors="replace") as f:
                    left_out |= {l for l in mod_gate.patcher_lines(f.read()) if " not applied" in l}
    return sorted(left_out)


def pairs(lay, mod_keys, ci_players=None, paths=None):
    """[{"mod", "player"}] for the given mods: each player its check.json
    names (or MOD_MODELS gives), among `ci_players` when that is given. Mods
    with "ci": false are left out. With `paths` (the changed files) a mod
    whose changes are all inside players' folders is checked on those
    players only."""
    registry = {m.key: m for m in mods.load(lay)}
    out = []
    for key in mod_keys:
        mod = registry[key]
        check = mod_check(lay, mod)
        if not check["ci"]:
            continue
        players = sorted(check["players"])
        if paths is not None:
            players = [p for p in players if p in touched_players(paths, key, set(players))]
        out += [{"mod": key, "player": p} for p in players if ci_players is None or p in ci_players]
    return out


def git_paths(base, head, root):
    """Files changed from `base` to `head`, relative to the published tree
    (`root`); None when git cannot say (no base, a base the clone lacks)."""
    if not base or set(base) == {"0"}:
        return None
    r = subprocess.run(["git", "-C", root, "diff", "--name-only", "--relative", base, head],
                       capture_output=True, text=True)
    if r.returncode:
        return None
    return [l.strip() for l in r.stdout.splitlines() if l.strip()]


def plan(lay, base="", head="HEAD", named=(), ci_players=None):
    """The pairs to run: the named mods, else those the diff touches (all of
    them when it cannot be told)."""
    keys = sorted(m.key for m in mods.load(lay))
    unknown = set(named) - set(keys)
    if unknown:
        raise SystemExit("unknown mod(s): %s (known: %s)" % (", ".join(sorted(unknown)), ", ".join(keys)))
    paths = None
    if named:
        chosen = sorted(named)
    else:
        paths = git_paths(base, head, lay.emu)
        chosen = keys if paths is None else changed(paths, keys)
        if paths is not None and any(re.fullmatch(pat, p) for p in paths for pat in SHARED):
            paths = None
    return pairs(lay, chosen, ci_players, paths)


def main(argv):
    ap = argparse.ArgumentParser(prog="mod_regress", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--base", default="")
    p.add_argument("--head", default="HEAD")
    p.add_argument("--mods", default="")
    p.add_argument("--hosted", action="store_true", help="only the players the hosted check can fetch firmware for")
    a = ap.parse_args(argv)
    from . import release_check
    ci = set(release_check.ci_players()) if a.hosted else None
    named = [x for x in a.mods.split(",") if x]
    print(json.dumps(plan(Layout(), a.base, a.head, named, ci)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
