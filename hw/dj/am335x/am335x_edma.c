/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x EDMA3 channel controller, as the DJM-900NXS2 main uses it: the
 * McSPI request events move words between a buffer and the SPI data
 * registers, and QDMA sets (a write to the mapped trigger word of a set)
 * copy memory. The transfer controllers are folded in. The 66AK2G has two of
 * the same controller, larger and with its shadow regions in use.
 */
#include "qemu/osdep.h"
#include "qemu/error-report.h"
#include "qemu/host-utils.h"
#include "qemu/log.h"
#include "qapi/error.h"
#include "system/address-spaces.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "migration/vmstate.h"
#include "am335x_edma.h"

#define GLOBAL_REGS     0x1000u
#define SHADOW_REGS     0x2000u
#define SHADOW_STRIDE   0x200u
#define SHADOW_COUNT    AM335X_EDMA_REGIONS
#define DRAE_BASE       0x340u
#define QRAE_BASE       0x380u
#define DCHMAP_BASE     0x100u
#define QCHMAP_BASE     0x200u
#define PARAM_BASE      0x4000u

/* Channel registers, relative to the global or a shadow region's group;
 * the high word of a 64-bit register is 4 above. */
#define REG_ER          0x00
#define REG_ECR         0x08
#define REG_ESR         0x10
#define REG_CER         0x18
#define REG_EER         0x20
#define REG_EECR        0x28
#define REG_EESR        0x30
#define REG_SER         0x38
#define REG_SECR        0x40
#define REG_IER         0x50
#define REG_IECR        0x58
#define REG_IESR        0x60
#define REG_IPR         0x68
#define REG_ICR         0x70
#define REG_IEVAL       0x78
#define REG_QEER        0x84
#define REG_QEECR       0x88
#define REG_QEESR       0x8c

#define OPT_SAM         (1u << 0)
#define OPT_DAM         (1u << 1)
#define OPT_SYNCDIM     (1u << 2)
#define OPT_STATIC      (1u << 3)
#define OPT_TCINTEN     (1u << 20)
#define OPT_ITCINTEN    (1u << 21)
#define OPT_TCCHEN      (1u << 22)
#define OPT_ITCCHEN     (1u << 23)
#define OPT_TCC(o)      (((o) >> 12) & 0x3f)

#define LINK_NULL       0xffffu
#define EDMA_TRACE_MAX  80

/* The words of a PaRAM set, or NULL past the last */
static uint32_t *edma_set(Am335xEdma *s, unsigned set)
{
    if (set >= s->param_sets) {
        return NULL;
    }
    return set < AM335X_EDMA_PARAMS ? s->param[set]
                                    : s->param_hi[set - AM335X_EDMA_PARAMS];
}

/* The channels a shadow region may see */
static uint64_t region_mask(Am335xEdma *s, unsigned region)
{
    unsigned i = (DRAE_BASE + 8 * region) / 4;

    return s->raw[i] | (uint64_t)s->raw[i + 1] << 32;
}

static void edma_update_irq(Am335xEdma *s)
{
    qemu_set_irq(s->comp_irq, (s->ipr & s->ier) != 0);
    if (s->regions) {
        for (unsigned r = 0; r < SHADOW_COUNT; r++) {
            qemu_set_irq(s->region_irq[r],
                         (s->ipr & s->ier & region_mask(s, r)) != 0);
        }
    }
}

static void edma_run_channel(Am335xEdma *s, unsigned set, bool qdma,
                             unsigned chan);

/* The register a channel-controller address names inside a group, or -1. */
static int group_reg(hwaddr addr)
{
    if (addr >= GLOBAL_REGS && addr < GLOBAL_REGS + SHADOW_STRIDE) {
        return addr - GLOBAL_REGS;
    }
    if (addr >= SHADOW_REGS &&
        addr < SHADOW_REGS + SHADOW_COUNT * SHADOW_STRIDE) {
        return (addr - SHADOW_REGS) % SHADOW_STRIDE;
    }
    return -1;
}

/* The shadow region an address goes through, or -1 */
static int group_region(hwaddr addr)
{
    return addr < SHADOW_REGS ? -1 : (addr - SHADOW_REGS) / SHADOW_STRIDE;
}

/* A word of a 64-bit channel register; nothing for the high word of a
 * register the 64-channel map does not have. */
static uint64_t *pair_state(Am335xEdma *s, unsigned reg, bool *high)
{
    *high = reg & 4;
    switch (reg & ~4u) {
    case REG_ER: case REG_ECR: case REG_ESR: case REG_CER:
        return &s->er;
    case REG_EER: case REG_EECR: case REG_EESR:
        return &s->eer;
    case REG_SER: case REG_SECR:
        return &s->ser;
    case REG_IER: case REG_IECR: case REG_IESR:
        return &s->ier;
    case REG_IPR: case REG_ICR:
        return &s->ipr;
    }
    return NULL;
}

static uint32_t word_of(uint64_t v, bool high)
{
    return high ? v >> 32 : v;
}

static void xfer_bytes(hwaddr dst, hwaddr src, unsigned n)
{
    uint8_t small[64];
    g_autofree uint8_t *big = n > sizeof(small) ? g_malloc(n) : NULL;
    uint8_t *buf = big ? big : small;

    address_space_read(&address_space_memory, src, MEMTXATTRS_UNSPECIFIED,
                       buf, n);
    address_space_write(&address_space_memory, dst, MEMTXATTRS_UNSPECIFIED,
                        buf, n);
}

static void edma_complete(Am335xEdma *s, uint32_t opt, bool final)
{
    unsigned tcc = OPT_TCC(opt);

    if (opt & (final ? OPT_TCINTEN : OPT_ITCINTEN)) {
        qatomic_or(&s->ipr, 1ull << tcc);
        if (qatomic_read(&s->ier) >> tcc & 1) {
            edma_update_irq(s);
        }
    }
    if (opt & (final ? OPT_TCCHEN : OPT_ITCCHEN)) {
        s->cer |= 1ull << tcc;          /* edma_run_channel takes it */
    }
}

/* Whether a frame's arrays of whole words follow each other on both sides,
 * with no array reading what one before it wrote */
static bool in_one_piece(uint32_t opt, uint32_t src, uint32_t dst,
                         unsigned acnt, unsigned bcnt, uint32_t bidx)
{
    uint32_t size = acnt * bcnt;

    return !(opt & (OPT_SAM | OPT_DAM)) && acnt % 4 == 0 &&
           bidx == (acnt << 16 | acnt) && acnt < 0x8000 &&
           (dst <= src || dst - src >= size);
}

/* One synchronisation event of a set: an array (A-synchronised) or a frame
 * of arrays (AB-synchronised). Returns false when the set was spent. */
static bool edma_unit(Am335xEdma *s, unsigned set, unsigned chan)
{
    uint32_t *p = edma_set(s, set);
    uint32_t opt = p[0], src = p[1], dst = p[3];
    unsigned acnt = p[2] & 0xffff, bcnt = p[2] >> 16, ccnt = p[7] & 0xffff;
    unsigned bcntrld = p[5] >> 16, link = p[5] & 0xffff;
    int32_t sbidx = (int16_t)p[4], dbidx = (int16_t)(p[4] >> 16);
    int32_t scidx = (int16_t)p[6], dcidx = (int16_t)(p[6] >> 16);
    bool absync = opt & OPT_SYNCDIM, last_array, final;
    unsigned arrays = absync ? bcnt : 1;

    if (!acnt || !bcnt || !ccnt) {
        return false;
    }
    if (s->trace && s->traced++ < EDMA_TRACE_MAX) {
        info_report("edma: ch %u set %u opt 0x%08x src 0x%08x dst 0x%08x "
                    "acnt %u bcnt %u ccnt %u", chan, set, opt, src, dst,
                    acnt, bcnt, ccnt);
    }
    if (absync && in_one_piece(opt, src, dst, acnt, bcnt, p[4])) {
        xfer_bytes(dst, src, acnt * bcnt);
        arrays = 0;
    }
    for (unsigned i = 0; i < arrays; i++) {
        xfer_bytes(opt & OPT_DAM ? dst : dst + (int32_t)i * dbidx,
                   opt & OPT_SAM ? src : src + (int32_t)i * sbidx, acnt);
    }
    if (absync) {
        if (!(opt & OPT_SAM)) {
            src += scidx;
        }
        if (!(opt & OPT_DAM)) {
            dst += dcidx;
        }
        ccnt--;
        last_array = true;
    } else {
        /* here the C index counts from the frame's last array, not its first */
        last_array = bcnt == 1;
        if (!(opt & OPT_SAM)) {
            src += last_array ? scidx : sbidx;
        }
        if (!(opt & OPT_DAM)) {
            dst += last_array ? dcidx : dbidx;
        }
        if (last_array) {
            bcnt = bcntrld;
            ccnt--;
        } else {
            bcnt--;
        }
    }
    final = ccnt == 0;
    if (!(opt & OPT_STATIC) || !final) {
        p[1] = src;
        p[3] = dst;
        p[2] = acnt | (absync ? p[2] >> 16 : bcnt) << 16;
        p[7] = (p[7] & 0xffff0000u) | ccnt;
    }
    if (last_array) {
        edma_complete(s, opt, final);
    }
    if (final && !(opt & OPT_STATIC) && link != LINK_NULL) {
        /* the upper two bits do not count: a whole address may stand there
         * (SPRUHY8I 10.3.5.2.12) */
        unsigned next = (link & 0x3fff) >> 5;

        if (next < s->param_sets) {
            memcpy(p, edma_set(s, next), sizeof(s->param[0]));
            return true;
        }
    }
    return !final;
}

static void edma_run_set(Am335xEdma *s, unsigned set, bool qdma,
                         unsigned chan)
{
    unsigned guard = 0;

    if (set >= s->param_sets) {
        return;
    }
    if (!qdma) {
        edma_unit(s, set, chan);
        return;
    }
    /* a QDMA trigger moves the whole set: the driver chains no retrigger */
    while (edma_unit(s, set, chan) && ++guard < 65536) {
    }
}

/* Runs a channel and then what it chains to, whatever EER says of those
 * (SPRUHY8I 10.3.6.1.3). One after the other: a set may chain to itself, once
 * for each of its arrays. */
static void edma_run_channel(Am335xEdma *s, unsigned set, bool qdma,
                             unsigned chan)
{
    edma_run_set(s, set, qdma, chan);
    if (s->chaining) {
        return;
    }
    s->chaining = true;
    while (s->cer) {
        unsigned ch = ctz64(s->cer);

        s->cer &= s->cer - 1;
        edma_run_set(s, (s->dchmap[ch] >> 5) & 0x1ff, false, ch);
    }
    s->chaining = false;
}

static void edma_event(Am335xEdma *s, unsigned ch)
{
    uint64_t bit = 1ull << ch;

    s->er |= bit;
    if (!(s->eer & bit)) {
        return;
    }
    s->er &= ~bit;
    edma_run_channel(s, (s->dchmap[ch] >> 5) & 0x1ff, false, ch);
}

static void edma_event_in(void *opaque, int n, int level)
{
    if (level) {
        edma_event(opaque, n);
    }
}

static bool edma_qdma_starts(Am335xEdma *s, unsigned q, unsigned set,
                             unsigned word)
{
    uint32_t map = qatomic_read(&s->qchmap[q]);

    return (qatomic_read(&s->qeer) >> q & 1) && ((map >> 5) & 0x1ff) == set &&
           ((map >> 2) & 7) == word;
}

static void edma_qdma_trigger(Am335xEdma *s, unsigned set, unsigned word)
{
    for (unsigned q = 0; q < AM335X_EDMA_QCHANNELS; q++) {
        if (edma_qdma_starts(s, q, set, word)) {
            edma_run_channel(s, set, true, 64 + q);
        }
    }
}

/* Whether another set, with an OPT of its own, takes this one's place */
static bool edma_set_links(const uint32_t *p)
{
    return !(p[0] & OPT_STATIC) && (p[5] & 0xffff) != LINK_NULL;
}

bool am335x_edma_quick_write(Am335xEdma *s, uint32_t offset, uint32_t val)
{
    unsigned set = (offset - PARAM_BASE) >> 5, word = (offset & 31) >> 2;
    int reg = group_reg(offset), r = s->regions ? group_region(offset) : -1;
    uint32_t *p;

    if (reg >= 0 && (reg & ~4) == REG_ICR) {
        uint64_t bits = (uint64_t)val << (reg & 4 ? 32 : 0);

        bits &= r < 0 ? UINT64_MAX : region_mask(s, r);
        if (bits & qatomic_read(&s->ier)) {
            return false;
        }
        qatomic_and(&s->ipr, ~bits);
        return true;
    }
    if (offset < PARAM_BASE || set >= s->param_sets) {
        return false;
    }
    p = edma_set(s, set);
    for (unsigned q = 0; q < AM335X_EDMA_QCHANNELS; q++) {
        if (edma_qdma_starts(s, q, set, word)) {
            uint32_t opt = word ? p[0] : val;

            if (opt & (OPT_TCCHEN | OPT_ITCCHEN) || edma_set_links(p) ||
                qatomic_read(&s->ier) >> OPT_TCC(opt) & 1) {
                return false;
            }
            p[word] = val;
            edma_run_set(s, set, true, 64 + q);
            return true;
        }
    }
    qatomic_set(&p[word], val);
    return true;
}

static uint64_t edma_read(void *opaque, hwaddr addr, unsigned size)
{
    Am335xEdma *s = opaque;
    int reg = group_reg(addr);
    bool high;

    if (addr >= PARAM_BASE && addr < PARAM_BASE + s->param_sets * 0x20) {
        return edma_set(s, (addr - PARAM_BASE) >> 5)[((addr - PARAM_BASE) & 31) >> 2];
    }
    if (addr >= DCHMAP_BASE && addr < DCHMAP_BASE + 4 * AM335X_EDMA_CHANNELS) {
        return s->dchmap[(addr - DCHMAP_BASE) >> 2];
    }
    if (addr >= QCHMAP_BASE && addr < QCHMAP_BASE + 4 * AM335X_EDMA_QCHANNELS) {
        return s->qchmap[(addr - QCHMAP_BASE) >> 2];
    }
    if (reg >= 0) {
        uint64_t *v = pair_state(s, reg, &high);
        int r = s->regions ? group_region(addr) : -1;

        if (v) {
            return word_of(r < 0 ? *v : *v & region_mask(s, r), high);
        }
        if (reg == REG_QEER || reg == REG_QEECR || reg == REG_QEESR) {
            return r < 0 ? s->qeer : s->qeer & s->raw[QRAE_BASE / 4 + r];
        }
    }
    if (addr < sizeof(s->raw)) {
        return s->raw[addr >> 2];
    }
    return 0;
}

uint32_t am335x_edma_quick_read(Am335xEdma *s, uint32_t offset)
{
    barrier();                          /* it is asked again and again */
    return edma_read(s, offset, 4);
}

/* Returns false for a register that is not a channel register. */
static bool edma_group_write(Am335xEdma *s, unsigned reg, uint32_t val,
                             uint64_t mask)
{
    bool high = reg & 4;
    uint64_t bits = ((uint64_t)val << (high ? 32 : 0)) & mask;

    switch (reg & ~4u) {
    case REG_ECR: case REG_CER:
        s->er &= ~bits;
        return true;
    case REG_ESR:
        for (unsigned ch = 0; ch < AM335X_EDMA_CHANNELS; ch++) {
            if (bits >> ch & 1) {       /* whatever EER says, 10.3.6.1.2 */
                edma_run_channel(s, (s->dchmap[ch] >> 5) & 0x1ff, false, ch);
            }
        }
        return true;
    case REG_EER:
        s->eer = (s->eer & ~(0xffffffffull << (high ? 32 : 0) & mask)) | bits;
        return true;
    case REG_EECR:
        s->eer &= ~bits;
        return true;
    case REG_EESR:
        s->eer |= bits;
        for (unsigned ch = 0; ch < AM335X_EDMA_CHANNELS; ch++) {
            if ((bits >> ch & 1) && (s->er >> ch & 1)) {
                s->er &= ~(1ull << ch);
                edma_run_channel(s, (s->dchmap[ch] >> 5) & 0x1ff, false, ch);
            }
        }
        return true;
    case REG_SECR:
        s->ser &= ~bits;
        return true;
    case REG_IECR:
        s->ier &= ~bits;
        break;
    case REG_IESR:
        s->ier |= bits;
        break;
    case REG_ICR:
        qatomic_and(&s->ipr, ~bits);
        break;
    default:
        return false;
    }
    edma_update_irq(s);
    return true;
}

static void edma_write(void *opaque, hwaddr addr, uint64_t val, unsigned size)
{
    Am335xEdma *s = opaque;
    int reg = group_reg(addr);

    if (addr >= PARAM_BASE && addr < PARAM_BASE + s->param_sets * 0x20) {
        unsigned set = (addr - PARAM_BASE) >> 5;
        unsigned word = ((addr - PARAM_BASE) & 31) >> 2;

        edma_set(s, set)[word] = val;
        edma_qdma_trigger(s, set, word);
        return;
    }
    if (addr >= DCHMAP_BASE && addr < DCHMAP_BASE + 4 * AM335X_EDMA_CHANNELS) {
        s->dchmap[(addr - DCHMAP_BASE) >> 2] = val;
        return;
    }
    if (addr >= QCHMAP_BASE && addr < QCHMAP_BASE + 4 * AM335X_EDMA_QCHANNELS) {
        s->qchmap[(addr - QCHMAP_BASE) >> 2] = val;
        return;
    }
    if (reg >= 0) {
        int r = s->regions ? group_region(addr) : -1;

        if (r >= 0 && reg >= REG_QEER && reg <= REG_QEESR) {
            val &= s->raw[QRAE_BASE / 4 + r];
        }
        switch (reg) {
        case REG_QEER:
            s->qeer = val;
            return;
        case REG_QEECR:
            s->qeer &= ~(uint32_t)val;
            return;
        case REG_QEESR:
            s->qeer |= val;
            return;
        case REG_IEVAL:
            if (r >= 0 && val & 1) {        /* a new edge if one is due */
                qemu_irq_lower(s->region_irq[r]);
            }
            edma_update_irq(s);
            return;
        }
        if (edma_group_write(s, reg, val,
                             r < 0 ? UINT64_MAX : region_mask(s, r))) {
            return;
        }
    }
    if (addr < sizeof(s->raw)) {
        s->raw[addr >> 2] = val;
        if (addr >= DRAE_BASE && addr < QRAE_BASE) {
            edma_update_irq(s);
        }
    }
}

static const MemoryRegionOps edma_ops = {
    .read = edma_read,
    .write = edma_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void edma_reset(DeviceState *dev)
{
    Am335xEdma *s = AM335X_EDMA(dev);

    s->er = s->eer = s->ier = s->ipr = s->ser = 0;
    s->cer = 0;
    s->qeer = 0;
    memset(s->param, 0, sizeof(s->param));
    memset(s->param_hi, 0, sizeof(s->param_hi));
    memset(s->raw, 0, sizeof(s->raw));
    memset(s->qchmap, 0, sizeof(s->qchmap));
    for (unsigned i = 0; i < AM335X_EDMA_CHANNELS; i++) {
        s->dchmap[i] = i << 5;
    }
    edma_update_irq(s);
}

static void edma_realize(DeviceState *dev, Error **errp)
{
    Am335xEdma *s = AM335X_EDMA(dev);

    if (s->param_sets > AM335X_EDMA_MAX_PARAMS) {
        error_setg(errp, "param-sets is at most %d", AM335X_EDMA_MAX_PARAMS);
        return;
    }
    memory_region_init_io(&s->iomem, OBJECT(s), &edma_ops, s,
                          TYPE_AM335X_EDMA, 0x10000);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
    sysbus_init_irq(SYS_BUS_DEVICE(s), &s->comp_irq);
    for (unsigned r = 0; r < SHADOW_COUNT; r++) {
        sysbus_init_irq(SYS_BUS_DEVICE(s), &s->region_irq[r]);
    }
    qdev_init_gpio_in(dev, edma_event_in, AM335X_EDMA_CHANNELS);
}

static const Property edma_props[] = {
    DEFINE_PROP_BOOL("trace", Am335xEdma, trace, false),
    DEFINE_PROP_UINT64("base", Am335xEdma, base, 0),
    DEFINE_PROP_UINT32("param-sets", Am335xEdma, param_sets,
                       AM335X_EDMA_PARAMS),
    DEFINE_PROP_BOOL("regions", Am335xEdma, regions, false),
};

static const VMStateDescription vmstate_edma = {
    .name = TYPE_AM335X_EDMA,
    .version_id = 2,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT64(er, Am335xEdma),
        VMSTATE_UINT64(eer, Am335xEdma),
        VMSTATE_UINT64(ier, Am335xEdma),
        VMSTATE_UINT64(ipr, Am335xEdma),
        VMSTATE_UINT64(ser, Am335xEdma),
        VMSTATE_UINT32(qeer, Am335xEdma),
        VMSTATE_UINT32_ARRAY(dchmap, Am335xEdma, AM335X_EDMA_CHANNELS),
        VMSTATE_UINT32_ARRAY(qchmap, Am335xEdma, AM335X_EDMA_QCHANNELS),
        VMSTATE_UINT32_2DARRAY(param, Am335xEdma, AM335X_EDMA_PARAMS, 8),
        VMSTATE_UINT32_ARRAY(raw, Am335xEdma, 0x1000 / 4),
        VMSTATE_UINT32_2DARRAY_V(param_hi, Am335xEdma,
                                 AM335X_EDMA_MAX_PARAMS - AM335X_EDMA_PARAMS,
                                 8, 2),
        VMSTATE_END_OF_LIST()
    }
};

static void edma_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = edma_realize;
    device_class_set_legacy_reset(dc, edma_reset);
    device_class_set_props(dc, edma_props);
    dc->vmsd = &vmstate_edma;
}

static const TypeInfo edma_info = {
    .name = TYPE_AM335X_EDMA,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(Am335xEdma),
    .class_init = edma_class_init,
};

static void edma_register_types(void)
{
    type_register_static(&edma_info);
}

type_init(edma_register_types)
