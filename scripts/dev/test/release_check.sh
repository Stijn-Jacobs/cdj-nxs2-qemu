#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Check every player the way a user starts it, one after the other: screen up,
# track loaded, playhead moving, sound in the WAV with its speed, and the
# virtual deck app's window. Writes result.json and result.txt to a folder.
#
#   usage: bash scripts/dev/test/release_check.sh [--only a,b] [--checks start,load,playhead,sound,app]
#              [--stick PATH] [--out DIR] [--jobs N] [--keep] [--strict] [--allow-others]
#              [--watch REMOTE [--every S] [--pattern GLOB]]
#   env:   PRIO (default Normal), QEMU_BUILD and the rig's other knobs
#
# The work is done by launcher/release_check.py (see its docstring).
. "$(dirname "${BASH_SOURCE[0]}")/../../cdj_python.sh"
cdj_launcher_script release_check "$@"
