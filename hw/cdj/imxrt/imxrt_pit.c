/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * i.MX RT10xx periodic interrupt timer: four down-counters on PERCLK, one
 * shared interrupt. Chained mode (TCTRL.CHN) is not modelled.
 */
#include "qemu/osdep.h"
#include "qemu/log.h"
#include "hw/core/irq.h"
#include "hw/core/ptimer.h"
#include "hw/core/sysbus.h"
#include "imxrt.h"

OBJECT_DECLARE_SIMPLE_TYPE(ImxrtPit, IMXRT_PIT)

#define NCH 4

#define MCR_MDIS  (1u << 1)
#define TCTRL_TEN (1u << 0)
#define TCTRL_TIE (1u << 1)

typedef struct PitChannel {
    struct ImxrtPit *pit;
    ptimer_state *timer;
    uint32_t ldval, tctrl, tflg;
} PitChannel;

struct ImxrtPit {
    SysBusDevice parent_obj;
    MemoryRegion mr;
    qemu_irq irq;
    uint32_t mcr;
    PitChannel ch[NCH];
};

static void pit_update(ImxrtPit *s)
{
    bool level = false;

    for (int i = 0; i < NCH; i++)
        level |= (s->ch[i].tctrl & TCTRL_TIE) && s->ch[i].tflg;
    qemu_set_irq(s->irq, level);
}

static void pit_tick(void *opaque)
{
    PitChannel *c = opaque;

    c->tflg = 1;
    pit_update(c->pit);
}

/* Starts or stops a channel's timer from TEN and MCR.MDIS; called inside a
 * ptimer transaction. */
static void pit_run(ImxrtPit *s, PitChannel *c)
{
    if ((c->tctrl & TCTRL_TEN) && !(s->mcr & MCR_MDIS)) {
        ptimer_set_freq(c->timer, imxrt_perclk_hz());
        ptimer_set_limit(c->timer, c->ldval, 1);
        ptimer_run(c->timer, 0);
    } else {
        ptimer_stop(c->timer);
    }
}

static uint64_t pit_read(void *opaque, hwaddr off, unsigned size)
{
    ImxrtPit *s = opaque;
    PitChannel *c;

    if (off == 0)
        return s->mcr;
    if (off < 0x100 || off >= 0x100 + NCH * 0x10) {
        qemu_log_mask(LOG_UNIMP, "imxrt.pit: read of 0x%03x\n", (unsigned)off);
        return 0;
    }
    c = &s->ch[(off - 0x100) / 0x10];
    switch (off & 0xF) {
    case 0x0: return c->ldval;
    case 0x4: return ptimer_get_count(c->timer);
    case 0x8: return c->tctrl;
    default:  return c->tflg;
    }
}

static void pit_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    ImxrtPit *s = opaque;
    PitChannel *c;

    if (off == 0) {
        s->mcr = val & 3;
        for (int i = 0; i < NCH; i++) {
            ptimer_transaction_begin(s->ch[i].timer);
            pit_run(s, &s->ch[i]);
            ptimer_transaction_commit(s->ch[i].timer);
        }
        return;
    }
    if (off < 0x100 || off >= 0x100 + NCH * 0x10) {
        qemu_log_mask(LOG_UNIMP, "imxrt.pit: write of 0x%03x\n",
                      (unsigned)off);
        return;
    }
    c = &s->ch[(off - 0x100) / 0x10];
    ptimer_transaction_begin(c->timer);
    switch (off & 0xF) {
    case 0x0:
        c->ldval = val;
        /* A new LDVAL takes effect at the next reload. */
        ptimer_set_limit(c->timer, c->ldval, 0);
        break;
    case 0x8:
        if ((val ^ c->tctrl) & TCTRL_TEN) {
            c->tctrl = val & 7;
            pit_run(s, c);
        }
        c->tctrl = val & 7;
        break;
    case 0xC:
        c->tflg &= ~val;
        break;
    }
    ptimer_transaction_commit(c->timer);
    pit_update(s);
}

static const MemoryRegionOps pit_ops = {
    .read = pit_read,
    .write = pit_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid.min_access_size = 4,
    .valid.max_access_size = 4,
};

static void pit_reset(DeviceState *dev)
{
    ImxrtPit *s = IMXRT_PIT(dev);

    s->mcr = MCR_MDIS;
    for (int i = 0; i < NCH; i++) {
        PitChannel *c = &s->ch[i];

        c->ldval = c->tctrl = c->tflg = 0;
        ptimer_transaction_begin(c->timer);
        ptimer_stop(c->timer);
        ptimer_transaction_commit(c->timer);
    }
    pit_update(s);
}

static void pit_realize(DeviceState *dev, Error **errp)
{
    ImxrtPit *s = IMXRT_PIT(dev);

    for (int i = 0; i < NCH; i++) {
        PitChannel *c = &s->ch[i];

        c->pit = s;
        c->timer = ptimer_init(pit_tick, c, PTIMER_POLICY_WRAP_AFTER_ONE_PERIOD |
                                PTIMER_POLICY_NO_IMMEDIATE_TRIGGER);
    }
}

static void pit_init(Object *obj)
{
    ImxrtPit *s = IMXRT_PIT(obj);

    memory_region_init_io(&s->mr, obj, &pit_ops, s, TYPE_IMXRT_PIT, 0x4000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->mr);
    sysbus_init_irq(SYS_BUS_DEVICE(obj), &s->irq);
}

static void pit_class_init(ObjectClass *klass, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    dc->realize = pit_realize;
    device_class_set_legacy_reset(dc, pit_reset);
}

static const TypeInfo pit_info = {
    .name = TYPE_IMXRT_PIT,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(ImxrtPit),
    .instance_init = pit_init,
    .class_init = pit_class_init,
};

static void pit_register_types(void)
{
    type_register_static(&pit_info);
}

type_init(pit_register_types)
