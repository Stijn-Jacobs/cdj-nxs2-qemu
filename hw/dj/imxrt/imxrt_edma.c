/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * i.MX RT10xx eDMA (32 channels) with its DMAMUX. A peripheral raises a DMA
 * request line, numbered by its DMAMUX source; a channel whose DMAMUX slot
 * selects that source and whose ERQ bit is set then runs minor loops until
 * the request drops or the major loop ends. TCD set-up follows the reference
 * manual: offsets, SLAST/DLAST, DREQ, scatter-gather, minor and major
 * channel links, the half and major interrupts. Channels run one at a time,
 * in the access or request that lets them start; one that a transfer's own
 * accesses let start runs after it, in the same pass. (From a bottom half,
 * each register write woke the main loop, whose lock the core's next access
 * then waited for: the SDK's TCD set-up, a few microseconds on the chip,
 * took hundreds.)
 */
#include "qemu/osdep.h"
#include "qemu/log.h"
#include "hw/core/irq.h"
#include "hw/core/sysbus.h"
#include "system/address-spaces.h"
#include "imxrt.h"

OBJECT_DECLARE_SIMPLE_TYPE(ImxrtEdma, IMXRT_EDMA)

#define NCH      32
#define NSOURCES 128

enum {
    CR = 0x00, ES = 0x04, ERQ = 0x0C, EEI = 0x14, CEEI = 0x18, SEEI = 0x19,
    CERQ = 0x1A, SERQ = 0x1B, CDNE = 0x1C, SSRT = 0x1D, CERR = 0x1E,
    CINT = 0x1F, INTR = 0x24, ERR = 0x2C, HRS = 0x34, EARS = 0x44,
    DCHPRI = 0x100, TCD = 0x1000,
};

/* TCD layout. */
enum {
    T_SADDR = 0x00, T_SOFF = 0x04, T_ATTR = 0x06, T_NBYTES = 0x08,
    T_SLAST = 0x0C, T_DADDR = 0x10, T_DOFF = 0x14, T_CITER = 0x16,
    T_DLAST_SGA = 0x18, T_CSR = 0x1C, T_BITER = 0x1E,
};

#define CSR_START       (1u << 0)
#define CSR_INTMAJOR    (1u << 1)
#define CSR_INTHALF     (1u << 2)
#define CSR_DREQ        (1u << 3)
#define CSR_ESG         (1u << 4)
#define CSR_MAJORELINK  (1u << 5)
#define CSR_ACTIVE      (1u << 6)
#define CSR_DONE        (1u << 7)
#define CR_EMLM         (1u << 7)
#define ITER_ELINK      (1u << 15)
#define MUX_ENBL        (1u << 31)
#define MUX_A_ON        (1u << 29)

struct ImxrtEdma {
    SysBusDevice parent_obj;
    MemoryRegion mr, mux_mr;
    qemu_irq irq[16], err_irq;
    bool running;
    uint32_t cr, es, erq, eei, intr, err, mux[NCH];
    uint8_t dchpri[NCH];
    uint8_t tcd[NCH][32];
    uint32_t start;             /* software or link requests pending */
    bool source[NSOURCES];
};

static uint32_t tcd_get(ImxrtEdma *s, int ch, int off, int size)
{
    uint32_t v = 0;

    memcpy(&v, &s->tcd[ch][off], size);
    return le32_to_cpu(v);
}

static void tcd_set(ImxrtEdma *s, int ch, int off, int size, uint32_t v)
{
    v = cpu_to_le32(v);
    memcpy(&s->tcd[ch][off], &v, size);
}

static void edma_update_irq(ImxrtEdma *s)
{
    for (int i = 0; i < 16; i++)
        qemu_set_irq(s->irq[i], !!(s->intr & (0x10001u << i)));
    qemu_set_irq(s->err_irq, !!(s->err & s->eei));
}

static bool edma_hw_request(ImxrtEdma *s, int ch)
{
    uint32_t mux = s->mux[ch];

    if (!(s->erq & (1u << ch)) || !(mux & MUX_ENBL))
        return false;
    return (mux & MUX_A_ON) || s->source[mux & 0x7F];
}

/* An address advanced by off, kept within its 2^mod-byte circular buffer
 * when mod is set. */
static uint32_t edma_step(uint32_t addr, int16_t off, unsigned mod)
{
    uint32_t mask = mod ? (1u << mod) - 1 : 0xFFFFFFFFu;

    return (addr & ~mask) | ((addr + off) & mask);
}

/* Runs one minor loop of channel ch. */
static void edma_minor(ImxrtEdma *s, int ch)
{
    AddressSpace *as = &address_space_memory;
    MemTxAttrs attrs = MEMTXATTRS_UNSPECIFIED;
    uint32_t saddr = tcd_get(s, ch, T_SADDR, 4);
    uint32_t daddr = tcd_get(s, ch, T_DADDR, 4);
    int16_t soff = tcd_get(s, ch, T_SOFF, 2);
    int16_t doff = tcd_get(s, ch, T_DOFF, 2);
    uint16_t attr = tcd_get(s, ch, T_ATTR, 2);
    uint32_t nbytes = tcd_get(s, ch, T_NBYTES, 4);
    uint16_t citer = tcd_get(s, ch, T_CITER, 2);
    uint16_t csr = tcd_get(s, ch, T_CSR, 2);
    unsigned ssize = 1u << (attr >> 8 & 7), dsize = 1u << (attr & 7);
    unsigned smod = attr >> 11 & 0x1F, dmod = attr >> 3 & 0x1F;
    int32_t mloff = 0;
    bool elink = citer & ITER_ELINK;
    unsigned iter_mask = elink ? 0x1FF : 0x7FFF;
    uint8_t buf[32];
    uint32_t done = 0, nbytes_reg = nbytes;

    /* Minor loop offsets (CR.EMLM): SMLOE bit 31, DMLOE bit 30. */
    if (s->cr & CR_EMLM) {
        if (nbytes & 0xC0000000u) {
            mloff = sextract32(nbytes, 10, 20);
            nbytes &= 0x3FF;
        } else {
            nbytes &= 0x3FFFFFFF;
        }
    }
    if (!nbytes)
        nbytes = 1u << 30;
    csr = (csr | CSR_ACTIVE) & ~(CSR_START | CSR_DONE);
    while (done < nbytes) {
        unsigned n = MAX(ssize, dsize);

        for (unsigned i = 0; i < n; i += ssize) {
            address_space_read(as, saddr, attrs, buf + i, ssize);
            saddr = edma_step(saddr, soff, smod);
        }
        for (unsigned i = 0; i < n; i += dsize) {
            address_space_write(as, daddr, attrs, buf + i, dsize);
            daddr = edma_step(daddr, doff, dmod);
        }
        done += n;
    }
    if ((s->cr & CR_EMLM) && (nbytes_reg & (1u << 31)))
        saddr += mloff;
    if ((s->cr & CR_EMLM) && (nbytes_reg & (1u << 30)))
        daddr += mloff;
    citer = (citer & ~iter_mask) | (((citer & iter_mask) - 1) & iter_mask);
    tcd_set(s, ch, T_SADDR, 4, saddr);
    tcd_set(s, ch, T_DADDR, 4, daddr);
    tcd_set(s, ch, T_CITER, 2, citer);

    if (citer & iter_mask) {
        uint16_t biter = tcd_get(s, ch, T_BITER, 2) & iter_mask;

        if ((csr & CSR_INTHALF) && (citer & iter_mask) == biter / 2)
            s->intr |= 1u << ch;
        if (elink)
            s->start |= 1u << (citer >> 9 & 0x1F);
        tcd_set(s, ch, T_CSR, 2, csr & ~CSR_ACTIVE);
        edma_update_irq(s);
        return;
    }

    /* Major loop complete. */
    tcd_set(s, ch, T_SADDR, 4, saddr + tcd_get(s, ch, T_SLAST, 4));
    tcd_set(s, ch, T_CITER, 2, tcd_get(s, ch, T_BITER, 2));
    csr = (csr & ~CSR_ACTIVE) | CSR_DONE;
    if (csr & CSR_INTMAJOR)
        s->intr |= 1u << ch;
    if (csr & CSR_DREQ)
        s->erq &= ~(1u << ch);
    if (csr & CSR_MAJORELINK)
        s->start |= 1u << (csr >> 8 & 0x1F);
    if (csr & CSR_ESG) {
        uint32_t sga = tcd_get(s, ch, T_DLAST_SGA, 4);

        address_space_read(as, sga, attrs, s->tcd[ch], 32);
        /* The loaded TCD's own START bit starts it. */
        if (tcd_get(s, ch, T_CSR, 2) & CSR_START)
            s->start |= 1u << ch;
    } else {
        tcd_set(s, ch, T_DADDR, 4, daddr + tcd_get(s, ch, T_DLAST_SGA, 4));
        tcd_set(s, ch, T_CSR, 2, csr);
    }
    edma_update_irq(s);
}

static void edma_run(ImxrtEdma *s)
{
    bool progress = true;
    int budget = 1 << 16;

    if (s->running)
        return;
    s->running = true;
    while (progress && budget-- > 0) {
        progress = false;
        for (int ch = 0; ch < NCH; ch++) {
            if (s->start & (1u << ch)) {
                s->start &= ~(1u << ch);
                edma_minor(s, ch);
                progress = true;
            } else if (edma_hw_request(s, ch)) {
                edma_minor(s, ch);
                progress = true;
            }
        }
    }
    s->running = false;
}

/* GPIO input n is the request of DMAMUX source n. */
static void edma_request_in(void *opaque, int source, int level)
{
    ImxrtEdma *s = opaque;

    s->source[source] = level;
    if (level)
        edma_run(s);
}

static uint64_t edma_read(void *opaque, hwaddr off, unsigned size)
{
    ImxrtEdma *s = opaque;

    if (off >= TCD && off < TCD + NCH * 32)
        return tcd_get(s, (off - TCD) / 32, off % 32, size);
    if (off >= DCHPRI && off < DCHPRI + NCH)
        return s->dchpri[(off - DCHPRI) ^ 3];
    switch (off) {
    case CR:  return s->cr;
    case ES:  return s->es;
    case ERQ: return s->erq;
    case EEI: return s->eei;
    case INTR: return s->intr;
    case ERR: return s->err;
    case HRS: {
        uint32_t hrs = 0;

        for (int ch = 0; ch < NCH; ch++)
            if ((s->mux[ch] & MUX_ENBL) && s->source[s->mux[ch] & 0x7F])
                hrs |= 1u << ch;
        return hrs;
    }
    case EARS: return 0;
    }
    qemu_log_mask(LOG_UNIMP, "imxrt.edma: read of 0x%03x\n", (unsigned)off);
    return 0;
}

static uint32_t edma_mask(uint8_t v)
{
    return (v & 0x40) ? 0xFFFFFFFFu : 1u << (v & 0x1F);
}

static void edma_write_byte_reg(ImxrtEdma *s, hwaddr off, uint8_t v)
{
    if (v & 0x80)               /* NOP */
        return;
    switch (off) {
    case CEEI: s->eei &= ~edma_mask(v); break;
    case SEEI: s->eei |= edma_mask(v); break;
    case CERQ: s->erq &= ~edma_mask(v); break;
    case SERQ: s->erq |= edma_mask(v); break;
    case CDNE:
        for (int i = 0; i < NCH; i++)
            if (edma_mask(v) & (1u << i))
                s->tcd[i][T_CSR] &= ~CSR_DONE;
        break;
    case SSRT:
        for (int i = 0; i < NCH; i++)
            if (edma_mask(v) & (1u << i))
                s->tcd[i][T_CSR] |= CSR_START;
        s->start |= edma_mask(v);
        break;
    case CERR: s->err &= ~edma_mask(v); break;
    case CINT: s->intr &= ~edma_mask(v); break;
    }
}

static void edma_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    ImxrtEdma *s = opaque;

    if (off >= TCD && off < TCD + NCH * 32) {
        int ch = (off - TCD) / 32;

        tcd_set(s, ch, off % 32, size, val);
        if (off % 32 <= T_CSR && off % 32 + size > T_CSR &&
            (tcd_get(s, ch, T_CSR, 2) & CSR_START))
            s->start |= 1u << ch;
    } else if (off >= DCHPRI && off < DCHPRI + NCH) {
        for (unsigned i = 0; i < size && off + i < DCHPRI + NCH; i++)
            s->dchpri[(off + i - DCHPRI) ^ 3] = val >> (8 * i);
    } else if (off >= CEEI && off <= CINT) {
        for (unsigned i = 0; i < size && off + i <= CINT; i++)
            edma_write_byte_reg(s, off + i, val >> (8 * i));
    } else {
        switch (off) {
        case CR:  s->cr = val & 0x000300FE; break;
        case ERQ: s->erq = val; break;
        case EEI: s->eei = val; break;
        case INTR: s->intr &= ~val; break;
        case ERR: s->err &= ~val; break;
        default:
            qemu_log_mask(LOG_UNIMP, "imxrt.edma: write of 0x%03x\n",
                          (unsigned)off);
        }
    }
    edma_update_irq(s);
    edma_run(s);
}

static const MemoryRegionOps edma_ops = {
    .read = edma_read,
    .write = edma_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl.min_access_size = 1,
    .impl.max_access_size = 4,
};

static uint64_t mux_read(void *opaque, hwaddr off, unsigned size)
{
    ImxrtEdma *s = opaque;

    return off / 4 < NCH ? s->mux[off / 4] : 0;
}

static void mux_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    ImxrtEdma *s = opaque;

    if (off / 4 < NCH)
        s->mux[off / 4] = val & (MUX_ENBL | MUX_A_ON | (1u << 30) | 0x7F);
    edma_run(s);
}

static const MemoryRegionOps mux_ops = {
    .read = mux_read,
    .write = mux_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid.min_access_size = 4,
    .valid.max_access_size = 4,
};

static void edma_reset(DeviceState *dev)
{
    ImxrtEdma *s = IMXRT_EDMA(dev);

    s->cr = s->es = s->erq = s->eei = s->intr = s->err = s->start = 0;
    memset(s->mux, 0, sizeof(s->mux));
    memset(s->tcd, 0, sizeof(s->tcd));
    for (int i = 0; i < NCH; i++)
        s->dchpri[i] = i & 0xF;
}

static void edma_init(Object *obj)
{
    ImxrtEdma *s = IMXRT_EDMA(obj);
    SysBusDevice *sbd = SYS_BUS_DEVICE(obj);

    memory_region_init_io(&s->mr, obj, &edma_ops, s, "imxrt.edma", 0x4000);
    memory_region_init_io(&s->mux_mr, obj, &mux_ops, s, "imxrt.dmamux",
                          0x4000);
    sysbus_init_mmio(sbd, &s->mr);
    sysbus_init_mmio(sbd, &s->mux_mr);
    for (int i = 0; i < 16; i++)
        sysbus_init_irq(sbd, &s->irq[i]);
    sysbus_init_irq(sbd, &s->err_irq);
    qdev_init_gpio_in(DEVICE(obj), edma_request_in, NSOURCES);
}

static void edma_class_init(ObjectClass *klass, const void *data)
{
    device_class_set_legacy_reset(DEVICE_CLASS(klass), edma_reset);
}

static const TypeInfo edma_info = {
    .name = TYPE_IMXRT_EDMA,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(ImxrtEdma),
    .instance_init = edma_init,
    .class_init = edma_class_init,
};

static void edma_register_types(void)
{
    type_register_static(&edma_info);
}

type_init(edma_register_types)
