#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Replay-only regeneration of the model's extra regions from a private profile.
# usage: CDJ_MODEL=cdj2000nxs scripts/build/build_dsp_supplement.sh PROFILE OUT
# OUT must be a new directory; generated C and m.so stay there, never in git.
# C66X_JIT_LIBDIR selects the core build; JOBS (default 6) the parallel jobs;
# DSP_SUPPLEMENT_ARGS replaces the model's MODEL_DSP_SUPPLEMENT_ARGS.
# The work is done by launcher/dsp_build.py.
. "$(dirname "${BASH_SOURCE[0]}")/../cdj_python.sh"
cdj_launcher_script dsp_build --supplement "$@"
