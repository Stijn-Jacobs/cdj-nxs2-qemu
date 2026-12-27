/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * SH7269 compare-match timer, channels 0 and 1.
 *
 *   +0x00 CMSTR    bit n = start channel n
 *   +0x02 CMCSR_0  bit6 CMIE, bit7 CMF, bits1:0 CKS (P0/8, 32, 128, 512)
 *   +0x04 CMCNT_0  up-counter, cleared on the match with CMCOR
 *   +0x06 CMCOR_0  compare value
 *   +0x08..+0x0C   the same for channel 1
 *
 * The counter is kept as the virtual time of the next match, so CMCNT reads
 * live: the XDJ-XZ mixer's scan ISR (0xFFF8504C) times its own work on
 * CMCNT_1 and reprograms CMCOR_1 with what is left of the period.
 *
 * A match is one period after the previous one, however late the timer
 * callback or the handler's CMF clear runs. Without icount the virtual clock
 * is host time and the main loop wakes 2-3.5 ms late on Windows; restarting
 * the period from either of those lost the late part of every tick for good.
 * A match that falls due while CMF is still set is delivered at the
 * handler's clear instead of merged into the pending one.
 *
 * The backlog is capped at CMT_MAX_LAG periods, then the tick slips. 16
 * covers a whole 15.6 ms default Windows timer quantum, the longest ordinary
 * main-loop wakeup gap; a longer stall would replay every RTOS timeout due
 * in it back to back.
 *
 * CMCOR = 0 is a running channel, as on the chip: the count matches on
 * every clock. The mixer starts CMT1 that way (0x1C019874 writes CMCOR_1 = 0
 * and sets CMSTR bit 1) and its first CMI1 sets the real period. A period
 * is never shorter than CMT_MIN_NS, so a channel left at a few counts with
 * CMIE set cannot take the whole host. CMCOR resets to 0xFFFF.
 */
#include "sh7269.h"

#define SH7269_CMT_BASE     0xFFFEC000
#define SH7269_CMI_VECTOR   188         /* CMI0, CMI1 is 189 */
#define CMT_MAX_LAG         16
#define CMT_MIN_NS          10000
#define CMT_CMF             0x80
#define CMT_CMIE            0x40

typedef struct Sh7269Cmt Sh7269Cmt;

typedef struct {
    Sh7269Cmt *cmt;
    unsigned n;
    QEMUTimer *timer;
    uint16_t cmcsr, cmcnt, cmcor;   /* cmcnt: the count while stopped */
    uint64_t next_ns;               /* when the count reaches CMCOR */
} CmtChannel;

struct Sh7269Cmt {
    MemoryRegion iomem;
    Sh7269CmtOptions opt;
    uint16_t cmstr;
    CmtChannel ch[2];
};

static const int cmt_div[4] = { 8, 32, 128, 512 };

static bool cmt_running(CmtChannel *c)
{
    return (c->cmt->cmstr >> c->n) & 1;
}

/* The length of n counts, in virtual ns, at the speed the board asked for. */
static int64_t cmt_ns(CmtChannel *c, int64_t n)
{
    int64_t ns = n * cmt_div[c->cmcsr & 3] * 1000000000LL / SH7269_P0_HZ;
    unsigned pct = c->cmt->opt.speed_pct;

    return pct && pct != 100 ? ns * 100 / pct : ns;
}

static int64_t cmt_period_ns(CmtChannel *c)
{
    int64_t ns = cmt_ns(c, (int64_t)c->cmcor + 1);
    unsigned pct = c->cmt->opt.speed_pct;

    /* A faster tick is floored at 50 us. */
    if (pct && pct != 100 && ns < 50000) {
        ns = 50000;
    }
    return MAX(ns, CMT_MIN_NS);
}

static uint16_t cmt_count(CmtChannel *c)
{
    int64_t left, n;

    if (!cmt_running(c)) {
        return c->cmcnt;
    }
    left = (int64_t)c->next_ns - qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    if (left <= 0) {
        return c->cmcor;
    }
    n = left * c->cmcor / cmt_period_ns(c);
    return c->cmcor - MIN(n, c->cmcor);
}

/* Schedule the next match from a count of `from` now. */
static void cmt_start(CmtChannel *c, uint16_t from)
{
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    int64_t counts = from <= c->cmcor ? c->cmcor - from
                                      : 0x10000 - from + c->cmcor;

    if (!cmt_running(c)) {
        timer_del(c->timer);
        return;
    }
    c->next_ns = now + (from ? cmt_ns(c, counts) : cmt_period_ns(c));
    if (c->cmt->opt.debug) {
        info_report("cmt%u: start cmcor=0x%04x cks=%d from %u, match in "
                    "%" PRId64 " ns", c->n, c->cmcor, c->cmcsr & 3, from,
                    (int64_t)c->next_ns - now);
    }
    timer_mod(c->timer, c->next_ns);
}

static void cmt_raise(CmtChannel *c)
{
    uint16_t vec = SH7269_CMI_VECTOR + c->n;
    uint8_t level = c->n == 0 && c->cmt->opt.cmi0_level
                    ? c->cmt->opt.cmi0_level : sh7269_intc_level(vec);

    if (level) {
        sh7269_irq_raise(vec, level);
    }
}

/* Deliver the match that is due, if CMF is free to take it. */
static void cmt_match(CmtChannel *c)
{
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    int64_t period = cmt_period_ns(c);
    int64_t late = now - (int64_t)c->next_ns;

    if (!cmt_running(c) || late < 0 || (c->cmcsr & CMT_CMF)) {
        return;
    }
    if (late > CMT_MAX_LAG * period) {
        c->next_ns = now;
    }
    c->cmcsr |= CMT_CMF;
    if (c->cmcsr & CMT_CMIE) {
        cmt_raise(c);
    }
    c->next_ns += period;
    if ((int64_t)c->next_ns > now) {
        timer_mod(c->timer, c->next_ns);
    }
}

static void cmt_fire(void *opaque)
{
    cmt_match(opaque);
}

static uint64_t cmt_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269Cmt *s = opaque;
    CmtChannel *c;

    if (off < 2) {
        return s->cmstr;
    }
    if (off >= 0x0E) {
        return 0;
    }
    c = &s->ch[(off - 2) / 6];
    switch ((off - 2) % 6) {
    case 0: return c->cmcsr;
    case 2: return cmt_count(c);
    case 4: return c->cmcor;
    default: return 0;
    }
}

static void cmt_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269Cmt *s = opaque;
    CmtChannel *c;
    unsigned i;

    if (s->opt.debug) {
        info_report("cmt: write +0x%02x = 0x%04x size %u", (unsigned)off,
                    (unsigned)val, size);
    }
    if (off < 2) {
        uint16_t was = s->cmstr;

        for (i = 0; i < 2; i++) {
            s->ch[i].cmcnt = cmt_count(&s->ch[i]);
        }
        s->cmstr = val & 3;
        for (i = 0; i < 2; i++) {
            if ((was ^ s->cmstr) & (1u << i)) {
                cmt_start(&s->ch[i], s->ch[i].cmcnt);
            }
        }
        return;
    }
    if (off >= 0x0E) {
        return;
    }
    c = &s->ch[(off - 2) / 6];
    switch ((off - 2) % 6) {
    case 0: {
        bool cks_changed = (c->cmcsr ^ val) & 3;
        uint16_t count = cmt_count(c);

        /* CMF is write-0-to-clear; the handler's ack drops the request. */
        if (!(val & CMT_CMF)) {
            c->cmcsr &= ~CMT_CMF;
            sh7269_irq_ack(SH7269_CMI_VECTOR + c->n);
        }
        c->cmcsr = (c->cmcsr & CMT_CMF) | (val & 0x7f);
        if (cks_changed) {
            cmt_start(c, count);
        } else {
            cmt_match(c);
        }
        break;
    }
    case 2:
        c->cmcnt = val;
        cmt_start(c, val);
        break;
    case 4: {
        uint16_t count = cmt_count(c);

        c->cmcor = val;
        cmt_start(c, count);
        break;
    }
    }
}

static const MemoryRegionOps cmt_ops = {
    .read = cmt_read,
    .write = cmt_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static const VMStateDescription vmstate_cmt_channel = {
    .name = "sh7269-cmt-channel",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_TIMER_PTR(timer, CmtChannel),
        VMSTATE_UINT16(cmcsr, CmtChannel),
        VMSTATE_UINT16(cmcnt, CmtChannel),
        VMSTATE_UINT16(cmcor, CmtChannel),
        VMSTATE_UINT64(next_ns, CmtChannel),
        VMSTATE_END_OF_LIST()
    }
};

static const VMStateDescription vmstate_cmt = {
    .name = "sh7269-cmt",
    .version_id = 2,
    .minimum_version_id = 2,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT16(cmstr, Sh7269Cmt),
        VMSTATE_STRUCT_ARRAY(ch, Sh7269Cmt, 2, 1, vmstate_cmt_channel,
                             CmtChannel),
        VMSTATE_END_OF_LIST()
    }
};

void sh7269_cmt_init(MemoryRegion *sysmem, const Sh7269CmtOptions *opt)
{
    Sh7269Cmt *s = g_new0(Sh7269Cmt, 1);
    unsigned i;

    s->opt = *opt;
    for (i = 0; i < 2; i++) {
        s->ch[i].cmt = s;
        s->ch[i].n = i;
        s->ch[i].cmcor = 0xffff;
        s->ch[i].timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, cmt_fire, &s->ch[i]);
    }
    vmstate_register_any(NULL, &vmstate_cmt, s);
    memory_region_init_io(&s->iomem, NULL, &cmt_ops, s, "sh7269.cmt", 0x10);
    memory_region_add_subregion(sysmem, SH7269_CMT_BASE, &s->iomem);
}
