/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x EDMA3 channel controller, as the DJM-900NXS2 main uses it: the
 * McSPI request events move words between a buffer and the SPI data
 * registers, and QDMA sets (a write to the mapped trigger word of a set)
 * copy memory. The transfer controllers are folded in.
 */
#include "qemu/osdep.h"
#include "qemu/error-report.h"
#include "qemu/log.h"
#include "system/address-spaces.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "migration/vmstate.h"
#include "am335x_edma.h"

#define GLOBAL_REGS     0x1000u
#define SHADOW_REGS     0x2000u
#define SHADOW_STRIDE   0x200u
#define SHADOW_COUNT    8
#define DCHMAP_BASE     0x100u
#define QCHMAP_BASE     0x200u
#define PARAM_BASE      0x4000u
#define PARAM_END       (PARAM_BASE + AM335X_EDMA_PARAMS * 0x20)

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

static void edma_update_irq(Am335xEdma *s)
{
    qemu_set_irq(s->comp_irq, (s->ipr & s->ier) != 0);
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
    g_autofree uint8_t *buf = g_malloc(n);

    address_space_read(&address_space_memory, src, MEMTXATTRS_UNSPECIFIED,
                       buf, n);
    address_space_write(&address_space_memory, dst, MEMTXATTRS_UNSPECIFIED,
                        buf, n);
}

static void edma_complete(Am335xEdma *s, uint32_t opt, bool final)
{
    unsigned tcc = OPT_TCC(opt);

    if (opt & (final ? OPT_TCINTEN : OPT_ITCINTEN)) {
        s->ipr |= 1ull << tcc;
        edma_update_irq(s);
    }
    if (opt & (final ? OPT_TCCHEN : OPT_ITCCHEN)) {
        s->er |= 1ull << tcc;
        if (s->eer >> tcc & 1) {
            s->er &= ~(1ull << tcc);
            edma_run_channel(s, (s->dchmap[tcc] >> 5) & 0x1ff, false, tcc);
        }
    }
}

/* One synchronisation event of a set: an array (A-synchronised) or a frame
 * of arrays (AB-synchronised). Returns false when the set was spent. */
static bool edma_unit(Am335xEdma *s, unsigned set, unsigned chan)
{
    uint32_t *p = s->param[set];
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
        unsigned span = bcntrld > bcnt ? bcntrld : bcnt;

        last_array = bcnt == 1;
        if (!(opt & OPT_SAM)) {
            src += last_array ? scidx - (int32_t)(span - 1) * sbidx : sbidx;
        }
        if (!(opt & OPT_DAM)) {
            dst += last_array ? dcidx - (int32_t)(span - 1) * dbidx : dbidx;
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
        unsigned next = (link - PARAM_BASE) >> 5;

        if (link >= PARAM_BASE && next < AM335X_EDMA_PARAMS) {
            memcpy(p, s->param[next], sizeof(s->param[0]));
            return true;
        }
    }
    return !final;
}

static void edma_run_channel(Am335xEdma *s, unsigned set, bool qdma,
                             unsigned chan)
{
    unsigned guard = 0;

    if (set >= AM335X_EDMA_PARAMS) {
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

static void edma_qdma_trigger(Am335xEdma *s, unsigned set, unsigned word)
{
    for (unsigned q = 0; q < AM335X_EDMA_QCHANNELS; q++) {
        if ((s->qeer >> q & 1) && ((s->qchmap[q] >> 5) & 0x1ff) == set &&
            ((s->qchmap[q] >> 2) & 7) == word) {
            edma_run_channel(s, set, true, 64 + q);
        }
    }
}

static uint64_t edma_read(void *opaque, hwaddr addr, unsigned size)
{
    Am335xEdma *s = opaque;
    int reg = group_reg(addr);
    bool high;

    if (addr >= PARAM_BASE && addr < PARAM_END) {
        return s->param[(addr - PARAM_BASE) >> 5][((addr - PARAM_BASE) & 31) >> 2];
    }
    if (addr >= DCHMAP_BASE && addr < DCHMAP_BASE + 4 * AM335X_EDMA_CHANNELS) {
        return s->dchmap[(addr - DCHMAP_BASE) >> 2];
    }
    if (addr >= QCHMAP_BASE && addr < QCHMAP_BASE + 4 * AM335X_EDMA_QCHANNELS) {
        return s->qchmap[(addr - QCHMAP_BASE) >> 2];
    }
    if (reg >= 0) {
        uint64_t *v = pair_state(s, reg, &high);

        if (v) {
            return word_of(*v, high);
        }
        if (reg == REG_QEER || reg == REG_QEECR || reg == REG_QEESR) {
            return s->qeer;
        }
    }
    if (addr < sizeof(s->raw)) {
        return s->raw[addr >> 2];
    }
    return 0;
}

/* Returns false for a register that is not a channel register. */
static bool edma_group_write(Am335xEdma *s, unsigned reg, uint32_t val)
{
    bool high = reg & 4;
    uint64_t bits = (uint64_t)val << (high ? 32 : 0);

    switch (reg & ~4u) {
    case REG_ECR: case REG_CER:
        s->er &= ~bits;
        return true;
    case REG_ESR:
        for (unsigned ch = 0; ch < AM335X_EDMA_CHANNELS; ch++) {
            if (bits >> ch & 1) {
                edma_event(s, ch);
            }
        }
        return true;
    case REG_EER:
        s->eer = (s->eer & ~(0xffffffffull << (high ? 32 : 0))) | bits;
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
        s->ipr &= ~bits;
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

    if (addr >= PARAM_BASE && addr < PARAM_END) {
        unsigned set = (addr - PARAM_BASE) >> 5;
        unsigned word = ((addr - PARAM_BASE) & 31) >> 2;

        s->param[set][word] = val;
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
            edma_update_irq(s);
            return;
        }
        if (edma_group_write(s, reg, val)) {
            return;
        }
    }
    if (addr < sizeof(s->raw)) {
        s->raw[addr >> 2] = val;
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
    s->qeer = 0;
    memset(s->param, 0, sizeof(s->param));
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

    memory_region_init_io(&s->iomem, OBJECT(s), &edma_ops, s,
                          TYPE_AM335X_EDMA, 0x10000);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
    sysbus_init_irq(SYS_BUS_DEVICE(s), &s->comp_irq);
    qdev_init_gpio_in(dev, edma_event_in, AM335X_EDMA_CHANNELS);
}

static const Property edma_props[] = {
    DEFINE_PROP_BOOL("trace", Am335xEdma, trace, false),
    DEFINE_PROP_UINT64("base", Am335xEdma, base, 0),
};

static const VMStateDescription vmstate_edma = {
    .name = TYPE_AM335X_EDMA,
    .version_id = 1,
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
