/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 66AK2G Power Sleep Controller (SPRUHY8I 5.2.2), registers only.
 *
 * A write to PTCMD takes over the next states of a power domain and of the
 * modules in it at once, so PTSTAT never shows a transition under way.
 * Local reset (MDCTL.LRST) needs no command and shows in MDSTAT directly.
 */
#ifndef K2G_PSC_CORE_H
#define K2G_PSC_CORE_H

#include <stdbool.h>
#include <stdint.h>

#define K2G_PSC_DOMAINS     18
#define K2G_PSC_MODULES     32
#define K2G_LPSC_DSP        18

typedef struct K2gPscCore {
    uint32_t pdctl[K2G_PSC_DOMAINS], mdctl[K2G_PSC_MODULES];
    uint32_t pd_on;                     /* one bit per power domain */
    uint8_t state[K2G_PSC_MODULES];     /* 3 enabled, 0 held in reset */
} K2gPscCore;

/* Table 5-473: the domains that are on after reset */
#define K2G_PSC_PD_ON   0x83f3u         /* 0, 1, 4 to 9, 15 */
/* Table 5-474: the modules that are clocked after reset */
#define K2G_PSC_MD_ON   0x080f03e7u     /* 0 to 2, 5 to 9, 16 to 19, 27 */

/* The power domain of a module, the two tables read together. Modules 4 and
 * 5 are named after their domains; 10, 16 and 22 are reserved. */
static inline unsigned k2g_psc_domain(unsigned m)
{
    static const uint8_t domain[K2G_PSC_MODULES] = {
        0, 0, 1, 2, 3, 4, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5,
        6, 7, 8, 9, 10, 11, 11, 12, 13, 14, 14, 15, 0, 0, 0, 0,
    };

    return domain[m];
}

static inline void k2g_psc_reset(K2gPscCore *s)
{
    s->pd_on = K2G_PSC_PD_ON;
    for (unsigned i = 0; i < K2G_PSC_DOMAINS; i++) {
        s->pdctl[i] = K2G_PSC_PD_ON >> i & 1 ? 0x0001b001 : 0x00338000;
    }
    for (unsigned i = 0; i < K2G_PSC_MODULES; i++) {
        s->state[i] = K2G_PSC_MD_ON >> i & 1 ? 3 : 0;
        s->mdctl[i] = 0x100 | s->state[i];
    }
}

/* The module runs: clocked, and neither of its two resets held */
static inline bool k2g_psc_runs(const K2gPscCore *s, unsigned m)
{
    return s->state[m] == 3 && s->mdctl[m] & 0x100 &&
           s->pd_on >> k2g_psc_domain(m) & 1;
}

static inline uint32_t k2g_psc_read(const K2gPscCore *s, uint32_t off)
{
    unsigned i = off >> 2 & 0x1f;

    if (off == 0) {
        return 0x44827a00;                                  /* PID */
    }
    if (off >= 0x200 && off < 0x200 + 4 * K2G_PSC_DOMAINS) {
        return 0x100 | (s->pd_on >> i & 1);                 /* PDSTAT */
    }
    if (off >= 0x300 && off < 0x300 + 4 * K2G_PSC_DOMAINS) {
        return s->pdctl[i];
    }
    if (off >= 0x800 && off < 0x800 + 4 * K2G_PSC_MODULES) {
        /* MDSTAT: clock out, module reset done and off, local reset done,
         * local reset off, state */
        return (s->state[i] == 3 ? 0x1c00 : 0x800) | 0x200 |
               (s->mdctl[i] & 0x100) | s->state[i];
    }
    if (off >= 0xa00 && off < 0xa00 + 4 * K2G_PSC_MODULES) {
        return s->mdctl[i];
    }
    return 0;                                               /* PTSTAT */
}

static inline void k2g_psc_write(K2gPscCore *s, uint32_t off, uint32_t val)
{
    unsigned i = off >> 2 & 0x1f;

    if (off == 0x120) {                                     /* PTCMD */
        for (unsigned d = 0; d < K2G_PSC_DOMAINS; d++) {
            if (!(val >> d & 1)) {
                continue;
            }
            /* domain 0 is always on */
            s->pd_on = (s->pd_on & ~(1u << d)) |
                       (d ? s->pdctl[d] & 1 : 1) << d;
            for (unsigned m = 0; m < K2G_PSC_MODULES; m++) {
                if (k2g_psc_domain(m) == d) {
                    s->state[m] = s->mdctl[m] & 0x1f;
                }
            }
        }
    } else if (off >= 0x300 && off < 0x300 + 4 * K2G_PSC_DOMAINS) {
        s->pdctl[i] = val;
    } else if (off >= 0xa00 && off < 0xa00 + 4 * K2G_PSC_MODULES) {
        s->mdctl[i] = val & 0x1f1f;
    }
}

#endif
