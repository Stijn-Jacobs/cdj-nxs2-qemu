#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Configure and build qemu-system-m68k with the CDJ boards whose model
# profiles set MODEL_MAIN_ARCH=m68k (installed by install_machine.sh).
#
#   usage: scripts/build/build_m68k.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/../cdj_paths.sh"; PROJ="$CDJ_ROOT"
SRC="$PROJ/qemu-src"
if [ -d "$PROJ/qemu-build-eb" ]; then
    DEFAULT_BUILD="$PROJ/qemu-build-m68k"
else
    DEFAULT_BUILD="$HOME/qemu-build-m68k"
fi
BUILD="${QEMU_M68K_BUILD:-$DEFAULT_BUILD}"

[ -d "$SRC/hw/m68k" ] || { echo "no QEMU source at $SRC" >&2; exit 1; }

"$HERE/install_machine.sh" "$SRC"

mkdir -p "$BUILD"
cd "$BUILD"

EXESUF=""
case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*) EXESUF=".exe" ;;
esac

CFG_ARGS="--target-list=m68k-softmmu --disable-werror --disable-docs --disable-tools --disable-libnfs --disable-fuse"
case "$(uname -s)" in
    Darwin)
        CFG_ARGS="$CFG_ARGS --enable-cocoa --enable-coreaudio"
        if [ -z "${QEMU_PYTHON:-}" ]; then
            if [ -x /usr/local/opt/python@3.11/bin/python3.11 ]; then
                export QEMU_PYTHON=/usr/local/opt/python@3.11/bin/python3.11
            elif command -v python3.11 >/dev/null 2>&1; then
                export QEMU_PYTHON="$(command -v python3.11)"
            fi
        fi
        . "$HERE/qemu_python.sh"
        CFG_ARGS="$CFG_ARGS${QEMU_PYTHON_ARG:+ $QEMU_PYTHON_ARG}" ;;
    *)
        if pkg-config --exists gtk+-3.0 2>/dev/null; then
            CFG_ARGS="$CFG_ARGS --enable-gtk"
        fi ;;
esac

need_configure=0
[ -f build.ninja ] || need_configure=1
[ "${QEMU_RECONFIGURE:-0}" = "1" ] && need_configure=1
if [ -f build.ninja ] && [ "$(cat "$SRC/VERSION")" != "$(cat .cdj-qemu-version 2>/dev/null)" ]; then
    echo "QEMU source is $(cat "$SRC/VERSION") -- emptying $BUILD and reconfiguring"
    find . -mindepth 1 ! -path ./cdj-pyvenv ! -path './cdj-pyvenv/*' -delete
    need_configure=1
fi
if [ "$need_configure" = "1" ]; then
    rm -f build.ninja
    # shellcheck disable=SC2086
    "$SRC/configure" $CFG_ARGS
    printf '%s' "$CFG_ARGS" > .cdj-m68k-cfg-args
    cp "$SRC/VERSION" .cdj-qemu-version
fi
. "$HERE/no_werror.sh"
ninja "qemu-system-m68k$EXESUF"

echo
echo "built: $BUILD/qemu-system-m68k$EXESUF"
"$BUILD/qemu-system-m68k$EXESUF" -M help | grep -i cdj || true
