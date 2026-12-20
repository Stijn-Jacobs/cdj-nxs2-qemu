#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# A batch of boot_decks.sh runs with firmware taps, a RAMSNAP region and the
# load poke, followed by the verdict, error, tap and snapshot reports.
#
#   usage: TAPS=0xADDR,0xADDR ./scripts/run/instrumented_batch.sh <tag-prefix> [n]
#
#   TAPS     comma-separated MAIN addresses to trace; none, no trace. Include
#            one tap known to fire as a positive control (a tap that never
#            fires prints nothing)
#   LOGPCS   addresses whose registers are logged
#   SNAP     RAMSNAP region <addr>:<len> or none (default: the model's own);
#            three snapshots per run, so clean /tmp afterwards
#   WORDS    addresses report_snapshots.sh prints from each snapshot
#   DUMP, WATCH, MPOKE   passed on as CDJ_FWDUMP, CDJ_MWATCH, CDJ_MPOKE
#   NOPOKE=1 omits the load poke, W1 sets its value, PPOKEX appends specs
#   FILMN, JOBS, RETRIES, REPORTS=0, PREFLIGHT=0: see launcher/instrumented_batch.py
#
# The work is done by launcher/instrumented_batch.py.
. "$(dirname "${BASH_SOURCE[0]}")/../cdj_python.sh"
cdj_launcher_script instrumented_batch "$@"
