# SPDX-License-Identifier: GPL-2.0-or-later
# Sourced, not run. One lock per QEMU source tree.
#
# Every build of a tree starts by syncing the board sources and the patches into
# it. Two syncs at once undo each other: the one that finishes first removes
# the files the other has just installed, because they are not on its own list.
# So the sync (install_machine.sh, hw/patches/apply.sh) runs under this lock, which
# is released when it ends; configure and compile only read the tree and run
# unlocked, so a build waits for another's sync (seconds), not its compile.
#
#   cdj_src_lock <qemu-src>   waits for the lock (CDJ_SRC_LOCK_WAIT seconds,
#                             default 3600), then holds it; nested calls for
#                             the same tree return at once
#   cdj_src_unlock            releases it (a script's exit does too)
#
# The lock is flock(1) on <qemu-src>/.cdj-sync.lock, so it dies with the
# process that holds it. Without flock (macOS has none) it does nothing.
# Builds from separate source trees (QEMU_SRC) never wait for each other.
cdj_src_lock() {
    local src="$1" lock
    command -v flock >/dev/null 2>&1 || return 0
    [ "${CDJ_SRC_LOCKED:-}" = "$src" ] && return 0
    lock="$src/.cdj-sync.lock"
    exec 9>>"$lock"
    if ! flock -n 9; then
        echo "waiting for another build to finish syncing $src ..." >&2
        flock -w "${CDJ_SRC_LOCK_WAIT:-3600}" 9 || {
            echo "gave up waiting for $lock" >&2
            return 1
        }
    fi
    export CDJ_SRC_LOCKED="$src"
}

cdj_src_unlock() {
    [ -n "${CDJ_SRC_LOCKED:-}" ] || return 0
    exec 9>&-
    unset CDJ_SRC_LOCKED
}
