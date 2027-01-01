# SPDX-License-Identifier: GPL-2.0-or-later
# Sourced by build.sh and start.sh: a fingerprint of the sources compiled into
# the QEMUs (the boards in hw/dj/ and the QEMU patches), stamped into each
# build tree, so start.sh can tell a binary that predates a `git pull`. The
# mixer DSP's runner and the Linux players' guest kernel and stand-in get one
# each, beside them. A phase is one of build.sh's: main, display, m68k, vm or
# runner.
#
#   cdj_build_of <phase>            sets CDJ_TREE / CDJ_BIN / CDJ_SOURCES
#   cdj_source_stamp <dir> [path]   prints the fingerprint of <emulator dir>
#                                   (of those paths in it; default hw/dj hw/patches)
#   cdj_stamp_write <phase>         records it in the phase's build tree
#   cdj_stale_builds <phase>...     prints "<phase> <build tree>" of those that
#                                   are built and older than their sources
#   cdj_guest_stamp <file> <arch>   prints the fingerprint of a guest build's sources
#                                   (<file>: its Image or standin.so)
#   cdj_guest_stale <file> <arch>   true when that file is older than its sources
#   cdj_stale_guest <arch dir>      prints the stale ones of extract/linux/<arch>/

case "$(uname -s)" in
    MINGW* | MSYS* | CYGWIN*) CDJ_DEFAULT_BUILD=/c/qemu-build-mingw CDJ_EXE=.exe ;;
    *)                        CDJ_DEFAULT_BUILD="$HOME/qemu-build" CDJ_EXE="" ;;
esac

cdj_build_of() {
    local main="${QEMU_BUILD:-$CDJ_DEFAULT_BUILD}" exe="$CDJ_EXE"
    CDJ_SOURCES="hw/dj hw/patches"
    case "$1" in
        main)    CDJ_TREE="$main" CDJ_BIN="qemu-system-sh4$exe" ;;
        display) CDJ_TREE="${QEMU_EB_BUILD:-$CDJ_DEFAULT_BUILD-eb}" CDJ_BIN="qemu-system-sh4eb$exe" ;;
        m68k)    CDJ_TREE="${QEMU_M68K_BUILD:-$main-m68k}" CDJ_BIN="qemu-system-m68k$exe" ;;
        vm)      CDJ_TREE="${QEMU_VM_BUILD:-$main-vm}" CDJ_BIN="qemu-system-aarch64$exe" ;;
        runner)  CDJ_TREE="${C66X_JIT_LIBDIR:-$HOME/build/c6x}" CDJ_BIN="c6747run$exe"
                 CDJ_SOURCES="hw/dj/c6x hw/dj/c67x/dsp_edma3.c hw/dj/c67x/dsp_edma3.h" ;;
    esac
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
    [ "$#" -gt 0 ] || set -- hw/dj hw/patches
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
    cdj_build_of "$1"
    # shellcheck disable=SC2086
    cdj_source_stamp "$CDJ_EMU_DIR" $CDJ_SOURCES > "$CDJ_TREE/$CDJ_STAMP_NAME"
}

# A binary with no stamp was built before stamping existed; its sources are
# judged by date instead.
cdj_newer_source() {
    local file=$1
    shift
    [ -n "$(cd "$CDJ_EMU_DIR" && find "$@" -type f -newer "$file" -print 2>/dev/null | head -1)" ]
}

# The emulators share their sources, whose fingerprint is taken once.
cdj_stale_builds() {
    local phase now="" of=""
    for phase in "$@"; do
        cdj_build_of "$phase"
        [ -f "$CDJ_TREE/$CDJ_BIN" ] || continue
        # shellcheck disable=SC2086
        if [ -f "$CDJ_TREE/$CDJ_STAMP_NAME" ]; then
            [ "$of" = "$CDJ_SOURCES" ] || now="$(cdj_source_stamp "$CDJ_EMU_DIR" $CDJ_SOURCES)"
            of="$CDJ_SOURCES"
            [ "$(cat "$CDJ_TREE/$CDJ_STAMP_NAME")" = "$now" ] || echo "$phase $CDJ_TREE"
        elif cdj_newer_source "$CDJ_TREE/$CDJ_BIN" $CDJ_SOURCES; then
            echo "$phase $CDJ_TREE"
        fi
    done
}

# A kernel takes 10-30 minutes, so only what decides the built one counts: the
# release and its SHA-256, the arch's own configuration, and the lines of
# build_kernel.sh that name the compiler or call the kernel's make. Where the
# source is fetched from does not.
cdj_kernel_stamp() {
    (
        cd "$CDJ_EMU_DIR/linux/kernel" || exit
        { grep '^LINUX_' VERSION; cat "$1.config"
          grep -v '^ *#' build_kernel.sh | grep -E 'kmake|toolchain|cross=|CROSS|LLVM|\$obj/\.config'; } |
            tr -d '\r' | cksum | cut -d' ' -f1
    )
}

# The stamps the same kernel got while they covered the whole of VERSION and
# build_kernel.sh: v0.0.16's, then the one after a second download address was
# added. Each row holds for its fingerprint only, so the next change to the
# kernel retires it.
cdj_kernel_stamps_before() {
    case "$1 $2" in
        "arm 4171277642") echo "3377307761 4235138812" ;;
        "arm64 314522835") echo "2165065930 1836160568" ;;
    esac
}

# The sources of the mods' libraries, which are built with the stand-in.
cdj_mod_libraries() {
    (cd "$CDJ_EMU_DIR" && ls mods/*/*/preload.c mods/*/*/*.h 2>/dev/null)
}

cdj_guest_stamp() {
    # shellcheck disable=SC2046
    case "$(basename "$1")" in
        Image) cdj_kernel_stamp "$2" ;;
        *)     cdj_source_stamp "$CDJ_EMU_DIR" linux/standin $(cdj_mod_libraries) ;;
    esac
}

# Stamped as <file>.src.stamp; one without a stamp is judged by date, as above
# (a .stamp from before was taken over the boards' sources, not the file's own).
cdj_guest_stale() {
    local file=$1 arch=$2 now was
    if [ -f "$file.src.stamp" ]; then
        now="$(cdj_guest_stamp "$file" "$arch")" was="$(cat "$file.src.stamp")"
        [ "$was" != "$now" ] || return 1
        [ "$(basename "$file")" = Image ] || return 0
        case " $(cdj_kernel_stamps_before "$arch" "$now") " in *" $was "*) return 1 ;; esac
    elif [ "$(basename "$file")" = Image ]; then
        cdj_newer_source "$file" linux/kernel/VERSION "linux/kernel/$arch.config"
    else
        # shellcheck disable=SC2046
        cdj_newer_source "$file" linux/standin $(cdj_mod_libraries)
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
