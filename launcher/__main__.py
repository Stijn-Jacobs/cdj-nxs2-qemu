# SPDX-License-Identifier: GPL-2.0-or-later
"""python -m launcher setup|start|stop|firmware|run [args]: what setup.sh,
start.sh and the scripts under scripts/run/ do, and what the packaged program
runs."""

import os
import shutil
import sys

USAGE = """usage: python -m launcher <command> [options]
  start [--app|--no-app|--dry-run|stop]   start the decks (./start.sh)
  setup [options]                          set everything up (./setup.sh)
  stop                                     stop running decks
  firmware [--install [--force]] <UPD> [outdir]   prepare the firmware images
  run <script> [args]                      one of scripts/run/*.sh (rig, boot_deck, ...)
  dsp-stamp [--mixer] <folder>             stamp the DSP module installed in a folder
  packages [--guest]                       the missing build prerequisites, as package names
                                           (--guest: the Linux players' kernels and stand-ins too)
  zig                                      fetch zig into tools/zig unless one is on PATH
"""

# What the releases up to v0.0.15 had in mods/ and this one has elsewhere.
OLD_PLAYERS = tuple("players/%s.py" % p for p in (
    "cdj2000", "cdj2000nxs", "cdj2000nxs2", "cdj850", "cdj900", "cdj900nxs", "xdj1000", "xdj1000mk2", "xdj700"))
OLD_SERATO = ("cdj3000x/keysource.py", "cdj3000x/README.md", "cdj3000x/mod.conf", "cdj3000x/cdj2000nxs2/patch.py") + tuple(
    "cdj3000x/cdj2000nxs2/%s.%s" % (routine, ext) for ext in ("s", "bin") for routine in (
        "gui_x3000trainpos", "main_x3000browse", "main_x3000hs", "main_x3000in", "main_x3000key", "main_x3000rxbuf",
        "main_x3000rxview", "main_x3000segments"))


def drop_moved(emu):
    """Unzipped over an earlier version, this one would still find that version's
    modules and mod in mods/: remove those files, and say which other file there
    hides a player."""
    mods = os.path.join(emu, "mods")
    # keysource.py tells the old mod from one of the user's own by that name.
    old = OLD_PLAYERS + (OLD_SERATO if os.path.isfile(os.path.join(mods, OLD_SERATO[0])) else ())
    old = [f for f in old if os.path.isfile(os.path.join(mods, f))]
    for f in old:
        os.remove(os.path.join(mods, f))
    for folder in sorted({os.path.dirname(f) for f in old}, reverse=True):
        path = os.path.join(mods, folder)
        shutil.rmtree(os.path.join(path, "__pycache__"), ignore_errors=True)
        if not os.listdir(path):
            os.rmdir(path)
    if old:
        print("removed %d files of an earlier version from %s" % (len(old), mods))
    for f in ["players.py", "players/__init__.py"] + [
            "players/" + p + end for p in sorted(os.listdir(os.path.join(emu, "players"))) for end in (".py", "/__init__.py")]:
        if os.path.isfile(os.path.join(mods, f)):
            print("%s hides the program's own %s: move it out of %s" % (
                os.path.join(mods, f), os.path.join(emu, "players"), mods))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    # Line endings as the shell scripts wrote them, also on Windows, where a
    # redirected stream would otherwise get CRLF.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            # A path under a user's name may hold what the code page lacks.
            stream.reconfigure(newline="\n", line_buffering=True, errors="backslashreplace")
    from .layout import Layout
    lay = Layout()
    if lay.packaged:
        drop_moved(lay.emu)
    if not argv:
        if lay.packaged:
            # The packaged program double-clicked: set up what is missing
            # (setup offers to start at the end), else start.
            from . import setup, start
            return start.main([]) if setup.ready(lay) else setup.main([])
    cmd = argv[0] if argv else ""
    rest = argv[1:]
    if cmd == "start":
        from . import start
        return start.main(rest)
    if cmd == "stop":
        from . import start
        return start.stop(lay)
    if cmd == "run" and rest:
        from . import chain
        if rest[0] in chain.SCRIPTS:
            return chain.run_main(rest[0], rest[1:])
    if cmd == "firmware":
        from . import firmware
        return firmware.main(rest)
    if cmd == "dsp-stamp":
        from . import dsp_module
        return dsp_module.main(rest)
    if cmd == "packages":
        from . import host, prerequisites, vm
        missing = prerequisites.missing_prerequisites(host.kind(), list(vm.ARCH) if "--guest" in rest else ())
        print(" ".join(prerequisites.packages_for(host.kind(), missing)))
        return 0
    if cmd == "zig":
        from . import zig
        from .console import Console
        return 0 if zig.ensure(Console(False, False), lay) else 1
    if cmd == "setup":
        from . import setup
        return setup.main(rest)
    sys.stdout.write(USAGE)
    return 0 if cmd in ("-h", "--help") else 2


if __name__ == "__main__":
    sys.exit(main())
