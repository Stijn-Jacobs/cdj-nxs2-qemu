#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Probe one player with one USB stick, headless: boot it, load the first track,
# let it play, and report as JSON whether it loaded, whether the minimap
# playhead moved (score_playhead.py), which waveform was drawn (colour, blue or
# none), whether REMAIN changed, whether the title, key and BPM are drawn, and
# any error banner or error log line. Each run is a fresh boot; the report says
# whether the runs agree.
#
#   usage: bash scripts/run/probe.sh <model> <stick.img | stick folder>
#              [--runs 2] [--frames 20] [--out DIR] [--keep] [--report json|text]
#   env:   PRIO (default Normal), QEMU_BUILD and the rig's other knobs
#
# The work is done by launcher/probe.py.
. "$(dirname "${BASH_SOURCE[0]}")/../cdj_python.sh"
cdj_launcher_script probe "$@"
