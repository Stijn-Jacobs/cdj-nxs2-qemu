/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * SH7269 DMAC at 0xFFFE1000 (manual section 11). Channel n at +n*0x10 as
 * SAR/DAR/TCR/CHCR, the reload set at +0x100+n*0x10 (RSAR/RDAR/RTCR),
 * DMAOR at +0x200, DMARS0-7 at +0x300+n*4 (channel 2n in the low byte,
 * 2n+1 in the high byte).
 *
 * CHCR: DE(0), TE(1), IE(2), TS(4:3) unit size, RS(11:8) request source,
 * SM(13:12)/DM(15:14) address mode (0 fixed, 1 increment, 2 decrement),
 * TEMASK(20), RLDDAR(28), RLDSAR(29).
 *
 * Request sources: RS = 8 selects the DMARS code (MID << 2 | RID) of a
 * peripheral. A peripheral that registered its code moves one unit per
 * request, so the channel runs only while the peripheral asks: the SCIF and
 * RSPI drivers of the XDJ-XZ mixer arm a receive long before the peer
 * clocks its bytes. Everything else (auto request, and DMARS codes nobody
 * registered) runs to the end the moment it is enabled.
 */
#include "sh7269.h"

#define SH7269_DMAC_BASE    0xFFFE1000
#define SH7269_DMAC_SIZE    0x400
#define DMAC_CHANS          16

#define CHCR_DE             0x00000001u
#define CHCR_TE             0x00000002u
#define CHCR_IE             0x00000004u
#define CHCR_RS_DMARS       0x8
#define CHCR_TEMASK         (1u << 20)
#define CHCR_RLDDAR         (1u << 28)
#define CHCR_RLDSAR         (1u << 29)

struct Sh7269Dmac {
    MemoryRegion iomem;
    SuperHCPU *cpu;
    Sh7269DmacBoard board;
    uint32_t sar[DMAC_CHANS];
    uint32_t dar[DMAC_CHANS];
    uint32_t tcr[DMAC_CHANS];
    uint32_t chcr[DMAC_CHANS];
    uint32_t rsar[DMAC_CHANS];
    uint32_t rdar[DMAC_CHANS];
    uint32_t rtcr[DMAC_CHANS];
    uint16_t dmaor;
    uint16_t dmars[8];
    Sh7269DmaPeer peer[256];
    bool busy[DMAC_CHANS];
};

static const unsigned dmac_unit[4] = { 1, 2, 4, 16 };

static uint8_t dmac_dmars(Sh7269Dmac *s, unsigned ch)
{
    return s->dmars[ch / 2] >> ((ch & 1) * 8);
}

static Sh7269DmaPeer *dmac_peer_of(Sh7269Dmac *s, unsigned ch, uint32_t chcr)
{
    Sh7269DmaPeer *p;

    if (((chcr >> 8) & 0xf) != CHCR_RS_DMARS) {
        return NULL;
    }
    p = &s->peer[dmac_dmars(s, ch)];
    return p->ready ? p : NULL;
}

static uint32_t dmac_step(uint32_t a, unsigned mode, unsigned unit)
{
    return mode == 1 ? a + unit : mode == 2 ? a - unit : a;
}

/* Move units one at a time, through the bus, so a peripheral register sees
 * each access. */
static uint32_t dmac_copy_units(Sh7269Dmac *s, uint32_t *sar, uint32_t *dar,
                                uint32_t count, unsigned unit, unsigned sm,
                                unsigned dm)
{
    AddressSpace *as = CPU(s->cpu)->as;
    uint8_t buf[16];
    uint32_t n;

    for (n = 0; n < count; n++) {
        address_space_read(as, *sar, MEMTXATTRS_UNSPECIFIED, buf, unit);
        address_space_write(as, *dar, MEMTXATTRS_UNSPECIFIED, buf, unit);
        *sar = dmac_step(*sar, sm, unit);
        *dar = dmac_step(*dar, dm, unit);
    }
    return count;
}

static bool dmac_is_ram(AddressSpace *as, uint32_t addr)
{
    hwaddr offset, len = 1;

    RCU_READ_LOCK_GUARD();
    return memory_region_is_ram(address_space_translate(as, addr, &offset, &len, false,
                                                        MEMTXATTRS_UNSPECIFIED));
}

/*
 * Memory to memory with an incrementing destination: copy in 64 KB chunks
 * (a fixed source in RAM is a fill, read once). Per-unit bus calls were the
 * hottest path of the NXS2 display's frame blits.
 */
static void dmac_copy_block(Sh7269Dmac *s, uint32_t *sar, uint32_t *dar,
                            uint32_t count, unsigned unit, unsigned sm)
{
    AddressSpace *as = CPU(s->cpu)->as;
    uint64_t total = (uint64_t)count * unit;
    uint32_t chunk_max = 64 * KiB;
    g_autofree uint8_t *big = g_malloc(MIN(total, chunk_max));

    if (sm == 0) {
        uint32_t i, n = (uint32_t)MIN(total, chunk_max);
        uint8_t buf[16];

        address_space_read(as, *sar, MEMTXATTRS_UNSPECIFIED, buf, unit);
        for (i = 0; i < n; i += unit) {
            memcpy(big + i, buf, unit);
        }
    }
    while (total) {
        uint32_t n = (uint32_t)MIN(total, chunk_max);

        if (sm == 1) {
            address_space_read(as, *sar, MEMTXATTRS_UNSPECIFIED, big, n);
            *sar += n;
        }
        address_space_write(as, *dar, MEMTXATTRS_UNSPECIFIED, big, n);
        *dar += n;
        total -= n;
    }
}

static void dmac_finish(Sh7269Dmac *s, unsigned ch, uint32_t chcr,
                        uint32_t sar0, uint32_t dar0, uint32_t sar,
                        uint32_t dar, uint32_t units)
{
    Sh7269DmaXfer x = {
        .ch = ch, .chcr = chcr, .sar0 = sar0, .dar0 = dar0,
        .sar = sar, .dar = dar, .units = units,
        .unit = dmac_unit[(chcr >> 3) & 3],
    };

    s->sar[ch] = sar;
    s->dar[ch] = dar;
    s->tcr[ch] = 0;
    s->chcr[ch] = (s->board.clear_de ? chcr & ~CHCR_DE : chcr) | CHCR_TE;

    /* Reload at DMATCR = 0 (manual figure 11.2); RDMATCR is reloaded with
     * either. */
    if (chcr & CHCR_RLDSAR) {
        s->sar[ch] = s->rsar[ch];
        s->tcr[ch] = s->rtcr[ch];
    }
    if (chcr & CHCR_RLDDAR) {
        s->dar[ch] = s->rdar[ch];
        s->tcr[ch] = s->rtcr[ch];
    }
    if (s->board.done) {
        s->board.done(s->board.opaque, &x);
    }
    if (chcr & CHCR_IE) {
        uint8_t level = s->board.dei_level ? s->board.dei_level
                        : sh7269_intc_level(SH7269_DEI_VECTOR(ch));

        if (level) {
            sh7269_irq_raise(SH7269_DEI_VECTOR(ch), level);
        }
    }
}

/* A channel on a peripheral moves what the peripheral asks for, and ends
 * when its count runs out. */
static void dmac_run_peer(Sh7269Dmac *s, unsigned ch, uint32_t chcr,
                          Sh7269DmaPeer *p)
{
    unsigned unit = dmac_unit[(chcr >> 3) & 3];
    unsigned sm = (chcr >> 12) & 3, dm = (chcr >> 14) & 3;
    uint32_t sar0 = s->sar[ch], dar0 = s->dar[ch], moved = 0, n;

    s->busy[ch] = true;
    while (s->tcr[ch] && (n = MIN(p->ready(p->opaque), s->tcr[ch]))) {
        uint32_t sar = s->sar[ch], dar = s->dar[ch];

        dmac_copy_units(s, &sar, &dar, 1, unit, sm, dm);
        s->sar[ch] = sar;
        s->dar[ch] = dar;
        s->tcr[ch]--;
        moved++;
    }
    s->busy[ch] = false;
    if (!s->tcr[ch] && moved) {
        dmac_finish(s, ch, chcr, sar0, dar0, s->sar[ch], s->dar[ch], moved);
    }
}

void sh7269_dmac_run(Sh7269Dmac *s, unsigned ch)
{
    uint32_t chcr = s->chcr[ch];
    unsigned unit, sm, dm;
    uint32_t sar, dar, count, units = 0;
    Sh7269DmaClaim claim = SH7269_DMA_ENGINE;
    Sh7269DmaPeer *p;

    if (s->board.run_chcr) {
        chcr = s->board.run_chcr(s->board.opaque, ch, chcr);
    }
    /*
     * Manual figure 11.2: a transfer starts only with DE and DME set and TE
     * (and NMIF/AE) clear; TEMASK lets a peripheral-request channel go on
     * past TE.
     */
    p = dmac_peer_of(s, ch, chcr);
    if (!(chcr & CHCR_DE) || !(s->dmaor & 1) ||
        ((chcr & CHCR_TE) && !(p && (chcr & CHCR_TEMASK)))) {
        if (s->board.idle) {
            s->board.idle(s->board.opaque, ch);
        }
        return;
    }
    if (s->busy[ch]) {
        return;
    }
    if (p) {
        dmac_run_peer(s, ch, chcr, p);
        return;
    }

    unit = dmac_unit[(chcr >> 3) & 3];
    sm = (chcr >> 12) & 3;
    dm = (chcr >> 14) & 3;
    sar = s->sar[ch];
    dar = s->dar[ch];
    count = s->tcr[ch];

    if (s->board.claim) {
        claim = s->board.claim(s->board.opaque, ch, chcr, &sar, &dar, &units);
    }
    if (claim == SH7269_DMA_WAIT) {
        s->sar[ch] = sar;
        s->dar[ch] = dar;
        return;
    }
    if (claim == SH7269_DMA_ENGINE) {
        /* A fixed source that is not RAM is a data port: each unit is read. */
        if (count && dm == 1 && (sm == 1 || (sm == 0 && dmac_is_ram(CPU(s->cpu)->as, sar)))) {
            dmac_copy_block(s, &sar, &dar, count, unit, sm);
            units = count;
        } else {
            units = dmac_copy_units(s, &sar, &dar, count, unit, sm, dm);
        }
    }
    dmac_finish(s, ch, chcr, s->sar[ch], s->dar[ch], sar, dar, units);
}

void sh7269_dmac_request(Sh7269Dmac *s, uint8_t dmars)
{
    unsigned ch;

    for (ch = 0; ch < DMAC_CHANS; ch++) {
        if (dmac_dmars(s, ch) == dmars &&
            ((s->chcr[ch] >> 8) & 0xf) == CHCR_RS_DMARS) {
            sh7269_dmac_run(s, ch);
        }
    }
}

static bool dmac_on_code(Sh7269Dmac *s, unsigned ch, uint8_t dmars)
{
    return dmac_dmars(s, ch) == dmars && (s->dmaor & 1) &&
           (s->chcr[ch] & CHCR_DE) &&
           ((s->chcr[ch] >> 8) & 0xf) == CHCR_RS_DMARS;
}

bool sh7269_dmac_selected(Sh7269Dmac *s, uint8_t dmars)
{
    unsigned ch;

    for (ch = 0; ch < DMAC_CHANS; ch++) {
        if (dmac_on_code(s, ch, dmars)) {
            return true;
        }
    }
    return false;
}

uint32_t sh7269_dmac_left(Sh7269Dmac *s, uint8_t dmars)
{
    unsigned ch;

    for (ch = 0; ch < DMAC_CHANS; ch++) {
        if (dmac_on_code(s, ch, dmars)) {
            return s->tcr[ch] * dmac_unit[(s->chcr[ch] >> 3) & 3];
        }
    }
    return 0;
}

uint32_t sh7269_dmac_stream(Sh7269Dmac *s, uint8_t dmars, uint8_t *buf,
                            uint32_t units, unsigned unit, bool to_memory)
{
    uint32_t done = 0, n, sar0, dar0, chcr, *mem;
    unsigned ch, modes = to_memory ? 1 << 2 : 1;    /* DM:SM, 1 increments */

    for (ch = 0; ch < DMAC_CHANS && !dmac_on_code(s, ch, dmars); ch++) {
    }
    if (ch == DMAC_CHANS || s->busy[ch]) {
        return 0;
    }
    mem = to_memory ? &s->dar[ch] : &s->sar[ch];
    while (done < units) {
        chcr = s->chcr[ch];
        if (!s->tcr[ch] || dmac_unit[(chcr >> 3) & 3] != unit ||
            ((chcr >> 12) & 0xf) != modes ||
            ((chcr & CHCR_TE) && !(chcr & CHCR_TEMASK))) {
            break;
        }
        n = MIN(units - done, s->tcr[ch]);
        sar0 = s->sar[ch];
        dar0 = s->dar[ch];
        address_space_rw(CPU(s->cpu)->as, *mem, MEMTXATTRS_UNSPECIFIED,
                         buf + done * unit, (uint64_t)n * unit, to_memory);
        *mem += n * unit;
        s->tcr[ch] -= n;
        done += n;
        if (!s->tcr[ch]) {
            dmac_finish(s, ch, chcr, sar0, dar0, s->sar[ch], s->dar[ch], n);
        }
    }
    return done;
}

void sh7269_dmac_peer(Sh7269Dmac *s, uint8_t dmars, const Sh7269DmaPeer *p)
{
    s->peer[dmars] = *p;
}

uint32_t sh7269_dmac_reg(Sh7269Dmac *s, unsigned ch, unsigned reg)
{
    const uint32_t *bank[4] = { s->sar, s->dar, s->tcr, s->chcr };

    return bank[reg][ch];
}

static uint64_t dmac_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269Dmac *s = opaque;
    unsigned width = 4;
    uint32_t v;

    if (off < 0x100) {
        const uint32_t *bank[4] = { s->sar, s->dar, s->tcr, s->chcr };

        v = bank[(off % 0x10) / 4][off / 0x10];
    } else if (off < 0x200) {
        const uint32_t *bank[4] = { s->rsar, s->rdar, s->rtcr, s->rtcr };

        v = bank[(off % 0x10) / 4][(off - 0x100) / 0x10];
    } else if (off < 0x204) {
        v = s->dmaor;
        width = 2;
    } else if (off >= 0x300 && off < 0x320) {
        v = s->dmars[(off - 0x300) / 4];
        width = 2;
    } else {
        return 0;
    }

    /* Big-endian byte lanes: a byte read of CHCR+3 is its low byte, a
     * half-word read of CHCR+2 its low half. */
    if (size >= width) {
        return v;
    }
    v >>= (width - (off & (width - 1)) - size) * 8;
    return v & ((1u << (size * 8)) - 1);
}

static void dmac_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269Dmac *s = opaque;
    uint32_t *slot;
    unsigned ch;
    bool is_chcr = false;

    if (off >= 0x200) {
        uint16_t *p;

        if (off < 0x204) {
            p = &s->dmaor;
        } else if (off >= 0x300 && off < 0x320) {
            p = &s->dmars[(off - 0x300) / 4];
        } else {
            return;
        }
        if (size >= 2) {
            *p = val;
        } else {
            unsigned shift = (1 - (off & 1)) * 8;

            *p = (*p & ~(0xffu << shift)) | ((val & 0xff) << shift);
        }
        return;
    }

    if (off < 0x100) {
        uint32_t *bank[4] = { s->sar, s->dar, s->tcr, s->chcr };
        unsigned reg = (off % 0x10) & ~3u;

        ch = off / 0x10;
        slot = &bank[reg / 4][ch];
        is_chcr = reg == 0xc;
    } else {
        uint32_t *bank[4] = { s->rsar, s->rdar, s->rtcr, s->rtcr };
        unsigned reg = ((off - 0x100) % 0x10) & ~3u;

        ch = (off - 0x100) / 0x10;
        slot = &bank[reg / 4][ch];
    }

    if (size == 4) {
        *slot = val;
    } else {
        /* Big-endian placement for any width; drivers read-modify-write
         * single CHCR bytes with bset.b/bclr.b and halves with mov.w. TE is
         * cleared by writing back 0, which plain storage handles. */
        unsigned shift = (4 - (off & 3) - size) * 8;
        uint32_t mask = ((1u << (size * 8)) - 1) << shift;

        *slot = (*slot & ~mask) | ((val << shift) & mask);
    }

    if (is_chcr) {
        if (*slot & CHCR_DE) {
            sh7269_dmac_run(s, ch);
        } else if (s->board.de_cleared) {
            s->board.de_cleared(s->board.opaque, ch);
        }
    }
}

static const MemoryRegionOps dmac_ops = {
    .read = dmac_read,
    .write = dmac_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static const VMStateDescription vmstate_dmac = {
    .name = "sh7269-dmac",
    .version_id = 3,
    .minimum_version_id = 3,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(sar, Sh7269Dmac, DMAC_CHANS),
        VMSTATE_UINT32_ARRAY(dar, Sh7269Dmac, DMAC_CHANS),
        VMSTATE_UINT32_ARRAY(tcr, Sh7269Dmac, DMAC_CHANS),
        VMSTATE_UINT32_ARRAY(chcr, Sh7269Dmac, DMAC_CHANS),
        VMSTATE_UINT32_ARRAY(rsar, Sh7269Dmac, DMAC_CHANS),
        VMSTATE_UINT32_ARRAY(rdar, Sh7269Dmac, DMAC_CHANS),
        VMSTATE_UINT32_ARRAY(rtcr, Sh7269Dmac, DMAC_CHANS),
        VMSTATE_UINT16(dmaor, Sh7269Dmac),
        VMSTATE_UINT16_ARRAY(dmars, Sh7269Dmac, 8),
        VMSTATE_END_OF_LIST()
    }
};

Sh7269Dmac *sh7269_dmac_init(MemoryRegion *sysmem, SuperHCPU *cpu,
                             const Sh7269DmacBoard *board)
{
    Sh7269Dmac *s = g_new0(Sh7269Dmac, 1);

    s->cpu = cpu;
    if (board) {
        s->board = *board;
    }
    vmstate_register_any(NULL, &vmstate_dmac, s);
    memory_region_init_io(&s->iomem, NULL, &dmac_ops, s, "sh7269.dmac",
                          SH7269_DMAC_SIZE);
    memory_region_add_subregion(sysmem, SH7269_DMAC_BASE, &s->iomem);
    return s;
}
