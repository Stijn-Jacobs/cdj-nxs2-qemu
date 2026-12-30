#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Configure and build qemu-system-sh4 with the CDJ-2000NXS2 board, or with
# "vm" qemu-system-aarch64 and qemu-system-arm, the virtual machines the Linux
# players (MODEL_LAUNCH=vm) boot in: stock QEMU from the same source tree, plus
# the imxrt10xx machine (hw/dj/imxrt/) for the players' MCU images; or with
# "m68k" qemu-system-m68k, the ColdFire MAIN of the CDJ-400 (hw/dj/boards/cdj400/).
#
# The source is the untracked QEMU checkout in qemu-src/; the build tree lives
# elsewhere ($QEMU_BUILD) because a DrvFs mount is slow to compile onto.
#
# qemu-src/ is generated: install_machine.sh copies hw/dj/ into it, and every
# successful build regenerates and verifies hw/patches/ so no binary exists that
# the patches do not describe. Never hand-edit hw/patches/.
#
#   usage: scripts/build/build_main.sh [vm | m68k]
#   env:   SKIP_PATCH_REGEN=1  to build without touching hw/patches/
#          QEMU_VM_BUILD       vm's build tree (default ~/qemu-build-vm)
#          QEMU_M68K_BUILD     m68k's build tree (default ~/qemu-build-m68k)
#          CDJ_CCACHE=0        compile without ccache (ccache_cc.sh)
#          QEMU_SRC            the QEMU source tree (default qemu-src/); builds
#                              of one tree take turns syncing it
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/../cdj_paths.sh"; PROJ="$CDJ_ROOT"
SRC="${QEMU_SRC:-$PROJ/qemu-src}"
TARGET="${1:-main}"
case "$TARGET" in
    main) BUILD="${QEMU_BUILD:-$HOME/qemu-build}" ;;
    vm)   BUILD="${QEMU_VM_BUILD:-$HOME/qemu-build-vm}" ;;
    m68k) BUILD="${QEMU_M68K_BUILD:-$HOME/qemu-build-m68k}" ;;
    *)    echo "usage: $0 [vm | m68k]" >&2; exit 2 ;;
esac

[ -f "$SRC/configure" ] || { echo "no QEMU source at $SRC" >&2; exit 1; }

# Refresh the board files from the project copy before every build; the vm
# build takes the imxrt10xx machine from the same tree, and the m68k build the
# CDJ-400 board.
[ -d "$SRC/hw/sh4" ] || { echo "no QEMU source at $SRC" >&2; exit 1; }
"$HERE/install_machine.sh" "$SRC"

missing=""
for t in ninja meson pkg-config flex bison; do
    command -v "$t" >/dev/null || missing="$missing $t"
done
if [ -n "$missing" ] && [ "$(uname -s)" = Darwin ]; then
    cat >&2 <<EOF
missing build tools:$missing

install them with Homebrew:
  brew install ninja meson pkgconf glib pixman
(flex and bison come with the Xcode Command Line Tools: xcode-select --install)
EOF
    exit 3
elif [ -n "$missing" ]; then
    cat >&2 <<EOF
missing build tools:$missing

install them (needs sudo):
  sudo apt-get update
  sudo apt-get install -y build-essential ninja-build meson pkg-config \\
      python3-venv flex bison libglib2.0-dev libpixman-1-dev zlib1g-dev
EOF
    exit 3
fi

mkdir -p "$BUILD"
cd "$BUILD"

# On Windows the targets are qemu-system-*.exe.
EXESUF=""
case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*) EXESUF=".exe" ;;
esac
if [ "$TARGET" = vm ]; then
    TARGETS="aarch64-softmmu,arm-softmmu"
    BINARIES=("qemu-system-aarch64$EXESUF" "qemu-system-arm$EXESUF")
elif [ "$TARGET" = m68k ]; then
    TARGETS="m68k-softmmu"
    BINARIES=("qemu-system-m68k$EXESUF")
else
    TARGETS="sh4-softmmu"
    BINARIES=("qemu-system-sh4$EXESUF")
fi

# Configure runs only once, so a build tree created before a UI library was
# installed keeps its old feature set forever and -display help silently stays
# at "none, dbus". Reconfigure when the requested UI backend is not in the
# existing config, or when QEMU_RECONFIGURE=1 is set.
# --disable-fuse: macFUSE 5 headers broke QEMU 9.1 block/export/fuse.c, and
# nothing here exports block devices.
CFG_ARGS="--target-list=$TARGETS --disable-werror --disable-docs --disable-tools --disable-libnfs --disable-fuse"
# MSYS2 has no libslirp for MINGW64: there the players build without --net.
if [ "$TARGET" = vm ] && { [ -z "${MSYSTEM:-}" ] || pkg-config --exists slirp; }; then
    CFG_ARGS="$CFG_ARGS --enable-slirp"
fi
# Ask explicitly for the UI and sound backends, so a missing dependency fails
# loudly instead of quietly producing a binary with no window or no sound; and
# for the virtual machines, slirp, the network card behind --net. On
# macOS they are Cocoa and Core Audio, which need nothing beyond the SDK, and
# the virtual machines run on HVF. The displays configure would add there when
# Homebrew has their libraries are off: a package would carry those for
# nothing, and Homebrew's SDL2 is a shim that loads SDL3 when it starts. The virtual machines' sound on Windows is
# SDL's (WASAPI).
case "$(uname -s)" in
    Darwin)
        CFG_ARGS="$CFG_ARGS --enable-cocoa --enable-coreaudio --disable-sdl --disable-gtk --disable-spice"
        [ "$TARGET" = vm ] && CFG_ARGS="$CFG_ARGS --enable-hvf"
        # A Python QEMU's configure can use (qemu_python.sh). Only here:
        # elsewhere the host's python3 has always done.
        . "$HERE/qemu_python.sh"
        CFG_ARGS="$CFG_ARGS${QEMU_PYTHON_ARG:+ $QEMU_PYTHON_ARG}" ;;
    MINGW*|MSYS*|CYGWIN*)
        if [ "$TARGET" = vm ]; then
            CFG_ARGS="$CFG_ARGS --enable-gtk --enable-sdl"
        elif pkg-config --exists gtk+-3.0 2>/dev/null; then
            CFG_ARGS="$CFG_ARGS --enable-gtk"
        fi ;;
    *)
        if pkg-config --exists gtk+-3.0 2>/dev/null; then
            CFG_ARGS="$CFG_ARGS --enable-gtk"
        fi ;;
esac

. "$HERE/ccache_cc.sh"
need_configure=0
[ -f build.ninja ] || need_configure=1
[ "${QEMU_RECONFIGURE:-0}" = "1" ] && need_configure=1
if [ -f build.ninja ] && [ "$CFG_ARGS" != "$(cat .cdj-cfg-args 2>/dev/null)" ]; then
    echo "configure flags changed -- reconfiguring"
    need_configure=1
fi
# A tree configured from another QEMU version cannot regenerate itself: its
# pyvenv holds that version's Meson (9.1 bundled 1.2.3, 11.1 needs 1.5), and
# its thin archives name objects the new build never makes. Start it empty,
# except for qemu_python.sh's cdj-pyvenv, which CFG_ARGS already points at.
if [ -f build.ninja ] && [ "$(cat "$SRC/VERSION")" != "$(cat .cdj-qemu-version 2>/dev/null)" ]; then
    echo "QEMU source is $(cat "$SRC/VERSION") -- emptying $BUILD and reconfiguring"
    find . -mindepth 1 ! -path ./cdj-pyvenv ! -path './cdj-pyvenv/*' -delete
    need_configure=1
fi

if [ "$need_configure" = "1" ]; then
    rm -f build.ninja
    # configure clones subprojects (slirp, ...) with git; a global
    # core.autocrlf=true gives them CRLF scripts and meson then fails on them.
    # shellcheck disable=SC2086
    GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.autocrlf GIT_CONFIG_VALUE_0=false \
        "$SRC/configure" $CFG_ARGS
    printf '%s' "$CFG_ARGS" > .cdj-cfg-args
    cp "$SRC/VERSION" .cdj-qemu-version
fi
. "$HERE/no_werror.sh"
ninja "${BINARIES[@]}"

if [ "$TARGET" = vm ]; then
    echo
    echo "built: $BUILD/${BINARIES[0]} $BUILD/${BINARIES[1]}"
    echo "accelerators: $("$BUILD/${BINARIES[0]}" -accel help 2>/dev/null | tail -n +2 | tr '\n' ' ')"
    echo "audio: $("$BUILD/${BINARIES[0]}" -audiodev help 2>/dev/null | tail -n +2 | tr '\n' ' ')"
    exit 0
fi

# Capture what was just built. Done after the build rather than before, so the
# patches describe a tree that actually compiles.
if [ "${SKIP_PATCH_REGEN:-0}" != "1" ]; then
    echo
    "$HERE/../../hw/patches/regen.sh" "$SRC" | tail -2
    if ! "$HERE/../../hw/patches/verify.sh" "$SRC" >/dev/null 2>&1; then
        echo "WARNING: hw/patches/ does not match the tree that was just built." >&2
        echo "         run ./hw/patches/verify.sh to see which file drifted." >&2
    fi
fi

echo
echo "built: $BUILD/${BINARIES[0]}"
"$BUILD/${BINARIES[0]}" -M help | grep -i cdj || true
echo "display backends: $("$BUILD/${BINARIES[0]}" -display help 2>/dev/null \
    | tail -n +2 | tr '\n' ' ')"
