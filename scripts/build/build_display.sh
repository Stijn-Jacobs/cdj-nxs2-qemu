#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Configure and build qemu-system-sh4eb with the SH7269 GUI board.
#
# The GUI board is big-endian, so it is a second binary from a second build
# tree (sh4eb-softmmu); build_main.sh never produces it.
#
#   usage: scripts/build/build_display.sh
#   env:   QEMU_EB_BUILD   the build tree (default ~/qemu-build-eb)
#          QEMU_SRC        the QEMU source tree (default qemu-src/)
#          CDJ_CCACHE=0    compile without ccache (ccache_cc.sh)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/../cdj_paths.sh"; PROJ="$CDJ_ROOT"
SRC="${QEMU_SRC:-$PROJ/qemu-src}"
BUILD="${QEMU_EB_BUILD:-$HOME/qemu-build-eb}"

[ -d "$SRC/hw/sh4" ] || { echo "no QEMU source at $SRC" >&2; exit 1; }

"$HERE/install_machine.sh" "$SRC"

mkdir -p "$BUILD"
cd "$BUILD"

# On Windows the target is qemu-system-sh4eb.exe.
EXESUF=""
case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*) EXESUF=".exe" ;;
esac

CFG_ARGS="--target-list=sh4eb-softmmu --disable-werror --disable-docs --disable-tools --disable-libnfs"
# The display board's window: Cocoa on macOS, GTK elsewhere (see build_main.sh).
case "$(uname -s)" in
    Darwin)
        CFG_ARGS="$CFG_ARGS --enable-cocoa --disable-sdl --disable-gtk --disable-spice"
        # A Python QEMU's configure can use (qemu_python.sh). Only here:
        # elsewhere the host's python3 has always done.
        . "$HERE/qemu_python.sh"
        CFG_ARGS="$CFG_ARGS${QEMU_PYTHON_ARG:+ $QEMU_PYTHON_ARG}" ;;
    *)
        if pkg-config --exists gtk+-3.0 2>/dev/null; then
            CFG_ARGS="$CFG_ARGS --enable-gtk"
        fi ;;
esac

. "$HERE/ccache_cc.sh"
need_configure=0
[ -f build.ninja ] || need_configure=1
[ "${QEMU_RECONFIGURE:-0}" = "1" ] && need_configure=1
if [ -f build.ninja ] && [ "$CFG_ARGS" != "$(cat .cdj-eb-cfg-args 2>/dev/null)" ]; then
    echo "configure flags changed -- reconfiguring"
    need_configure=1
fi
# As in build_main.sh: another QEMU version's tree cannot regenerate itself.
if [ -f build.ninja ] && [ "$(cat "$SRC/VERSION")" != "$(cat .cdj-qemu-version 2>/dev/null)" ]; then
    echo "QEMU source is $(cat "$SRC/VERSION") -- emptying $BUILD and reconfiguring"
    find . -mindepth 1 ! -path ./cdj-pyvenv ! -path './cdj-pyvenv/*' -delete
    need_configure=1
fi
if [ "$need_configure" = "1" ]; then
    rm -f build.ninja
    # As in build_main.sh: subprojects must be cloned without autocrlf.
    # shellcheck disable=SC2086
    GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.autocrlf GIT_CONFIG_VALUE_0=false \
        "$SRC/configure" $CFG_ARGS
    printf '%s' "$CFG_ARGS" > .cdj-eb-cfg-args
    cp "$SRC/VERSION" .cdj-qemu-version
fi
. "$HERE/no_werror.sh"
ninja "qemu-system-sh4eb$EXESUF"

echo
echo "built: $BUILD/qemu-system-sh4eb$EXESUF"
"$BUILD/qemu-system-sh4eb$EXESUF" -M help | grep -i sh7269 || true
