"""Where a deck's saved points live.

A point is every board of the deck saved by scripts/run/snapshot_deck.py:
main.vm and gui.vm for the NXS2, main.vm alone for a deck whose display runs
inside MAIN. QEMU only takes a state back into the binary and machine that
wrote it, so the folder is keyed by the QEMU binaries, the firmware images,
the USB medium and the QEMU options that shape the machine: a rebuild or a
new medium starts a fresh cache by itself.
"""

import hashlib
import json
import os
import re
import shutil
import time

from . import host, screen, stick_copy, units

# The points the drivers know how to reach: the settled deck screen, and the
# first track loaded and playing.
POINTS = ("idle", "loaded")

# A state that records "paused" comes back paused: the save stops the deck.
SAVE_ARGS = ["-global", "migration.store-global-state=off"]


# The environment knobs that name where the host keeps things (ports, sockets,
# logs, dumps, windows) or how the host paces the run: none of them is in the
# guest's state, and several change from run to run, so they stay out of a
# point's key. Every other CDJ_* and C66X_* knob can change what the guest
# does and is in it.
HOST_SIDE_KNOB = re.compile(
    r"(SOCK|PORT|LOG|DUMP|DIR|FILE|PATH|DISPLAY|GROUP|MAC|VNC|APP|WEB|RELAY|TRACE|WATCH|REPORT|GOVERN|PRIO|DSP_CORE|VERBOSE|AUDIODEV|DSP_WAV)")

# Knobs that instrument or poke the boot: a start with one of them set is
# after what the boot does, so it is not restored by default.
BOOT_INSTRUMENTS = ("CDJ_FWTRACE", "CDJ_MWATCH", "CDJ_PPOKE", "CDJ_MPOKE", "CDJ_PCALL", "CDJ_PCALL2", "CDJ_FWDUMP")

# Newest saved starts of one player kept in the cache; older ones are stale.
KEEP_PER_PLAYER = 3

# A root touched this recently may belong to a run that is still starting.
PRUNE_AGE_S = 600


def cold(env):
    """True when the caller asked for a cold boot: CDJ_COLD=1, or SNAPSHOT
    set to none or off, or a stick that is kept (stick_copy.py)."""
    return stick_copy.wanted(env) or env.get("CDJ_COLD") == "1" or env.get("SNAPSHOT", "").lower() in ("none", "off")


def cannot_save(m, env):
    """Why this player cannot take a saved start now ('' when it
    can): a model that supports it with the means to reach it, on a stick
    image a saved state can hold."""
    if not (m.supports("snapshot") and m.snapshot):
        return "the %s has no saved start" % m.title
    if not m.snapshot_default:
        return "the %s is not started from a saved start unless asked" % m.title
    if m.launch == "rig":
        # Its two boards boot in a few seconds of the film, and a restored
        # pair loaded the track more slowly than a cold one did.
        return "the %s boots faster cold than it restores" % m.title
    if m.launch == "deck" and not (m.idle_s and m.load_steps):
        return "%s has no MODEL_IDLE_S and MODEL_LOAD_STEPS" % units.name(m.id)
    if m.launch == "vm" and not m.idle_s:
        return "%s has no MODEL_IDLE_S" % units.name(m.id)
    if env.get("MEDIA_MODE", "img") != "img":
        return "a medium that is a folder cannot be saved"
    return ""


def default_point(env, m, want="idle"):
    """The saved start a launch uses unless it is asked not to: SNAPSHOT as
    the caller set it, else `want` ('idle': the ready screen; 'loaded': the
    first track loaded) when the player can take one. It also sets
    env["SNAPSHOT"]. A cold boot (cold(env)) or a player that cannot save
    gives '' and leaves the start as it was, as does a start that taps or
    pokes the boot (BOOT_INSTRUMENTS)."""
    if cold(env):
        env["SNAPSHOT"] = ""
        return ""
    if env.get("SNAPSHOT"):
        return env["SNAPSHOT"]
    if cannot_save(m, env) or any(env.get(k) for k in BOOT_INSTRUMENTS):
        return ""
    env["SNAPSHOT"] = want
    return want


def ready_spec(model_id):
    """The player id when its screen.json says when its idle screen is up
    ("ready"), else '': what scripts/run/snapshot_deck.py waits for before it
    saves the idle point, in place of a fixed MODEL_IDLE_S."""
    return model_id if (screen.load(model_id) or {}).get("ready") else ""


def knobs(env):
    """The part of a point's key that comes from the environment: every
    guest-shaping knob (CDJ_* and C66X_*) with its value."""
    return " ".join("%s=%s" % (k, env[k]) for k in sorted(env)
                    if k.startswith(("CDJ_", "C66X_")) and not HOST_SIDE_KNOB.search(k))


def machine_audio(spec):
    """An -audio option without the files and ids it names: the device is in
    the machine, the wav file a run writes is not."""
    return ",".join(w for w in spec.split(",") if not w.startswith(("path=", "out-file=", "id=")))


def claim(root_dir, owner):
    """Marks a cache folder as `owner`'s (a player id) and says what older
    saved starts of the same player it replaces, by removing all but the
    newest KEEP_PER_PLAYER. Returns how many it removed."""
    os.makedirs(root_dir, exist_ok=True)
    mark = os.path.join(root_dir, "owner")
    with open(mark, "w") as f:
        f.write(owner + "\n")
    cache = os.path.dirname(root_dir)
    mine = []
    for name in os.listdir(cache):
        folder = os.path.join(cache, name)
        try:
            with open(os.path.join(folder, "owner")) as f:
                if f.read().strip() == owner:
                    mine.append((os.stat(os.path.join(folder, "owner")).st_mtime, folder))
        except OSError:
            continue
    mine.sort(reverse=True)
    stale = [d for t, d in mine[KEEP_PER_PLAYER:] if time.time() - t > PRUNE_AGE_S]
    for d in stale:
        shutil.rmtree(d, ignore_errors=True)
    return len(stale)


def _digest(path, known):
    """A file's content hash, kept in `known` by its size and modification
    time so an unchanged stick or firmware image is read once, not at every
    start."""
    st = os.stat(path)
    stamp = "%d %d" % (st.st_size, st.st_mtime_ns)
    entry = known.get(os.path.abspath(path))
    if entry and entry[0] == stamp:
        return entry[1]
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    known[os.path.abspath(path)] = [stamp, h.hexdigest()]
    return h.hexdigest()


def root(tmp, files, options=""):
    """The cache folder for a deck that runs these files with these options."""
    cache = os.path.join(tmp, "cdj-snap")
    memo = os.path.join(cache, ".digests.json")
    try:
        with open(memo) as f:
            known = json.load(f)
    except (OSError, ValueError):
        known = {}
    before = json.dumps(known, sort_keys=True)
    h = hashlib.sha1()
    for path in files:
        h.update(_digest(path, known).encode())
    h.update(options.encode())
    if json.dumps(known, sort_keys=True) != before:
        os.makedirs(cache, exist_ok=True)
        part = "%s.%d" % (memo, os.getpid())
        with open(part, "w") as f:
            json.dump(known, f)
        os.replace(part, memo)
    return os.path.join(cache, h.hexdigest()[:16])


def saved(point_dir, boards=("main.vm", "gui.vm")):
    return all(os.path.isfile(os.path.join(point_dir, n)) for n in boards)


def restore_args(point_dir):
    """QEMU's options that start a one-board deck from its saved point."""
    return ["-incoming", "file:%s/main.vm" % host.native(point_dir)]
