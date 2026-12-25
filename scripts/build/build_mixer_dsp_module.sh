#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Build the profile-guided JIT module of an all-in-one player's mixer DSP (the
# MODEL_MCU row with a dsp= mark, run by c6747run) from your own firmware and
# install it to ~/c14gen/curated-<model>-mixer/m.so. The generator's options
# are the model's MODEL_MIXER_DSP_GEN_ARGS.
#
#   usage: CDJ_MODEL=<id> scripts/build/build_mixer_dsp_module.sh [--dry-run] [--preflight] [PROFILE_DIR[,PROFILE_DIR...]]
#
# The work is done by launcher/dsp_build.py (--mixer), as for a deck's module.
. "$(dirname "${BASH_SOURCE[0]}")/../cdj_python.sh"
cdj_launcher_script dsp_build --mixer "$@"
