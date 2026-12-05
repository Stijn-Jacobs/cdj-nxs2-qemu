/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * patch: one instruction of the player rewritten when it starts. Row args:
 * at=<address> prev=<word before it> old=<word at it> new=<word written>. The
 * site is only written when both words match, so another build of the
 * player, or any other program the stand-in is loaded into, is left alone.
 */
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#include "../standin.h"

static void patch(const StandinRow *row)
{
    long page = sysconf(_SC_PAGESIZE);
    uintptr_t at = standin_arg_ul(row, "at", 0);
    uint32_t *p = (uint32_t *)at;
    char *start = (char *)(at & ~(page - 1));

    /* msync fails on an unmapped page: the stand-in is also in the player's child shells. */
    if (!at || msync(start, page, MS_ASYNC) ||
        p[-1] != (uint32_t)standin_arg_ul(row, "prev", 0) || p[0] != (uint32_t)standin_arg_ul(row, "old", 0)) {
        return;
    }
    mprotect(start, page, PROT_READ | PROT_WRITE | PROT_EXEC);
    *p = standin_arg_ul(row, "new", 0);
    __builtin___clear_cache((char *)p, (char *)(p + 1));
    mprotect(start, page, PROT_READ | PROT_EXEC);
    standin_log("standin %s patched at %#lx\n", row->name, (unsigned long)at);
}

void standin_patch_all(void)
{
    for (int i = 0; i < standin_nrows; i++) {
        if (!strcmp(standin_rows[i].kind, "patch")) {
            patch(&standin_rows[i]);
        }
    }
}
