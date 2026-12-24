#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Build the guest kernel the Linux players boot in their virtual machine:
# kernel.org's pinned release (VERSION), the architecture's defconfig with
# <arch>.config merged over it. On Linux with a cross gcc (or LLVM=1); on
# Windows in MSYS2 with its msys clang, lld and llvm (the POSIX ones, not
# mingw64's: the kernel's host programs are POSIX programs); on macOS with
# Homebrew's llvm, lld and make.
#
#   usage: linux/kernel/build_kernel.sh <arch> <build dir> <Image>
#
#   arch       arm64 or arm
#   build dir  where the source is unpacked and built (about 3.5 GB); kept, so
#              a second run only rebuilds what changed. The kernel's tree has
#              file names that differ only in case: on Windows the folder is
#              made case-sensitive (NTFS, a new folder), on macOS the tree goes
#              into a case-sensitive disk image in it
#   Image      where the kernel image goes; its .config goes beside it as kernel.config
#   exit:      3 when a build tool is not installed
#   env:       CROSS_COMPILE (default aarch64-linux-gnu-), LLVM=1 (clang
#              instead, Linux), JOBS (default: all CPUs)
set -euo pipefail
K="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$K/VERSION"
[ "$#" -eq 3 ] || { sed -n '/^#   usage:/,/^#   env:/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' >&2; exit 2; }
arch=$1 build=$2 image=$3
case "$arch" in
    arm64) cross=aarch64-linux-gnu- boot=arch/arm64/boot/Image emulation=aarch64linux ;;
    # QEMU loads a 32-bit kernel that is not a zImage at the wrong offset.
    arm) cross=arm-linux-gnueabihf- boot=arch/arm/boot/zImage emulation=armelf_linux_eabi ;;
    *) echo "no kernel config for guest arch '$arch'" >&2; exit 2 ;;
esac
toolchain=(CROSS_COMPILE="${CROSS_COMPILE:-$cross}")
compilers=("${CROSS_COMPILE:-$cross}gcc")
make="make"
case "$(uname -s)" in
    MINGW* | MSYS* | CYGWIN*)
        host=windows
        PATH="/usr/bin:$PATH"
        # MSYS2 makes a symbolic link as a copy of its target by default (the
        # build's source link would copy the whole tree); these links are
        # real ones to every MSYS2 program, which the whole build is.
        export MSYS=winsymlinks:sys
        LLVM=1 ;;
    Darwin)
        host=macos
        # Keg-only in Homebrew, so not on PATH; the kernel needs GNU make 4.
        brew="$(brew --prefix)"
        PATH="$brew/opt/llvm/bin:$brew/opt/lld/bin:$PATH"
        make=gmake
        LLVM=1 ;;
    *) host=linux ;;
esac
if [ "${LLVM:-0}" = 1 ]; then
    toolchain=(LLVM=1)
    compilers=(clang ld.lld llvm-objcopy llvm-nm llvm-ar)
fi
if [ "$host" = windows ]; then
    # MSYS2's lld links for Windows (its MinGW driver) unless it is given
    # "-m <emulation>" as two arguments; the kernel spells it -m<emulation>.
    toolchain+=("LD=ld.lld -m $emulation")
fi
missing=""
for tool in "$make" flex bison bc curl "${compilers[@]}"; do
    command -v "$tool" >/dev/null || missing="$missing $tool"
done
if [ -n "$missing" ]; then
    case "$host" in
        windows) install="pacman -S --needed clang lld llvm gcc bc flex bison make curl" ;;
        macos) install="brew install llvm lld make" ;;
        *) install="sudo apt-get install -y gcc-${cross%-} flex bison bc curl make" ;;
    esac
    echo "build_kernel: not installed:$missing" >&2
    echo "install them:  $install" >&2
    exit 3
fi
sha256() {
    if [ "$host" = macos ]; then shasum -a 256 -c --quiet; else sha256sum -c --quiet; fi
}

tree="$build"
if [ "$host" = windows ] && [ ! -d "$build" ]; then
    mkdir -p "$build"
    # Inherited by every folder made inside it afterwards.
    fsutil.exe file setCaseSensitiveInfo "$(cygpath -w "$build")" enable >/dev/null ||
        { echo "build_kernel: cannot make $build case-sensitive (it must be a new folder on NTFS)" >&2; exit 1; }
fi
mkdir -p "$build"
hostcflags=()
if [ "$host" = macos ]; then
    tree="$build/volume"
    attach() {
        [ -f "$build/linux.sparseimage" ] ||
            hdiutil create -quiet -size 8g -type SPARSE -fs "Case-sensitive APFS" -volname cdj-linux "$build/linux"
        hdiutil attach -quiet -nobrowse -mountpoint "$tree" "$build/linux.sparseimage"
    }
    mkdir -p "$tree"
    # A run that was killed leaves the image attached, and a second attach fails.
    hdiutil detach -quiet "$tree" 2>/dev/null || true
    attach
    trap 'hdiutil detach -quiet "$tree"' EXIT
    # A source tree left half-unpacked (a full disk, a killed run) is more than
    # rm -rf can always clear inside the image; a new image is quicker anyway.
    if [ -d "$tree/linux-$LINUX_VERSION" ] && [ ! -f "$tree/linux-$LINUX_VERSION/.cdj-unpacked" ]; then
        echo "== starting over in a new disk image: the last unpack did not finish"
        hdiutil detach -quiet "$tree" || hdiutil detach -quiet -force "$tree"
        rm "$build/linux.sparseimage"
        attach
    fi
    # The host programs (modpost, sorttable) include <elf.h> and
    # <byteswap.h>, which macOS does not have: musl's elf.h (MIT), pinned,
    # and byteswap.h's three functions as clang builtins.
    inc="$build/host-include"
    if [ ! -f "$inc/elf.h" ]; then
        mkdir -p "$inc"
        curl -fsSL --connect-timeout 20 -o "$inc/elf.h.part" "$MUSL_ELF_H_URL" ||
            curl -fsSL -o "$inc/elf.h.part" "$MUSL_ELF_H_MIRROR"
        echo "$MUSL_ELF_H_SHA256  $inc/elf.h.part" | sha256
        mv "$inc/elf.h.part" "$inc/elf.h"
        printf '#define bswap_16 __builtin_bswap16\n#define bswap_32 __builtin_bswap32\n#define bswap_64 __builtin_bswap64\n' \
            > "$inc/byteswap.h"
    fi
    # macOS's own uuid_t, an array, would shadow the kernel's struct uuid_t
    # in modpost's file2alias.c; its include guards keep it and gethostuuid()
    # out.
    hostcflags=(HOSTCFLAGS="-I$inc -D_UUID_T -D__GETHOSTUUID_H")
fi

src="$tree/linux-$LINUX_VERSION"
obj="$tree/build-$arch"
# Marked once whole: a run stopped while unpacking (a full disk, say) leaves
# a tree with its Makefile but not all of its files.
if [ ! -f "$src/.cdj-unpacked" ]; then
    tarball="$tree/linux-$LINUX_VERSION.tar.xz"
    echo "== fetching Linux $LINUX_VERSION"
    curl -fsSL -o "$tarball" "https://cdn.kernel.org/pub/linux/kernel/v${LINUX_VERSION%%.*}.x/linux-$LINUX_VERSION.tar.xz"
    echo "$LINUX_SHA256  $tarball" | sha256
    rm -rf "$tree"/linux-*.partial-* 2>/dev/null || true
    # What rm cannot clear is moved aside, so the unpack still gets a clean folder.
    rm -rf "$src" 2>/dev/null || mv "$src" "$src.partial-$$"
    tar -xJf "$tarball" -C "$tree"
    rm "$tarball"
    touch "$src/.cdj-unpacked"
fi
kmake() {
    "$make" -C "$src" ARCH="$arch" "${toolchain[@]}" "${hostcflags[@]}" O="$obj" "$@"
}
# Configuring runs a few hundred compiler probes, minutes under MSYS2: only
# when the pinned version or the fragment changed since the last one.
if ! cat "$K/VERSION" "$K/$arch.config" | cmp -s - "$obj/.cdj-configured"; then
    echo "== configuring: defconfig + $arch.config"
    kmake -s defconfig
    # Kconfig takes a symbol's last assignment, so the fragment appended
    # overrides defconfig: what merge_config.sh does, without the GNU sed
    # and readlink it needs, which macOS does not have. Each override is
    # a warning, and expected.
    cat "$K/$arch.config" >> "$obj/.config"
    kmake -s olddefconfig 2>&1 | { grep -v 'override: reassigning to symbol' || true; }
    cat "$K/VERSION" "$K/$arch.config" > "$obj/.cdj-configured"
fi
if [ "$host" = windows ]; then
    # MSYS2's linkers name a host program <name>.exe, and make's own
    # directory cache then finds no <name> for a pattern rule that needs it
    # (crypto's %.asn1.c needs scripts/asn1_compiler): link each to its .exe.
    kmake -s scripts
    find "$obj/scripts" -name '*.exe' | while read -r exe; do ln -sf "$(basename "$exe")" "${exe%.exe}"; done
fi
echo "== building $boot"
kmake -j"${JOBS:-$(getconf _NPROCESSORS_ONLN)}" "${boot##*/}"
mkdir -p "$(dirname "$image")"
cp "$obj/$boot" "$image"
cp "$obj/.config" "$(dirname "$image")/kernel.config"
echo "== $image"
