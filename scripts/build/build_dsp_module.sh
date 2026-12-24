#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Build a profile-guided DSP JIT module from your own firmware and install it
# to ~/c14gen/curated[-<model>]/m.so (about half an hour; --help).
#
#   usage: scripts/build/build_dsp_module.sh [--reuse-profile] [--web] [--dry-run] [--preflight]
#
# The work is done by launcher/dsp_build.py, which the packaged program's setup
# runs without bash.
. "$(dirname "${BASH_SOURCE[0]}")/../cdj_python.sh"
cdj_launcher_script dsp_build "$@"
