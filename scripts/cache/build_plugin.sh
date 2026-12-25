#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Build the cache model (sh_cache.c), a plugin for the MAIN QEMU. QEMU itself
# is not rebuilt; it has to be one with plugin support, the default.
#
#   usage: scripts/cache/build_plugin.sh [output]
#          (default: extract/cache/sh_cache.so; .dylib on macOS, .dll on Windows)
#   env:   QEMU_PLUGIN_H   the folder with qemu-plugin.h, for a machine without
#                          the QEMU source (default qemu-src/include/plugins)
#
# Needs a C compiler, pkg-config and GLib, which building QEMU needs too.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/../cdj_paths.sh"
INC="${QEMU_PLUGIN_H:-$CDJ_ROOT/qemu-src/include/plugins}"
[ -f "$INC/qemu-plugin.h" ] || { echo "no qemu-plugin.h in $INC: run ./build.sh source first" >&2; exit 1; }

case "$(uname -s)" in
    Darwin) EXT=dylib; LINK=(-bundle '-Wl,-undefined,dynamic_lookup') ;;
    MINGW* | MSYS* | CYGWIN*) EXT=dll; LINK=(-shared "${QEMU_BUILD:-/c/qemu-build-mingw}/plugins/libqemu_plugin_api.a") ;;
    *) EXT=so; LINK=(-shared) ;;
esac
OUT="${1:-$CDJ_ROOT/extract/cache/sh_cache.$EXT}"
mkdir -p "$(dirname "$OUT")"

# shellcheck disable=SC2046
${CC:-cc} -O2 -g -std=gnu11 -Wall -Wextra -Wno-unused-parameter -fPIC \
    -I"$INC" $(pkg-config --cflags glib-2.0) \
    "$HERE/sh_cache.c" -o "$OUT" "${LINK[@]}" $(pkg-config --libs glib-2.0)
echo "$OUT"
