#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Build the stand-in and the mods' libraries for one guest arch with zig cc, which links against an
# old glibc on any host: the players' root file systems carry glibc 2.2x, and
# a library linked against the host's newer one would not load there.
#
#   usage: linux/standin/build.sh <arch> <standin.so>
#
#   arch   arm64 or arm
#   zig is taken from PATH, else from tools/zig (where ./setup.sh fetches it).
set -euo pipefail
S="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ "$#" -eq 2 ] || { sed -n '/^#   usage:/,/^#   zig is/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' >&2; exit 2; }
arch=$1 out=$2 ldflags=()
case "$arch" in
    arm64) target=aarch64-linux-gnu.2.17 ;;
    # The i.MX6 players: soft-float userland on glibc 2.13, whose loader
    # leaves the PLT of a library linked with BIND_NOW (zig's default) unresolved.
    arm) target=arm-linux-gnueabi.2.13 ldflags=("-Wl,-z,lazy") ;;
    *) echo "no stand-in target for guest arch '$arch'" >&2; exit 2 ;;
esac
if command -v zig >/dev/null; then
    zig=(zig)
elif [ -x "$S/../../tools/zig/zig" ]; then
    zig=("$S/../../tools/zig/zig")
else
    echo "build: no zig (./setup.sh fetches it, or put zig from ziglang.org/download on PATH)" >&2
    exit 3
fi
# Another zig builds other bytes from the same source, and the mods' libraries in the
# tree are compared with a fresh build by the pinned one.
pinned="$(sed -n 's/^VERSION = "\(.*\)"$/\1/p' "$S/../../launcher/zig.py")"
found="$("${zig[@]}" version)"
[ "$found" = "$pinned" ] || echo "build: zig $found, not $pinned: do not put a mod's preload.so of this build in the tree" >&2
mkdir -p "$(dirname "$out")"
# ${ldflags[@]+...}: macOS's bash 3.2 calls an empty array unbound under set -u.
"${zig[@]}" cc -target "$target" -O2 -s -shared -fPIC -Wall -o "$out" ${ldflags[@]+"${ldflags[@]}"} \
    "$S/core.c" "$S"/kinds/*.c -ldl -lpthread -lm
echo "== $out"

# The mods' own libraries for the players of this arch: mods/<mod>/<player>/preload.c
# becomes mods/<mod>-<player>.so beside the stand-in.
E="$S/../.."
for src in "$E"/mods/*/*/preload.c; do
    [ -f "$src" ] || continue
    player="$(basename "$(dirname "$src")")" mod="$(basename "$(dirname "$(dirname "$src")")")"
    family="$(sed -n 's/^MODEL_LINUX_FAMILY=\([a-z0-9-]*\).*/\1/p' "$(PYTHONPATH="$E" python3 -m launcher.units "$player")")"
    grep -q "^MODEL_GUEST_ARCH=$arch\b" "$E/linux/families/$family/family.conf" || continue
    lib="$(dirname "$out")/mods/$mod-$player.so"
    mkdir -p "$(dirname "$lib")"
    "${zig[@]}" cc -target "$target" -O2 -s -shared -fPIC -Wall -o "$lib" ${ldflags[@]+"${ldflags[@]}"} \
        "$src" -ldl -lpthread
    echo "== $lib"
done
