# SPDX-License-Identifier: GPL-2.0-or-later
# Sourced by build.sh and start.sh: a fingerprint of the sources compiled into
# the two QEMUs (the boards in hw/dj/ and the QEMU patches), stamped into each
# build tree, so start.sh can tell a binary that predates a `git pull`. The
# Linux players' guest kernel and stand-in get one each, beside them.
#
#   cdj_build_dirs                  sets CDJ_MAIN_BUILD / CDJ_EB_BUILD /
#                                   CDJ_M68K_BUILD / CDJ_EXE
#   cdj_source_stamp <dir> [path]   prints the fingerprint of <emulator dir>
#                                   (of those paths in it; default hw/dj patches)
#   cdj_stamp_write <dir>           records it in a build tree
#   cdj_stale_builds [m68k]         prints the build trees whose stamp differs, of
#                                   the SH emulators or of the ColdFire one
#   cdj_guest_sources <file> <arch> the sources of a guest build's Image or standin.so
#   cdj_guest_stale <file> <arch>   true when that file is older than its sources
#   cdj_stale_guest <arch dir>      prints the stale ones of extract/linux/<arch>/

cdj_build_dirs() {
    case "$(uname -s)" in
        MINGW* | MSYS* | CYGWIN*)
            CDJ_MAIN_BUILD="${QEMU_BUILD:-/c/qemu-build-mingw}"
            CDJ_EB_BUILD="${QEMU_EB_BUILD:-/c/qemu-build-mingw-eb}"
            CDJ_EXE=".exe" ;;
        *)
            CDJ_MAIN_BUILD="${QEMU_BUILD:-$HOME/qemu-build}"
            CDJ_EB_BUILD="${QEMU_EB_BUILD:-$HOME/qemu-build-eb}"
            CDJ_EXE="" ;;
    esac
    CDJ_M68K_BUILD="${QEMU_M68K_BUILD:-$CDJ_MAIN_BUILD-m68k}"
}

# One cksum process over every source file: a process per file takes a minute
# on Windows. Paths are relative, so the stamp does not depend on the checkout.
# In a git checkout only tracked files count (their working copies, so local
# edits still do): untracked strays such as macOS's .DS_Store would otherwise
# change the stamp after every build and ask for a rebuild forever. The paths
# after the tree default to the boards' sources.
cdj_source_files() {
    local tree=$1
    shift
    [ "$#" -gt 0 ] || set -- hw/dj patches
    if git -C "$tree" rev-parse --is-inside-work-tree > /dev/null 2>&1; then
        git -C "$tree" ls-files -z -- "$@"
    else
        ( cd "$tree" && find "$@" -type f ! -path '*/__pycache__/*' ! -name '*.pyc' \
            ! -name '.DS_Store' -print0 )
    fi
}

cdj_source_stamp() {
    ( cd "$1" && cdj_source_files "$@" | LC_ALL=C sort -z | xargs -0 cksum | cksum | cut -d' ' -f1 )
}

CDJ_STAMP_NAME="cdj-source.stamp"

cdj_stamp_write() {
    cdj_source_stamp "$CDJ_EMU_DIR" > "$1/$CDJ_STAMP_NAME"
}

# A tree with a binary but no stamp was built before stamping existed; its
# sources are judged by date instead.
cdj_stale_builds() {
    local now dir bin
    cdj_build_dirs
    now="$(cdj_source_stamp "$CDJ_EMU_DIR")"
    if [ "${1:-}" = m68k ]; then
        set -- "$CDJ_M68K_BUILD:qemu-system-m68k"
    else
        set -- "$CDJ_MAIN_BUILD:qemu-system-sh4" "$CDJ_EB_BUILD:qemu-system-sh4eb"
    fi
    for dir in "$@"; do
        bin="${dir#*:}$CDJ_EXE"; dir="${dir%:*}"
        [ -f "$dir/$bin" ] || continue
        if [ -f "$dir/$CDJ_STAMP_NAME" ]; then
            [ "$(cat "$dir/$CDJ_STAMP_NAME")" = "$now" ] || echo "$dir"
        elif [ -n "$(find "$CDJ_EMU_DIR/hw/dj" "$CDJ_EMU_DIR/patches" -type f -newer "$dir/$bin" -print 2>/dev/null | head -1)" ]; then
            echo "$dir"
        fi
    done
}

# Only the arch's own configuration counts for its kernel, so a change to the
# other arch's does not ask for a 10-30 minute rebuild.
cdj_guest_sources() {
    case "$(basename "$1")" in
        Image) echo "linux/kernel/VERSION linux/kernel/build_kernel.sh linux/kernel/$2.config" ;;
        *)     echo "linux/standin" ;;
    esac
}

# Stamped as <file>.src.stamp; one without a stamp is judged by date, as above
# (a .stamp from before was taken over the boards' sources, not the file's own).
cdj_guest_stale() {
    local file=$1 sources
    sources="$(cdj_guest_sources "$1" "$2")"
    if [ -f "$file.src.stamp" ]; then
        # shellcheck disable=SC2086
        [ "$(cat "$file.src.stamp")" != "$(cdj_source_stamp "$CDJ_EMU_DIR" $sources)" ]
    else
        # shellcheck disable=SC2086
        [ -n "$(cd "$CDJ_EMU_DIR" && find $sources -type f -newer "$file" -print 2>/dev/null | head -1)" ]
    fi
}

cdj_stale_guest() {
    local file
    for file in "$1/Image" "$1/standin.so"; do
        if [ -f "$file" ] && cdj_guest_stale "$file" "$(basename "$1")"; then
            echo "$file"
        fi
    done
}
