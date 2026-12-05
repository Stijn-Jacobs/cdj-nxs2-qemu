#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Build the stand-in for one guest arch with zig cc, which links against an
# old glibc on any host: the players' root file systems carry glibc 2.2x, and
# a library linked against the host's newer one would not load there.
#
#   usage: linux/standin/build.sh <arch> <standin.so>
#
#   arch   arm64 or arm
#   zig is taken from PATH, else from Python's ziglang package (pip install
#   ziglang), else on Windows from MSYS2's CLANG64 (pacman -S mingw-w64-clang-x86_64-zig).
set -euo pipefail
S="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ "$#" -eq 2 ] || { sed -n '/^#   usage:/,/^#   zig is/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' >&2; exit 2; }
arch=$1 out=$2 ldflags=()
case "$arch" in
    arm64) target=aarch64-linux-gnu.2.17 ;;
    # The i.MX6 players: soft-float userland on glibc 2.13, whose loader
    # leaves the PLT of a library linked with BIND_NOW (zig's default) unresolved.
    arm) target=arm-linux-gnueabi.2.13 ldflags=(-Wl,-z,lazy) ;;
    *) echo "no stand-in target for guest arch '$arch'" >&2; exit 2 ;;
esac
if command -v zig >/dev/null; then
    zig=(zig)
elif python3 -c 'import ziglang' 2>/dev/null; then
    zig=(python3 -m ziglang)
elif [ -x /clang64/bin/zig.exe ]; then
    zig=(/clang64/bin/zig.exe)
else
    echo "build: no zig (install it: pip install ziglang; brew install zig; on Windows pacman -S mingw-w64-clang-x86_64-zig)" >&2
    exit 1
fi
mkdir -p "$(dirname "$out")"
"${zig[@]}" cc -target "$target" -O2 -s -shared -fPIC -Wall -o "$out" "${ldflags[@]}" \
    "$S/core.c" "$S"/kinds/*.c -ldl -lpthread
echo "== $out"
