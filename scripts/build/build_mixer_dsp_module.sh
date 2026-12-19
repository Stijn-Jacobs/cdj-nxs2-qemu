#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Build the profile-guided JIT module of an all-in-one player's mixer DSP (the
# MODEL_MCU row with a dsp= mark, run by c6747run on CDJ_MIXER_DSP=1), the way
# build_dsp_module.sh builds a deck's. The generator's options are the model's
# MODEL_MIXER_DSP_GEN_ARGS (a model without them has no mixer module). The
# module installs to ~/c14gen/curated-<model>-mixer/m.so with a stamp naming
# the mixer program (python -m launcher dsp-stamp --mixer); CDJ_MIXER_DSP=1
# loads it from there.
#
#   1 core      libc66x.so, which the generator plans against
#   2 profile   the mixer chain runs with no module and writes its profile
#   3 generate  hw/cdj/c6x/tools/dsp_jitgen.py turns the profile into C
#   4 PGO       an instrumented build, a second run with it for the counts,
#               then the build that uses them
#
#   usage: scripts/build/build_mixer_dsp_module.sh [PROFILE_DIR]
#   env:   CDJ_MODEL=<id>   the player (needs MODEL_MIXER_DSP_GEN_ARGS)
#          MIXER_PLAY=<cmd>  a command that runs the mixer chain with the decks
#                  playing (CDJ_MIXER_DSP=1, the player started as usual) for a
#                  few seconds of DSP time and then ends it, so the runner
#                  exits and writes its counts. It runs once to record the
#                  profile (with CDJ_MIXER_DSP_PROFILE=<dir> set), unless
#                  PROFILE_DIR names one already, and once more with
#                  C66X_JIT=<the instrumented module> for the PGO counts.
#          WORK=<dir>      generated C and objects (default extract/dsp-module-<model>-mixer)
#          JOBS=<n>        parallel generator/gcc jobs (default min(6, threads))
#          C66X_JIT_LIBDIR where the DSP core is built (~/build/c6x)
#          DSP_MODULE_DIR=<dir>  install there instead of ~/c14gen/<module>
set -uo pipefail
E="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
. "$E/scripts/cdj_paths.sh"
. "$E/scripts/cdj_model.sh"
cdj_model_load || exit 2
[ -n "${MODEL_MIXER_DSP_GEN_ARGS:-}" ] || { echo "$MODEL_ID has no mixer DSP module (MODEL_MIXER_DSP_GEN_ARGS)" >&2; exit 2; }
C6X="$E/hw/cdj/c6x"
LIBDIR="${C66X_JIT_LIBDIR:-$HOME/build/c6x}"
CURATED=curated-$MODEL_ID-mixer
export CDJ_MODEL="$MODEL_ID"
WORK="${WORK:-$CDJ_ROOT/extract/dsp-module-$MODEL_ID-mixer}"
GEN="$WORK/gen"
OBJ="$WORK/pgo"
DEST="${DSP_MODULE_DIR:-$HOME/c14gen/$CURATED}"
CORES="$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)"
JOBS="${JOBS:-$(( CORES < 6 ? CORES : 6 ))}"
PROF="${1:-$WORK/profile}"
WIN=0
case "$(uname -s)" in MINGW* | MSYS* | CYGWIN*) WIN=1 ;; esac
native() { if [ "$WIN" = 1 ]; then cygpath -m "$1"; else printf '%s' "$1"; fi; }
stage() { printf '\n=== %s  (%s)\n' "$1" "$(date +%H:%M:%S)"; }
die() { echo "FAILED $*"; exit 1; }
t0=$SECONDS

stage "1/4 the core library"
make -C "$C6X" -j"$JOBS" "O=$LIBDIR" "$LIBDIR/libc66x.so" || die "the DSP core did not build"

stage "2/4 profile"
if [ $# -ge 1 ]; then
    echo "using the profile in $PROF"
else
    [ -n "${MIXER_PLAY:-}" ] || die "no profile given and no MIXER_PLAY to record one (see this script header)"
    rm -rf "$PROF" && mkdir -p "$PROF"
    CDJ_MIXER_DSP_PROFILE="$(native "$PROF")" bash -c "$MIXER_PLAY" || die "the recording run failed"
fi
[ -s "$PROF/profile.txt" ] || die "no profile in $PROF: the mixer runner did not exit cleanly"

stage "3/4 generating C from the profile"
rm -rf "$GEN" && mkdir -p "$GEN"
# shellcheck disable=SC2206  # the model's options are words
GEN_ARGS=($MODEL_MIXER_DSP_GEN_ARGS)
python3 "$C6X/tools/dsp_jitgen.py" "$(native "$PROF")" "$(native "$GEN")/m" \
    --lib "$(native "$LIBDIR/libc66x.so")" --no-cc "${GEN_ARGS[@]}" --jobs "$JOBS" || die "the generator failed"
ls "$GEN"/m.*.c > /dev/null 2>&1 || die "the generator wrote no C into $GEN"

stage "4/4 profile-guided build ($JOBS parallel gcc)"
PGO_DIR="$OBJ/prof"
FLAGS=(-O2 -std=gnu11 -fPIC -fvisibility=hidden -ffp-contract=off -frounding-math
       -march=native -w -I "$(native "$C6X")")
build_module() {  # <label> <extra gcc flags...>
    local label="$1"; shift
    echo "+ gcc ${FLAGS[*]} $* -c <each of $GEN/m.*.c>, then gcc -shared -o $OBJ/m.so  ($label)"
    rm -f "$OBJ"/*.o "$OBJ/m.so"
    # Compiled from inside $OBJ with relative object names, so both builds name
    # the same .gcda files.
    ( cd "$OBJ" &&
      for f in "$GEN"/m.*.c; do printf '%s\n' "$(native "$f")"; done |
          xargs -P "$JOBS" -I{} sh -c 'n="${0##*/}"; exec gcc "$@" -c "$0" -o "${n%.c}.o"' {} "${FLAGS[@]}" "$@" &&
      gcc -shared "$@" -o m.so ./*.o )
}
rm -rf "$OBJ" && mkdir -p "$PGO_DIR"
build_module "instrumented" -fprofile-generate -fprofile-update=single "-fprofile-dir=$(native "$PGO_DIR")" ||
    die "the instrumented build failed"
[ -n "${MIXER_PLAY:-}" ] || die "the PGO counts need MIXER_PLAY, a run of the mixer chain with C66X_JIT set"
C66X_JIT="$(native "$OBJ/m.so")" bash -c "$MIXER_PLAY" || die "the training run failed"
n="$(find "$PGO_DIR" -name '*.gcda' | wc -l)"
[ "$n" -gt 0 ] || die "the training run wrote no profile counts"
echo "  $n profile files"
build_module "profiled" -fprofile-use -fprofile-partial-training -fprofile-correction \
    -Wno-missing-profile "-fprofile-dir=$(native "$PGO_DIR")" || die "the profiled build failed"

mkdir -p "$DEST" && rm -f "$DEST/m.stamp" && cp "$OBJ/m.so" "$DEST/m.so.new" && mv -f "$DEST/m.so.new" "$DEST/m.so" ||
    die "the module was not installed"
PYTHONPATH="$(native "$E")" python3 -m launcher dsp-stamp --mixer "$(native "$DEST")" ||
    die "the module was installed but its stamp was not written"
rm -f "$OBJ"/*.o
echo "installed $DEST/m.so in $(( (SECONDS - t0) / 60 )) min; CDJ_MIXER_DSP=1 loads it from now on"
