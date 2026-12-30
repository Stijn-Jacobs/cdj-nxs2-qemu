# SPDX-License-Identifier: GPL-2.0-or-later
"""Run one of the emulator's modules as a program:

  python3 <this folder> <module> [arguments]      e.g. scripts.run.midi_relay

The launcher starts its helpers this way. Python puts a folder it is started
with on the import path itself, so this works from any working folder and on a
Python that did not get the launcher's environment.
"""
import runpy
import sys


def main():
    if len(sys.argv) < 2:
        sys.stderr.write(__doc__)
        return 2
    del sys.argv[0]
    runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
