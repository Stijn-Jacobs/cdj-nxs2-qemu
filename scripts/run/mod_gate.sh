#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# The dynamic check of a mod before it is flashed: probe.sh the player on one
# USB stick with the mod's knobs off (the control), then on, N runs each, and
# pass only when both arms load and play (the minimap playhead moves) and each
# arm's runs agree. Needs the player's own firmware, so it runs on the
# author's machine or a self-hosted runner, not on a hosted CI runner. Only
# the CDJ-2000NXS2 so far; a mod not made for it is refused.
#
#   usage: bash scripts/run/mod_gate.sh <mod> <stick.img | stick folder>
#              [--runs 2] [--frames 20] [--out DIR]
#   exit:  0 pass, 1 fail or refused; DIR/gate.json has the reasons
#   env:   PRIO (default Normal), QEMU_BUILD and the rig's other knobs
#
# The work is done by launcher/mod_gate.py.
. "$(dirname "${BASH_SOURCE[0]}")/../cdj_python.sh"
cdj_launcher_script mod_gate "$@"
