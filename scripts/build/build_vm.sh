#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Configure and build qemu-system-aarch64 and qemu-system-arm, the virtual
# machines the Linux players (MODEL_LAUNCH=vm) boot in. Stock QEMU: the board
# sources are not compiled into it, it only shares the source tree with the SH
# emulators.
#
#   usage: scripts/build/build_vm.sh
#   env:   QEMU_VM_BUILD  the build tree (default ~/qemu-build-vm)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/../cdj_paths.sh"; PROJ="$CDJ_ROOT"
SRC="$PROJ/qemu-src"
BUILD="${QEMU_VM_BUILD:-$HOME/qemu-build-vm}"

[ -f "$SRC/configure" ] || { echo "no QEMU source at $SRC" >&2; exit 1; }

mkdir -p "$BUILD"
cd "$BUILD"

EXESUF=""
case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*) EXESUF=".exe" ;;
esac

# The player's screen, touch, sound, eMMC, USB stick and panel are all virtio
# devices on -M virt, which the aarch64 target builds by default. The window
# and the sound are asked for explicitly, as for the SH emulators: Cocoa, Core
# Audio and HVF on macOS; GTK elsewhere, with SDL's audio (WASAPI) on Windows
# and PulseAudio (or PipeWire's pulse server) on Linux, as configure finds them.
CFG_ARGS="--target-list=aarch64-softmmu,arm-softmmu --disable-werror --disable-docs --disable-tools --disable-libnfs --disable-fuse"
case "$(uname -s)" in
    Darwin)
        CFG_ARGS="$CFG_ARGS --enable-cocoa --enable-coreaudio --enable-hvf"
        . "$HERE/qemu_python.sh"
        CFG_ARGS="$CFG_ARGS${QEMU_PYTHON_ARG:+ $QEMU_PYTHON_ARG}" ;;
    MINGW*|MSYS*|CYGWIN*)
        CFG_ARGS="$CFG_ARGS --enable-gtk --enable-sdl" ;;
    *)
        if pkg-config --exists gtk+-3.0 2>/dev/null; then
            CFG_ARGS="$CFG_ARGS --enable-gtk"
        fi ;;
esac

need_configure=0
[ -f build.ninja ] || need_configure=1
[ "${QEMU_RECONFIGURE:-0}" = "1" ] && need_configure=1
if [ -f build.ninja ] && [ "$CFG_ARGS" != "$(cat .cdj-cfg-args 2>/dev/null)" ]; then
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
    # shellcheck disable=SC2086
    "$SRC/configure" $CFG_ARGS
    printf '%s' "$CFG_ARGS" > .cdj-cfg-args
    cp "$SRC/VERSION" .cdj-qemu-version
fi
. "$HERE/no_werror.sh"
ninja "qemu-system-aarch64$EXESUF" "qemu-system-arm$EXESUF"

echo
echo "built: $BUILD/qemu-system-aarch64$EXESUF $BUILD/qemu-system-arm$EXESUF"
echo "accelerators: $("$BUILD/qemu-system-aarch64$EXESUF" -accel help 2>/dev/null | tail -n +2 | tr '\n' ' ')"
echo "audio: $("$BUILD/qemu-system-aarch64$EXESUF" -audiodev help 2>/dev/null | tail -n +2 | tr '\n' ' ')"
