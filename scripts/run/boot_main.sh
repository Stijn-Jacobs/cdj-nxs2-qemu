#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Boot a model's MAIN board alone, for bring-up: no GUI board, no link, no
# media. Every access to a region the board does not model yet is logged
# (-d unimp), which is the list of what to model next. The board runs for
# [seconds] and quits through its monitor so the exit counters print.
#
#   usage: CDJ_MODEL=<id> ./scripts/run/boot_main.sh <tag> [seconds]
#
#   CDJ_MODEL   a unit with a profile (default cdj2000nxs2)
#   MAIN_QEMU   the binary; default the one of the build for the model's CPU
#               (QEMU_BUILD, QEMU_EB_BUILD, QEMU_M68K_BUILD)
#   LOGDIR      where <tag>.main.log goes (default /tmp)
#   QEMU_D      the -d list (default unimp,guest_errors)
#   ICOUNT      -icount value, for a run that repeats instruction for instruction
#   MAIN_ARGS   extra qemu options, split on spaces (a USB stick, for one)
#   FLASH       a NOR flash image (default none: the flash reads erased)
#   MAIN_BOOT   flash: reset into the bootloader in FLASH instead of loading
#               main_unpacked.bin (the default, kernel, unless the profile's
#               MODEL_MAIN_BOOT says flash; FLASH is then its MODEL_MAIN_FLASH)
#
# The work is done by launcher/boot_main.py.
. "$(dirname "${BASH_SOURCE[0]}")/../cdj_python.sh"
cdj_launcher_script boot_main "$@"
