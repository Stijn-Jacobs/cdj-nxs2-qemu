#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Build everything the decks need on THIS host: the two patched QEMUs (MAIN,
# sh4; display board, sh4eb) and the C66x DSP core library that the run-time
# JIT compiles against. Works from an MSYS2 MINGW64 shell on Windows, on Linux
# and on macOS (Homebrew; the window is Cocoa and the sound Core Audio there).
# ./setup.sh runs these same phases one by one, with progress and logs.
#
#   usage: ./build.sh [phase ...]          (default: all of them, in order)
#   phases: source   fetch QEMU v11.1.2 into qemu-src/ (skipped if it is there;
#                    a tree of another version is moved to qemu-src-<version>)
#           patches  apply hw/patches/ to it (idempotent: applied ones are skipped)
#           main     the MAIN QEMU, qemu-system-sh4 with the CDJ-2000NXS2 board
#                    (applies hw/patches/ first, so a pull's new patches are in)
#           display  the display-board QEMU, qemu-system-sh4eb with the SH7269
#                    (likewise)
#           dsp      the DSP core library, libc66x.so, for the run-time JIT
#           vm       for the Linux players: qemu-system-aarch64 and
#                    qemu-system-arm from the same source (likewise). Not
#                    part of all
#           linux    for the Linux players: the guest kernel of GUEST_ARCH
#                    (arm64, the default, or arm; linux/kernel/) and the
#                    stand-in for their devices (linux/standin/), into
#                    extract/linux/<arch>/. The kernel only when its sources
#                    changed since it was built. Not part of all
#           m68k     qemu-system-m68k with the boards whose profiles set
#                    MODEL_MAIN_ARCH=m68k (the CDJ-400). Not part of all
#           runner   c6747run, which runs a mixer's DSP program, and
#                    pcm_rate, which brings the players' sound to a mixer's
#                    rate, beside libc66x.so. Not part of all
#   exit:   3 when a build tool is not installed (what to install is printed)
#   env:    QEMU_BUILD / QEMU_EB_BUILD   build trees. Windows default
#                                        /c/qemu-build-mingw[-eb]: they must be on
#                                        the same drive as this source, on NTFS.
#                                        Linux and macOS default ~/qemu-build[-eb|-vm].
#           C66X_JIT_LIBDIR              where libc66x.so goes (~/build/c6x)
#           LINUX_BUILD                  the guest kernel's build tree (~/linux-build)
#           GUEST_ARCH                   the linux phase's guest arch (arm64)
#           QEMU_M68K_BUILD              the m68k build tree (~/qemu-build-m68k)
#           JOBS                         parallel make jobs for the DSP library
#
# The C66x DSP is interpreted except where native code has been compiled for
# its hot spots. Without a prepared module the auto-JIT does that during the
# first runs (it needs gcc at run time and libc66x.so from the dsp phase), so
# early sessions run slower than real time while ~/c14gen fills. A curated
# module is built from a recording of your own firmware and is not included.
. "$(dirname "${BASH_SOURCE[0]}")/scripts/cdj_bash.sh"
set -euo pipefail
E="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HERE="$E/scripts"
. "$HERE/cdj_paths.sh"
. "$HERE/build/source_stamp.sh"
CDJ_EMU_DIR="$E"
SRC="${QEMU_SRC:-$CDJ_ROOT/qemu-src}"
QEMU_VERSION=11.1.2
CDJ_NO_TOOLS=3                      # what the build scripts exit with then
# Regenerating hw/patches/ from the tree is a maintainer step, not a build step.
export SKIP_PATCH_REGEN=1

on_windows() {
    case "$(uname -s)" in MINGW* | MSYS* | CYGWIN*) return 0 ;; esac
    return 1
}

phase_source() {
    if [ -d "$SRC/hw/sh4" ]; then
        local old
        old="$(cat "$SRC/VERSION")"
        if [ "$old" = "$QEMU_VERSION" ]; then
            echo "== QEMU source already at $SRC"
            return
        fi
        # A checkout from before a QEMU rebase takes none of the patches. Kept,
        # not deleted, in case it holds edits of its own.
        [ ! -e "$SRC-$old" ] || { echo "$SRC is QEMU $old and $SRC-$old is taken; move one aside" >&2; exit 1; }
        echo "== $SRC is QEMU $old: moving it to $SRC-$old"
        mv "$SRC" "$SRC-$old"
    fi
    echo "== fetching QEMU v$QEMU_VERSION into $SRC"
    # The patches carry LF line endings; a global core.autocrlf=true would
    # check the source out with CRLF and every patch would fail to apply.
    git clone -c core.autocrlf=false --depth 1 --branch "v$QEMU_VERSION" https://gitlab.com/qemu-project/qemu.git "$SRC"
}

phase_patches() {
    # The rebuild start.sh offers after a pull runs no source phase, so a
    # pull that moved QEMU's version is caught here.
    [ "$(cat "$SRC/VERSION" 2>/dev/null)" = "$QEMU_VERSION" ] || phase_source
    echo "== applying hw/patches/"
    bash "$E/hw/patches/apply.sh" "$SRC"
    PATCHED=1
}

phase_main() {
    # A pull can bring new QEMU patches, and the board sources then need them:
    # the rebuild start.sh offers after a pull runs only the emulators' phases.
    [ "${PATCHED:-0}" = 1 ] || phase_patches
    if on_windows; then
        echo "== building the MAIN QEMU (Windows, MSYS2)"
        bash "$E/scripts/build/build_windows.sh" main
    else
        echo "== building the MAIN QEMU ($(uname -s))"
        bash "$E/scripts/build/build_main.sh"
    fi
    cdj_stamp_write main
}

phase_display() {
    [ "${PATCHED:-0}" = 1 ] || phase_patches
    if on_windows; then
        echo "== building the display-board QEMU (Windows, MSYS2)"
        bash "$E/scripts/build/build_windows.sh" eb
    else
        echo "== building the display-board QEMU ($(uname -s))"
        bash "$E/scripts/build/build_display.sh"
    fi
    cdj_stamp_write display
}

phase_dsp() {
    echo "== building the DSP core library for the auto-JIT"
    make -C "$E/hw/dj/c6x" -j"${JOBS:-4}" "O=${C66X_JIT_LIBDIR:-$HOME/build/c6x}" \
        "${C66X_JIT_LIBDIR:-$HOME/build/c6x}/libc66x.so"
}

phase_vm() {
    [ "${PATCHED:-0}" = 1 ] || phase_patches
    # Beside the SH emulators' tree, where the launcher looks for it.
    export QEMU_VM_BUILD="${QEMU_VM_BUILD:-${QEMU_BUILD:+$QEMU_BUILD-vm}}"
    if on_windows; then
        echo "== building the Linux players' QEMU (Windows, MSYS2)"
        bash "$E/scripts/build/build_windows.sh" vm
    else
        echo "== building the Linux players' QEMU ($(uname -s))"
        bash "$E/scripts/build/build_main.sh" vm
    fi
    cdj_stamp_write vm
}

phase_runner() {
    echo "== building the mixer DSP's runner"
    cdj_build_of runner
    if ! command -v make > /dev/null; then
        echo "the mixer DSP's runner needs make and gcc" >&2
        return "$CDJ_NO_TOOLS"
    fi
    make -C "$E/hw/dj/c6x" -j"${JOBS:-4}" "O=$CDJ_TREE" "$CDJ_TREE/c6747run" "$CDJ_TREE/pcm_rate"
    cdj_stamp_write runner
}

phase_linux() {
    local arch="${GUEST_ARCH:-arm64}"
    local out="$CDJ_ROOT/extract/linux/$arch"
    echo "== building the $arch guest kernel and stand-in for the Linux players"
    # The kernel takes 10-30 minutes even when nothing changed, the stand-in seconds.
    if [ ! -f "$out/Image" ] || cdj_guest_stale "$out/Image" "$arch"; then
        local code=0
        bash "$E/linux/kernel/build_kernel.sh" "$arch" "${LINUX_BUILD:-$HOME/linux-build}" "$out/Image" || code=$?
        if [ "$code" = 0 ]; then
            cdj_guest_stamp "$out/Image" "$arch" > "$out/Image.src.stamp"
        elif [ "$code" = "$CDJ_NO_TOOLS" ] && [ -f "$out/Image" ]; then
            echo "== the $arch kernel there is stays in use until those are installed: $out/Image"
        else
            return "$code"
        fi
    else
        echo "== $out/Image is up to date"
    fi
    bash "$E/linux/standin/build.sh" "$arch" "$out/standin.so"
    cdj_guest_stamp "$out/standin.so" "$arch" > "$out/standin.so.src.stamp"
}

phase_m68k() {
    [ "${PATCHED:-0}" = 1 ] || phase_patches
    # Beside the SH emulators' tree, where the launcher looks for it.
    export QEMU_M68K_BUILD="${QEMU_M68K_BUILD:-${QEMU_BUILD:+$QEMU_BUILD-m68k}}"
    if on_windows; then
        echo "== building the CDJ-400's QEMU (Windows, MSYS2)"
        bash "$E/scripts/build/build_windows.sh" m68k
    else
        echo "== building the CDJ-400's QEMU ($(uname -s))"
        bash "$E/scripts/build/build_main.sh" m68k
    fi
    cdj_stamp_write m68k
}

[ "$#" -gt 0 ] || set -- all
for phase in "$@"; do
    case "$phase" in
        all)     phase_source; phase_patches; phase_main; phase_display; phase_dsp ;;
        source)  phase_source ;;
        patches) phase_patches ;;
        main)    phase_main ;;
        display) phase_display ;;
        dsp)     phase_dsp ;;
        vm)      phase_vm ;;
        linux)   phase_linux ;;
        m68k)    phase_m68k ;;
        runner)  phase_runner ;;
        -h | --help) sed -n '/^#   usage:/,/^#           JOBS/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown phase '$phase' (source, patches, main, display, dsp, vm, linux, m68k, runner or all)" >&2; exit 2 ;;
    esac
done

if [ "$*" = all ]; then
    echo
    echo "done. Next: ./setup.sh --skip-build walks you through the firmware, the"
    echo "USB image and your setup; or by hand: scripts/firmware/prepare_firmware.sh"
    echo "--install <C2KNXS2.UPD>, a USB image (docs/setup.md), then ./start.sh (or just ./setup.sh)"
fi
