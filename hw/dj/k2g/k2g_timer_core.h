/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 66AK2G 64-bit timer (SPRUHY8I 11.17), registers only. Time comes in as a
 * count of input clocks; the timer keeps the moment it last looked.
 *
 * One 64-bit counter, two 32-bit ones, or a 32-bit one behind a 32-bit
 * prescaler. A counter that reaches its period interrupts, and in the
 * continuous modes is 0 one clock later. The watchdog counts as the 64-bit
 * timer does, but its keys and its reset are not here; nor are capture, the
 * timer pins and read-reset.
 */
#ifndef K2G_TIMER_CORE_H
#define K2G_TIMER_CORE_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define K2G_TIMER_NEVER UINT64_MAX

enum { K2G_TIMER_64, K2G_TIMER_UNCHAINED, K2G_TIMER_WATCHDOG,
       K2G_TIMER_CHAINED };

typedef struct K2gTimerHalf {
    uint64_t count;
    uint64_t frac;          /* input clocks towards the next count */
} K2gTimerHalf;

typedef struct K2gTimerCore {
    uint32_t emumgt, gpint, gpdat, prd[2], rel[2], cap[2], tcr, tgcr, wdtcr,
             intctl;
    uint64_t seen;          /* the input clock the counts are for */
    K2gTimerHalf half[2];
} K2gTimerCore;

static inline void k2g_timer_reset(K2gTimerCore *s, uint64_t now)
{
    memset(s, 0, sizeof(*s));
    s->seen = now;
}

static inline unsigned k2g_timer_mode(const K2gTimerCore *s)
{
    return s->tgcr >> 2 & 3;
}

/* 0 off, 1 once, 2 continuous, 3 continuous with period reload */
static inline unsigned k2g_timer_enamode(const K2gTimerCore *s, unsigned h)
{
    if (k2g_timer_mode(s) == K2G_TIMER_UNCHAINED) {
        return s->tgcr >> h & 1 ? s->tcr >> (6 + 16 * h) & 3 : 0;
    }
    return h == 0 && (s->tgcr & 3) == 3 ? s->tcr >> 6 & 3 : 0;
}

static inline bool k2g_timer_wide(const K2gTimerCore *s)
{
    return !(k2g_timer_mode(s) & 1);
}

static inline uint64_t k2g_timer_period(const K2gTimerCore *s, unsigned h)
{
    return k2g_timer_wide(s) ? (uint64_t)s->prd[1] << 32 | s->prd[0]
                             : s->prd[h];
}

/* Input clocks to one count */
static inline uint64_t k2g_timer_div(const K2gTimerCore *s, unsigned h)
{
    switch (k2g_timer_mode(s)) {
    case K2G_TIMER_CHAINED: return (uint64_t)s->prd[1] + 1;
    case K2G_TIMER_UNCHAINED: return h ? (s->tgcr >> 8 & 0xf) + 1 : 1;
    }
    return 1;
}

static inline bool k2g_timer_interrupts(const K2gTimerCore *s, unsigned h)
{
    /* the enable and status bits are Timer Plus features (TGCR.PLUSEN) */
    return !(s->tgcr & 0x10) || s->intctl >> 16 * h & 1;
}

/* One counter, n counts on. Returns whether it reached its period. */
static inline bool k2g_timer_advance(K2gTimerCore *s, unsigned h, uint64_t n)
{
    K2gTimerHalf *t = &s->half[h];
    unsigned mode = k2g_timer_enamode(s, h);
    bool hit = false;

    while (n) {
        uint64_t prd = k2g_timer_period(s, h);
        uint64_t to = prd - t->count;       /* wraps when the count is past */

        if (!k2g_timer_wide(s)) {
            to = (uint32_t)to;
        }
        if (to == 0) {                      /* at the period */
            if (mode == 1) {
                break;                      /* once: it stays there */
            }
            t->count = 0;
            n--;
            if (mode == 2 && prd != UINT64_MAX && n > prd) {
                n %= prd + 1;               /* whole rounds change nothing */
                hit = true;
            }
            continue;
        }
        if (n < to) {
            t->count += n;
            if (!k2g_timer_wide(s)) {
                t->count = (uint32_t)t->count;
            }
            break;
        }
        t->count = prd;
        n -= to;
        hit = prd != 0;
        if (mode == 3) {
            if (k2g_timer_wide(s)) {
                s->prd[0] = s->rel[0];
                s->prd[1] = s->rel[1];
            } else {
                s->prd[h] = s->rel[h];
            }
            /* the counter still goes to 0 on the next clock */
            t->count = k2g_timer_period(s, h);
        }
        if (prd == 0) {
            break;
        }
    }
    return hit;
}

/* Bring the counts up to now. Returns the counters that interrupt. */
static inline unsigned k2g_timer_sync(K2gTimerCore *s, uint64_t now)
{
    uint64_t gone = now - s->seen;
    unsigned irq = 0;

    s->seen = now;
    for (unsigned h = 0; h < 2; h++) {
        K2gTimerHalf *t = &s->half[h];
        uint64_t div = k2g_timer_div(s, h);

        if (!k2g_timer_enamode(s, h)) {
            continue;
        }
        t->frac += gone;
        if (t->frac < div) {
            continue;
        }
        if (k2g_timer_advance(s, h, t->frac / div)) {
            s->intctl |= 2u << 16 * h;
            if (k2g_timer_interrupts(s, h)) {
                irq |= 1u << h;
            }
        }
        t->frac %= div;
    }
    return irq;
}

/* Input clocks from the last sync to the next interrupt */
static inline uint64_t k2g_timer_next(const K2gTimerCore *s)
{
    uint64_t next = K2G_TIMER_NEVER;

    for (unsigned h = 0; h < 2; h++) {
        const K2gTimerHalf *t = &s->half[h];
        uint64_t prd = k2g_timer_period(s, h), div = k2g_timer_div(s, h), to;
        unsigned mode = k2g_timer_enamode(s, h);

        if (!mode || !prd || !k2g_timer_interrupts(s, h) ||
            (mode == 1 && t->count == prd)) {
            continue;
        }
        to = t->count == prd ? prd + 1 : prd - t->count;
        if (!k2g_timer_wide(s) && t->count > prd) {
            to = (uint32_t)to;
        }
        if (to > UINT64_MAX / div) {
            continue;
        }
        to = to * div - t->frac;
        next = to < next ? to : next;
    }
    return next;
}

static inline uint32_t k2g_timer_read(const K2gTimerCore *s, uint32_t off)
{
    switch (off) {
    case 0x00: return 0x4472020c;
    case 0x04:
        /* CLKDIV: the CPU's clock is six times the input's */
        return (s->emumgt & ~0xf0000u) | 6u << 16;
    case 0x08: return s->gpint;
    case 0x0c: return s->gpdat;
    case 0x10: return s->half[0].count;
    case 0x14:
        return k2g_timer_wide(s) ? s->half[0].count >> 32 :
               k2g_timer_mode(s) == K2G_TIMER_CHAINED ? s->half[0].frac :
               s->half[1].count;
    case 0x18: return s->prd[0];
    case 0x1c: return s->prd[1];
    case 0x20: return s->tcr;
    case 0x24:
        return k2g_timer_mode(s) == K2G_TIMER_UNCHAINED ?
               (s->tgcr & ~0xf000u) | (uint32_t)s->half[1].frac << 12 :
               s->tgcr;
    case 0x28: return s->wdtcr;
    case 0x34: return s->rel[0];
    case 0x38: return s->rel[1];
    case 0x3c: return s->cap[0];
    case 0x40: return s->cap[1];
    case 0x44: return s->intctl;
    }
    return 0;
}

/* After k2g_timer_sync */
static inline void k2g_timer_write(K2gTimerCore *s, uint32_t off, uint32_t val)
{
    uint64_t *c = &s->half[0].count;

    switch (off) {
    case 0x04: s->emumgt = val; break;
    case 0x08: s->gpint = val; break;
    case 0x0c: s->gpdat = val; break;
    case 0x10: *c = k2g_timer_wide(s) ? (*c >> 32 << 32 | val) : val; break;
    case 0x14:
        if (k2g_timer_wide(s)) {
            *c = (uint64_t)val << 32 | (uint32_t)*c;
        } else if (k2g_timer_mode(s) == K2G_TIMER_CHAINED) {
            s->half[0].frac = val;
        } else {
            s->half[1].count = val;
        }
        break;
    case 0x18: s->prd[0] = val; break;
    case 0x1c: s->prd[1] = val; break;
    case 0x20: s->tcr = val & 0x3ffe3ffe; break;
    case 0x24: s->tgcr = val & 0xff1f; break;
    case 0x28: s->wdtcr = val & 0xffff7000; break;
    case 0x34: s->rel[0] = val; break;
    case 0x38: s->rel[1] = val; break;
    case 0x3c: s->cap[0] = val; break;
    case 0x40: s->cap[1] = val; break;
    case 0x44:
        s->intctl = (val & 0x00050005) | (s->intctl & 0x000a000a & ~val);
        break;
    }
}

#endif
