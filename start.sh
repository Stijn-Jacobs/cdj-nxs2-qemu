#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Start the player the way ./setup.sh configured it (cdj.conf): one or two
# CDJ-2000NXS2 windows with the controller relay, an older player's window, or
# a Linux player's virtual machine, and, if you chose a MIDI controller, the
# bridge. Ctrl-C stops everything.
#
#   usage: ./start.sh             start
#          ./start.sh --model <id>  start that player (see docs/models.md)
#          ./start.sh --app      start with the virtual deck app as the window
#                                  (every player that has a face in players/; a player
#                                  without one keeps its plain window)
#          ./start.sh --web [lan] serve the deck as a web page as well (this PC,
#                                  or with lan its LAN address and a key in the URL)
#          ./start.sh stop       stop a running rig from another shell
#          ./start.sh --dry-run   show what would be started
#   env:   every knob of scripts/run/rig.sh still works (AUDIODEV=, NOSOUND=1,
#          GUI_DISPLAY=, PRIO=, TBFAST=0, ...). CDJ_MCU=0 starts an XDJ-AZ
#          or OPUS-QUAD without its deck microcontrollers' own firmware.
#
# The work is done by launcher/ (python -m launcher start), the same code the
# packaged program runs.
. "$(dirname "${BASH_SOURCE[0]}")/scripts/cdj_python.sh"
cdj_launcher start "$@"
