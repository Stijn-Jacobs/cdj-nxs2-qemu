#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Installs MINGW64 packages in MSYS2, with all they need, from the files that
# msys2_packages.txt names rather than from pacman's lists, which lose them one
# by one. Needs nothing but MSYS2 itself, so it also installs the first Python.
#
#   usage: bash scripts/build/msys2_packages.sh [--yes] <name>...
#              e.g. gcc glib2 gtk3; "all" for everything in the table
#          bash scripts/build/msys2_packages.sh --check
#              asks the servers for every file and, for the packages that still
#              come from MSYS2's own list, looks in that list; installs nothing
#          bash scripts/build/msys2_packages.sh --needs <name>...
#              prints those names and all they need
#
#   --yes  pacman asks nothing (for CI)
#   MSYS2_SERVERS  the addresses to try, in this order, instead of MSYS2's two
#
# A package that is installed in the table's version or a newer one is left as
# it is. The files go into pacman's own cache (pacman -Sc empties it).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TABLE="$HERE/msys2_packages.txt"
SERVERS="${MSYS2_SERVERS:-https://repo.msys2.org/mingw/mingw64 https://mirror.msys2.org/mingw/mingw64}"
CACHE="${MSYS2_CACHE:-/var/cache/pacman/pkg}"
PREFIX=mingw-w64-x86_64-
# What the build takes from the list of MSYS2's own environment, which is not
# being wound down (launcher/prerequisites.py, linux/kernel/build_kernel.sh).
MSYS_LIST=https://repo.msys2.org/msys/x86_64/msys.db
MSYS_PACKAGES="bc bison clang curl diffutils flex gcc git lld llvm make msys2-runtime-devel patch"

rows() { tr -d '\r' < "$TABLE" | grep -v '^#'; }

needs() {
    rows | awk -v want="$*" '
        { need[$1] = $4; order[++n] = $1 }
        END {
            todo = split(want, list, " ")
            for (i = 1; i <= todo; i++) {
                if (list[i] in seen) continue
                if (!(list[i] in need)) { print "no package " list[i] " in msys2_packages.txt" > "/dev/stderr"; exit 1 }
                seen[list[i]] = 1
                if (need[list[i]] != "-") { k = split(need[list[i]], more, ","); for (j = 1; j <= k; j++) list[++todo] = more[j] }
            }
            for (i = 1; i <= n; i++) if (order[i] in seen) print order[i]
        }'
}

file_of() { echo "$PREFIX$1-$2-any.pkg.tar.zst"; }

there() {   # whether one of the servers has the file
    local s
    for s in $SERVERS; do
        curl -fsSIL --retry 3 --retry-delay 5 -o /dev/null "$s/$1" 2>/dev/null && return 0
    done
    return 1
}

check() {
    local name version sum deps gone=0 n=0 list list_names
    command -v zstd >/dev/null || { echo "--check needs zstd, to read MSYS2's list" >&2; return 2; }
    while read -r name version sum deps; do
        n=$((n + 1))
        there "$(file_of "$name" "$version")" && continue
        echo "GONE: $(file_of "$name" "$version") is on none of: $SERVERS" >&2
        gone=$((gone + 1))
    done < <(rows)
    echo "$((n - gone)) of $n files are there"
    list="$(mktemp)"
    if curl -fsSL --retry 3 -o "$list" "$MSYS_LIST"; then
        # An entry is a folder <name>-<version>-<release>/ in the archive.
        list_names="$(zstd -dc "$list" | tar -tf -)"
        for name in $MSYS_PACKAGES; do
            grep -qE "^$name-[^-]+-[^-/]+/\$" <<< "$list_names" && continue
            echo "GONE: MSYS2's own list no longer has $name" >&2
            gone=$((gone + 1))
        done
    else
        echo "GONE: MSYS2's own list, $MSYS_LIST, could not be fetched" >&2
        gone=$((gone + 1))
    fi
    rm -f "$list"
    [ "$gone" = 0 ]
}

fetch() {   # <file> <sha256>: into the cache, from the first server whose file is the right one
    local s
    if [ -f "$CACHE/$1" ] && echo "$2 *$CACHE/$1" | sha256sum -c --quiet - >/dev/null 2>&1; then return 0; fi
    for s in $SERVERS; do
        curl -fsSL --retry 3 --retry-delay 5 -o "$CACHE/$1.part" "$s/$1" || { echo "  not from $s" >&2; continue; }
        if echo "$2 *$CACHE/$1.part" | sha256sum -c --quiet - >/dev/null 2>&1; then
            mv -f "$CACHE/$1.part" "$CACHE/$1"
            return 0
        fi
        echo "  $s has another file under this name (SHA-256 differs)" >&2
    done
    rm -f "$CACHE/$1.part"
    echo "GONE: $1 could not be fetched from: $SERVERS" >&2
    return 1
}

install() {
    local yes="$1" name version sum deps have files=() wanted gone=0
    shift
    if [ "${1:-}" = all ]; then mapfile -t files < <(rows | cut -d' ' -f1); set -- "${files[@]}"; files=(); fi
    wanted=" $(needs "$@" | tr '\n' ' ')"
    mkdir -p "$CACHE"
    while read -r name version sum deps; do
        case "$wanted" in *" $name "*) ;; *) continue ;; esac
        have="$(pacman -Q "$PREFIX$name" 2>/dev/null | cut -d' ' -f2)" || true
        if [ -n "$have" ] && [ "$(vercmp "$have" "$version")" -ge 0 ]; then continue; fi
        echo "$name $version"
        fetch "$(file_of "$name" "$version")" "$sum" || gone=$((gone + 1))
        files+=("$CACHE/$(file_of "$name" "$version")")
    done < <(rows)
    [ "$gone" = 0 ] || { echo "$gone package(s) could not be fetched; nothing was installed" >&2; return 1; }
    [ ${#files[@]} -gt 0 ] || { echo "all installed already"; return 0; }
    pacman -U $yes "${files[@]}"
}

yes=""
if [ "${1:-}" = --yes ]; then yes=--noconfirm; shift; fi
case "${1:-}" in
    --check) check ;;
    --needs) shift; needs "$@" ;;
    ""|-*) sed -n '4,22p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
    *) command -v pacman >/dev/null || { echo "no pacman: run this in the MSYS2 MINGW64 shell" >&2; exit 1; }
       install "$yes" "$@" ;;
esac
