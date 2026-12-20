# SPDX-License-Identifier: GPL-2.0-or-later
# Sourced by build_main.sh and build_display.sh before configure.
#
# When ccache is installed, QEMU is compiled through it: configure records the
# compiler as "ccache cc" and every later ninja run, in that build tree, uses
# it. A rebuild after a branch switch or in a second build tree then costs a
# cache lookup per file instead of a compile. It is picked up by a tree when it
# is configured (a new tree, or QEMU_RECONFIGURE=1); a tree already configured
# without it keeps compiling directly.
#
#   CDJ_CCACHE=0   build without ccache even when it is installed
#   CCACHE_DIR     the cache (default ~/.ccache, 5 GB)
#
# The DSP core is built with -march=native, which ccache keys on the compiler
# command line, not on the CPU: do not share one cache between hosts with
# different CPUs.
if [ "${CDJ_CCACHE:-1}" != 0 ] && command -v ccache >/dev/null 2>&1; then
    export CCACHE_DIR="${CCACHE_DIR:-$HOME/.ccache}"
    # Windows ccache wants a profile folder to find its default cache.
    [ -z "${MSYSTEM:-}" ] || export USERPROFILE="${USERPROFILE:-$HOME}"
    case "${CC:-cc}" in ccache\ *) ;; *) export CC="ccache ${CC:-cc}" ;; esac
    case "${CXX:-c++}" in ccache\ *) ;; *) export CXX="ccache ${CXX:-c++}" ;; esac
    echo "compiling through ccache ($CCACHE_DIR)"
fi
