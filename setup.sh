#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# From a fresh clone to a running, customised player, in one command: any
# player with a profile, asked for or named with --model.
#
#   ./setup.sh                 walk through everything, asking as it goes
#   ./setup.sh --dry-run       show every step and command, change nothing
#   ./setup.sh --help          the seven steps, what each does per player, and
#                              every option
#
# Nothing from Pioneer DJ / AlphaTheta is in this repository: the firmware file
# and the music are yours, and they stay in extract/ on your machine.
#
# The work is done by launcher/setup.py (python -m launcher setup), the same
# code the packaged program runs; its docstring is the --help text.
. "$(dirname "${BASH_SOURCE[0]}")/scripts/cdj_python.sh"
cdj_launcher setup "$@"
