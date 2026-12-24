/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * patch: instructions of the player rewritten when it starts. Row args:
 * at=<address> prev=<word before it> old=<word at it> new=<word>,... (written
 * there and on), which the launcher writes from the row's signature and the
 * player's own file (linux/sites.py). The site is only written when prev and
 * old match, so any other program the stand-in is loaded into is left alone.
 * A mod's row also names its knob (knob=<name>), and is written only while
 * that environment variable is set and not 0.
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
    char list[sizeof(row->args)];
    uint32_t new[sizeof(row->args) / 2];
    int n = 0;
    size_t len;
    char knob[64];
    int mod = standin_arg(row, "knob", knob, sizeof(knob));
    const char *value = mod ? getenv(knob) : NULL;

    if (mod && (!value || !strtol(value, NULL, 0))) {
        return;
    }
    if (standin_arg(row, "new", list, sizeof(list))) {
        for (char *save, *w = strtok_r(list, ",", &save); w; w = strtok_r(NULL, ",", &save)) {
            new[n++] = strtoul(w, NULL, 0);
        }
    }
    len = (char *)(p + n) - start;
    /* msync fails on an unmapped page: the stand-in is also in the player's child shells. */
    if (!at || !n || msync(start, len, MS_ASYNC)) {
        return;
    }
    if (p[-1] != (uint32_t)standin_arg_ul(row, "prev", 0) || p[0] != (uint32_t)standin_arg_ul(row, "old", 0)) {
        if (mod) {
            standin_log("standin %s: not the code the mod was made for at %#lx, left alone\n", row->name,
                        (unsigned long)at);
        }
        return;
    }
    mprotect(start, len, PROT_READ | PROT_WRITE | PROT_EXEC);
    memcpy(p, new, n * sizeof(*p));
    __builtin___clear_cache((char *)p, (char *)(p + n));
    mprotect(start, len, PROT_READ | PROT_EXEC);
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
