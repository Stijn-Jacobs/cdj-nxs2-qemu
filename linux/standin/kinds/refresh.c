/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * refresh: the display refresh rate the player paces its repaints by,
 * rewritten when it starts. Row args:
 *
 *   at=<address>   the rate, a double in the player's read-only data
 *   hz=<rate>      the value it must hold, so another build is left alone
 *   knob=<name>    the environment variable holding the shortest frame in ms;
 *                  unset or 0 leaves the player's own rate
 *   every=<n>      the player draws on every n-th refresh (default 1)
 *
 * The player reckons that grid from the vsync time the vendor display driver
 * publishes. The virtual machine has no such driver, so the grid is the rate
 * alone, and the rate can be raised to draw more often. A frame shorter than
 * one refresh of the panel is not asked for: there is nothing to show it on.
 */
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#include "../standin.h"

static void refresh(const StandinRow *row)
{
    long page = sysconf(_SC_PAGESIZE);
    double *at = (double *)standin_arg_ul(row, "at", 0);
    char *start = (char *)((uintptr_t)at & ~(page - 1));
    char arg[32], knob[64];
    const char *value;
    double hz, ms;

    if (!standin_arg(row, "hz", arg, sizeof(arg)) || !standin_arg(row, "knob", knob, sizeof(knob))) {
        return;
    }
    hz = strtod(arg, NULL);
    value = getenv(knob);
    ms = value ? strtod(value, NULL) : 0;
    /* msync fails on an unmapped page: the stand-in is also in the player's child shells. */
    if (ms <= 0 || !at || msync(start, page, MS_ASYNC)) {
        return;
    }
    if (*at != hz) {
        standin_log("standin %s: not the rate the mod was made for at %p, left alone\n", row->name, (void *)at);
        return;
    }
    if (ms < 1000 / hz) {
        ms = 1000 / hz;
    }
    mprotect(start, page, PROT_READ | PROT_WRITE);
    *at = 1000.0 * standin_arg_ul(row, "every", 1) / ms;
    mprotect(start, page, PROT_READ);
    standin_log("standin %s: a frame every %.1f ms\n", row->name, ms);
}

void standin_refresh_all(void)
{
    for (int i = 0; i < standin_nrows; i++) {
        if (!strcmp(standin_rows[i].kind, "refresh")) {
            refresh(&standin_rows[i]);
        }
    }
}
