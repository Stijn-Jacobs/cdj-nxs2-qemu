/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The display board's small peripherals: CMT, port F, RSPI and INTC. */
#include "sh7269gui.h"
#include "rspi_link.h"


/*
 * SH7269 compare-match timer, channel 0 only; the firmware's RTOS tick.
 * Channel 1 is never used and is left as plain storage.
 *
 *   +0x00 CMSTR    bit0 = start channel 0
 *   +0x02 CMCSR_0  bit6 CMIE, bit7 CMF, bits1:0 CKS (pclk/8,32,128,512)
 *   +0x04 CMCNT_0  up-counter
 *   +0x06 CMCOR_0  compare value
 *
 * A QEMU timer fires at the CMCOR interval; CMCNT is synthesised on read from
 * the time remaining.
 *
 * CMCNT clears on a match and counts on, so each match is one period after the
 * previous one, however late the timer callback or the handler's CMF clear
 * runs. Without icount the virtual clock is host time and the main loop wakes
 * 2-3.5 ms late on Windows; restarting the period from either of those lost
 * the late part of every tick for good. A match that falls due while CMF is
 * still set is delivered at the handler's clear instead of merged into the
 * pending one: the lateness is the host's, the guest was not slow.
 *
 * The backlog is capped at SH7269_CMT_MAX_LAG periods, then the tick slips.
 * 16 covers a whole 15.6 ms default Windows timer quantum, the longest
 * ordinary main-loop wakeup gap; a longer stall would replay every RTOS
 * timeout due in it back to back, e.g. the link task's ~1000-tick wait.
 */
#define SH7269_CMT_BASE     0xFFFEC000
#define SH7269_CMT_PCLK     33333333    /* peripheral clock, best estimate */
#define SH7269_CMI0_VECTOR  188         /* CMI0, hardware manual table 7.4 */
#define SH7269_CMT_MAX_LAG  16

typedef struct {
    MemoryRegion iomem;
    QEMUTimer *timer;
    SuperHCPU *cpu;
    uint16_t cmstr, cmcsr, cmcnt, cmcor;
    uint64_t period_ns;
    uint64_t next_ns;
} Sh7269Cmt;

static const int cmt_div[4] = { 8, 32, 128, 512 };

static void cmt_rearm(Sh7269Cmt *s)
{
    uint64_t ticks;

    if (!(s->cmstr & 1) || s->cmcor == 0) {
        timer_del(s->timer);
        s->period_ns = 0;
        return;
    }

    ticks = (uint64_t)s->cmcor + 1;
    s->period_ns = ticks * cmt_div[s->cmcsr & 3] * 1000000000ULL / SH7269_CMT_PCLK;
    /*
     * CDJ_GUI_CMT_SPEED=<percent> (default 100): run the RTOS tick faster than
     * the hardware. The firmware uses a 1 ms tick (CMCOR 0x1045) and redraws
     * every ~30 ticks. This speeds up all of the board's timing. The period is
     * floored at 50 us.
     */
    {
        const char *sp = getenv("CDJ_GUI_CMT_SPEED");
        unsigned pct = sp ? (unsigned)strtoul(sp, NULL, 0) : 100;

        if (pct && pct != 100) {
            s->period_ns = s->period_ns * 100 / pct;
            if (s->period_ns < 50000) {
                s->period_ns = 50000;
            }
        }
    }
    if (s->period_ns == 0) {
        s->period_ns = 1000;
    }
    s->next_ns = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + s->period_ns;
    if (getenv("CDJ_GUI_CMT_DEBUG")) {
        info_report("cmt: rearm cmcor=0x%04x cks=%d div=%d period=%llu ns",
                    s->cmcor, s->cmcsr & 3, cmt_div[s->cmcsr & 3],
                    (unsigned long long)s->period_ns);
    }
    timer_mod(s->timer, s->next_ns);
}

/* Deliver the match that is due, if CMF is free to take it. */
static void cmt_match(Sh7269Cmt *s)
{
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    int64_t late = now - (int64_t)s->next_ns;

    if (!s->period_ns || late < 0 || (s->cmcsr & 0x80)) {
        return;
    }
    if (late > SH7269_CMT_MAX_LAG * (int64_t)s->period_ns) {
        s->next_ns = now;
    }

    s->cmcsr |= 0x80;                    /* CMF */
    if (s->cmcsr & 0x40) {               /* CMIE */
        /* CMI0 is vector 188; the firmware sets IPR12 = 0x8000 (level 8).
         * Vector 175 is VFIELD (VDC4), not the timer. */
        sh2a_raise(s->cpu, SH7269_CMI0_VECTOR, 8);
    }

    s->next_ns += s->period_ns;
    if ((int64_t)s->next_ns > now) {
        timer_mod(s->timer, s->next_ns);
    }
}

static void cmt_fire(void *opaque)
{
    Sh7269Cmt *s = opaque;

    if (getenv("CDJ_GUI_CMT_DEBUG")) {
        static int scanned;

        if (!scanned) {
            uint32_t vbr = s->cpu->env.vbr;
            int first = -1, last = -1, n = 0;
            unsigned v;

            scanned = 1;
            for (v = 64; v < 256; v++) {
                uint8_t b[4];
                uint32_t slot;

                physical_memory_read(vbr + v * 4, b, 4);
                slot = ((uint32_t)b[0] << 24) | ((uint32_t)b[1] << 16) |
                       ((uint32_t)b[2] << 8) | b[3];
                if ((slot >= 0x0E500000 && slot < 0x0E600000) ||
                    (slot >= 0xFFF80000 && slot < 0xFFFC0000)) {
                    if (first < 0) {
                        first = v;
                    }
                    last = v;
                    n++;
                }
            }
            info_report("cmt: at first tick, vbr=0x%08x, %d of 192 peripheral "
                        "vectors hold code (first=%d last=%d)",
                        vbr, n, first, last);
        }
    }

    cmt_match(s);
}

static uint64_t cmt_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269Cmt *s = opaque;

    switch (off) {
    case 0x00: return s->cmstr;
    case 0x02: return s->cmcsr;
    case 0x04:
        if (s->period_ns) {
            int64_t left = s->next_ns - qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

            if (left < 0) {
                left = 0;
            }
            return s->cmcor - (uint16_t)((uint64_t)left * s->cmcor / s->period_ns);
        }
        return s->cmcnt;
    case 0x06: return s->cmcor;
    default:   return 0;
    }
}

static void cmt_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269Cmt *s = opaque;

    if (getenv("CDJ_GUI_CMT_DEBUG")) {
        static const char *rn[8] = { "CMSTR", "?", "CMCSR", "?",
                                     "CMCNT", "?", "CMCOR", "?" };
        info_report("cmt: write %-5s (+0x%02x) = 0x%04x size %u",
                    off < 8 ? rn[off] : "?", (unsigned)off,
                    (unsigned)val, size);
    }

    switch (off) {
    case 0x00:
        s->cmstr = val;
        cmt_rearm(s);
        break;
    case 0x02: {
        bool cks_changed = (s->cmcsr ^ val) & 3;

        /* CMF is write-0-to-clear; the handler's ack drops the request. */
        if (!(val & 0x80)) {
            s->cmcsr &= ~0x80;
            sh2a_ack(s->cpu, SH7269_CMI0_VECTOR);
        }
        s->cmcsr = (s->cmcsr & 0x80) | (val & 0x7f);
        if (cks_changed) {
            cmt_rearm(s);
        } else {
            cmt_match(s);
        }
        break;
    }
    case 0x04: s->cmcnt = val; break;
    case 0x06: s->cmcor = val; cmt_rearm(s); break;
    default:   break;
    }
}

static const MemoryRegionOps cmt_ops = {
    .read = cmt_read,
    .write = cmt_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

/*
 * SH7269 Port F. The firmware read-modify-writes PFDR0's low byte
 * (0xFFFE38B7) about 382 times a second. Control and direction registers are
 * storage, data registers read back, and the pin registers read the data
 * masked by the direction. Nothing drives the inputs, so they read 0; reads
 * and writes are counted.
 *
 *   0xFFFE38A4 PFCR5  PFCR4  PFCR3  PFCR2  PFCR1  PFCR0   pin function
 *   0xFFFE38B0 PFIOR1 PFIOR0                               direction, 1 = out
 *   0xFFFE38B4 PFDR1  PFDR0                                data
 *   0xFFFE38B8 PFPR1  PFPR0                                pin state (read-only)
 */
#define SH7269_PORTF_BASE   0xFFFE38A4
#define SH7269_PORTF_SIZE   0x18
#define PORTF_SLOTS         (SH7269_PORTF_SIZE / 2)
#define PORTF_PFIOR1        6
#define PORTF_PFDR1         8
#define PORTF_PFPR1         10

typedef struct {
    MemoryRegion iomem;
    SuperHCPU *cpu;
    uint16_t reg[PORTF_SLOTS];
    unsigned wr[PORTF_SLOTS];
    unsigned rd[PORTF_SLOTS];
    unsigned toggle[2][16];            /* PFDR1/PFDR0 edges per bit */
    uint32_t wpc[PORTF_SLOTS][2];      /* the first two writers of each */
    Notifier exit;
} Sh7269PortF;

static Sh7269PortF *portf;

static const char *portf_name(unsigned slot)
{
    static const char *n[PORTF_SLOTS] = {
        "PFCR5", "PFCR4", "PFCR3", "PFCR2", "PFCR1", "PFCR0",
        "PFIOR1", "PFIOR0", "PFDR1", "PFDR0", "PFPR1", "PFPR0",
    };
    return slot < PORTF_SLOTS ? n[slot] : "?";
}

static uint16_t portf_slot_read(Sh7269PortF *s, unsigned slot)
{
    s->rd[slot]++;
    if (slot >= PORTF_PFPR1) {
        /* An output pin reads its data bit; an undriven input reads 0. */
        unsigned i = slot - PORTF_PFPR1;

        return s->reg[PORTF_PFDR1 + i] & s->reg[PORTF_PFIOR1 + i];
    }
    return s->reg[slot];
}

static void portf_slot_write(Sh7269PortF *s, unsigned slot, uint16_t val)
{
    uint32_t pc = s->cpu ? (uint32_t)s->cpu->env.pc : 0;
    unsigned k;

    if (slot >= PORTF_PFPR1) {
        return;                         /* PFPRn is read-only */
    }
    if (slot == PORTF_PFDR1 || slot == PORTF_PFDR1 + 1) {
        uint16_t changed = s->reg[slot] ^ val;

        for (k = 0; k < 16; k++) {
            if (changed & (1u << k)) {
                s->toggle[slot - PORTF_PFDR1][k]++;
            }
        }
    }
    for (k = 0; k < ARRAY_SIZE(s->wpc[slot]); k++) {
        if (s->wpc[slot][k] == pc) {
            break;
        }
        if (!s->wpc[slot][k]) {
            s->wpc[slot][k] = pc;
            break;
        }
    }
    s->wr[slot]++;
    s->reg[slot] = val;
}

static uint64_t portf_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269PortF *s = opaque;
    unsigned slot = (unsigned)off / 2;

    if (slot >= PORTF_SLOTS) {
        return 0;
    }
    switch (size) {
    case 1:
        /* big-endian: the even offset is the high byte of the register */
        return (portf_slot_read(s, slot) >> ((off & 1) ? 0 : 8)) & 0xFF;
    case 4:
        if (slot + 1 < PORTF_SLOTS) {
            return ((uint32_t)portf_slot_read(s, slot) << 16) |
                   portf_slot_read(s, slot + 1);
        }
        return (uint32_t)portf_slot_read(s, slot) << 16;
    default:
        return portf_slot_read(s, slot);
    }
}

static void portf_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269PortF *s = opaque;
    unsigned slot = (unsigned)off / 2;

    if (slot >= PORTF_SLOTS) {
        return;
    }
    switch (size) {
    case 1: {
        uint16_t cur = s->reg[slot];
        uint16_t v = (off & 1)
            ? (uint16_t)((cur & 0xFF00) | (val & 0xFF))
            : (uint16_t)((cur & 0x00FF) | ((val & 0xFF) << 8));

        portf_slot_write(s, slot, v);
        break;
    }
    case 4:
        portf_slot_write(s, slot, (uint16_t)(val >> 16));
        if (slot + 1 < PORTF_SLOTS) {
            portf_slot_write(s, slot + 1, (uint16_t)val);
        }
        break;
    default:
        portf_slot_write(s, slot, (uint16_t)val);
        break;
    }
}

static const MemoryRegionOps portf_ops = {
    .read = portf_read,
    .write = portf_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static void portf_dump(Notifier *n, void *unused)
{
    Sh7269PortF *s = container_of(n, Sh7269PortF, exit);
    unsigned slot, k;

    for (slot = 0; slot < PORTF_SLOTS; slot++) {
        if (!s->rd[slot] && !s->wr[slot]) {
            continue;
        }
        info_report("portf: %-6s = 0x%04x  reads=%u writes=%u  writers 0x%08x"
                    " 0x%08x", portf_name(slot), s->reg[slot], s->rd[slot],
                    s->wr[slot], s->wpc[slot][0], s->wpc[slot][1]);
    }
    for (slot = 0; slot < 2; slot++) {
        char line[16 * 12 + 1];
        int p = 0;

        for (k = 0; k < 16; k++) {
            if (s->toggle[slot][k]) {
                p += snprintf(line + p, sizeof(line) - p, "bit%u:%u ", k,
                              s->toggle[slot][k]);
            }
        }
        if (p) {
            info_report("portf: %s edges  %s",
                        portf_name(PORTF_PFDR1 + slot), line);
        }
    }
}

static const VMStateDescription vmstate_portf = {
    .name = "sh7269-portf",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT16_ARRAY(reg, Sh7269PortF, PORTF_SLOTS),
        VMSTATE_END_OF_LIST()
    }
};

void portf_init(MemoryRegion *sysmem, SuperHCPU *cpu)
{
    Sh7269PortF *s;

    if (getenv("CDJ_GUI_PORTF_OFF")) {
        return;                         /* leave it unimplemented */
    }
    s = g_new0(Sh7269PortF, 1);
    s->cpu = cpu;
    portf = s;
    vmstate_register_any(NULL, &vmstate_portf, s);
    memory_region_init_io(&s->iomem, NULL, &portf_ops, s, "sh7269.portf",
                          SH7269_PORTF_SIZE);
    /* priority 1: the sh7269.cpg unimplemented region covers this range */
    memory_region_add_subregion_overlap(sysmem, SH7269_PORTF_BASE,
                                        &s->iomem, 1);
    s->exit.notify = portf_dump;
    qemu_add_exit_notifier(&s->exit);
}

static const VMStateDescription vmstate_cmt = {
    .name = "sh7269-cmt",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_TIMER_PTR(timer, Sh7269Cmt),
        VMSTATE_UINT16(cmstr, Sh7269Cmt),
        VMSTATE_UINT16(cmcsr, Sh7269Cmt),
        VMSTATE_UINT16(cmcnt, Sh7269Cmt),
        VMSTATE_UINT16(cmcor, Sh7269Cmt),
        VMSTATE_UINT64(period_ns, Sh7269Cmt),
        VMSTATE_UINT64(next_ns, Sh7269Cmt),
        VMSTATE_END_OF_LIST()
    }
};

void cmt_init(MemoryRegion *sysmem, SuperHCPU *cpu)
{
    Sh7269Cmt *s;

    /* CDJ_GUI_CMT_OFF=1 leaves the timer unimplemented (no RTOS tick). */
    if (getenv("CDJ_GUI_CMT_OFF")) {
        create_unimplemented_device("sh7269.cmt", SH7269_CMT_BASE, 0x1000);
        return;
    }

    s = g_new0(Sh7269Cmt, 1);

    s->cpu = cpu;
    s->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, cmt_fire, s);
    vmstate_register_any(NULL, &vmstate_cmt, s);
    memory_region_init_io(&s->iomem, NULL, &cmt_ops, s, "sh7269.cmt", 0x10);
    memory_region_add_subregion(sysmem, SH7269_CMT_BASE, &s->iomem);
}


/* RSPI channel 1: register storage only; the data moves via the DMAC. */
#define SH7269_RSPI_BASE    0xE800E800

typedef struct {
    MemoryRegion iomem;
    uint8_t reg[0x100];
} Sh7269Rspi;

static uint64_t rspi_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269Rspi *s = opaque;
    uint64_t v = 0;
    unsigned i;

    for (i = 0; i < size; i++) {
        v = (v << 8) | s->reg[(off + i) & 0xff];
    }

    if (getenv("CDJ_GUI_SPI_DEBUG")) {
        static unsigned n;

        if (n++ < 100000) {
            info_report("rspi: read  +0x%02x size %u -> 0x%0*llx",
                        (unsigned)off, size, size * 2,
                        (unsigned long long)v);
        }
    }
    return v;
}

static void rspi_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269Rspi *s = opaque;
    unsigned i;

    for (i = 0; i < size; i++) {
        s->reg[(off + size - 1 - i) & 0xff] = val >> (8 * i);
    }

    if (getenv("CDJ_GUI_SPI_DEBUG")) {
        static unsigned n;

        if (n++ < 100000) {
            info_report("rspi: write +0x%02x size %u = 0x%0*llx",
                        (unsigned)off, size, size * 2,
                        (unsigned long long)val);
        }
    }
}

static const MemoryRegionOps rspi_ops = {
    .read = rspi_read,
    .write = rspi_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static const VMStateDescription vmstate_rspi = {
    .name = "sh7269-rspi",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT8_ARRAY(reg, Sh7269Rspi, 0x100),
        VMSTATE_END_OF_LIST()
    }
};

static Sh7269Rspi *rspi1;

/*
 * How long the RSPI takes to clock `words` SPDR accesses, from what the
 * firmware has programmed: SPBR +0x0A, SPCKD +0x0C, SSLND +0x0D, SPND +0x0E,
 * SPCMD0 +0x10. MAIN's end of the link waits the same time.
 *
 * CDJ_SPILINK_WIRE=0 (read by both boards): no wire time, as this model was
 * before. A recorded link has none either: the recording already carries the
 * pace it was taken at.
 */
int64_t rspi_xfer_ns(uint32_t words)
{
    const uint8_t *r = rspi1->reg;
    static int on = -1;

    if (on < 0) {
        const char *e = getenv("CDJ_SPILINK_WIRE");

        on = !e || strcmp(e, "0") != 0;
    }
    if (!on || !qemu_chr_fe_backend_connected(&spilink.chr)) {
        return 0;
    }
    return words * cdj_rspi_word_ns(r[0x0A], r[0x10] << 8 | r[0x11],
                                    r[0x0C], r[0x0D], r[0x0E]);
}

void rspi_init(MemoryRegion *sysmem)
{
    Sh7269Rspi *s = g_new0(Sh7269Rspi, 1);

    rspi1 = s;
    vmstate_register_any(NULL, &vmstate_rspi, s);
    memory_region_init_io(&s->iomem, NULL, &rspi_ops, s, "sh7269.rspi", 0x100);
    memory_region_add_subregion(sysmem, SH7269_RSPI_BASE, &s->iomem);
}


/*
 * INTC at 0xFFFE0800, as plain storage so the firmware's read-modify-writes
 * of the IPRs (IPR10 = 0x0555 for VDC4, IPR12 = 0x8000 for CMI0) read back.
 * Interrupt delivery does not consult these.
 */
#define SH7269_INTC_BASE    0xFFFE0800
#define SH7269_INTC_SIZE    0x800

typedef struct {
    MemoryRegion iomem;
    uint8_t reg[SH7269_INTC_SIZE];
} Sh7269Intc;

static uint64_t intc_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269Intc *s = opaque;
    uint64_t v = 0;
    unsigned i;

    for (i = 0; i < size; i++) {
        v = (v << 8) | s->reg[(off + i) & (SH7269_INTC_SIZE - 1)];
    }
    return v;
}

static void intc_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269Intc *s = opaque;
    unsigned i;

    for (i = 0; i < size; i++) {
        s->reg[(off + size - 1 - i) & (SH7269_INTC_SIZE - 1)] = val >> (8 * i);
    }
}

static const MemoryRegionOps intc_ops = {
    .read = intc_read,
    .write = intc_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static const VMStateDescription vmstate_intc = {
    .name = "sh7269-intc",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT8_ARRAY(reg, Sh7269Intc, SH7269_INTC_SIZE),
        VMSTATE_END_OF_LIST()
    }
};

void intc_init(MemoryRegion *sysmem)
{
    Sh7269Intc *s = g_new0(Sh7269Intc, 1);

    vmstate_register_any(NULL, &vmstate_intc, s);
    memory_region_init_io(&s->iomem, NULL, &intc_ops, s, "sh7269.intc",
                          SH7269_INTC_SIZE);
    /* priority 1: the CPG stub (0xFFFE0000 + 0x8000) covers this range */
    memory_region_add_subregion_overlap(sysmem, SH7269_INTC_BASE, &s->iomem, 1);
}
