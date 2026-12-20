#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Turn a public firmware update into the images the emulator reads, and prove
# each against its known SHA-256: usage, options and exit status are in
# launcher/firmware.py (--help prints them), which does the work.
. "$(dirname "${BASH_SOURCE[0]}")/../cdj_python.sh"
cdj_launcher firmware "$@"
