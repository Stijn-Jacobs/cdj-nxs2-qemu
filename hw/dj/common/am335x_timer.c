/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x DMTIMER2..7 (AM335x TRM, chapter 20).
 *
 * The counter is not stepped: it is the value at the last event plus the
 * ticks since, and a single timer is armed for the next overflow or match.
 * Capture, the pulse outputs and the posted-write status are not modelled
 * (TWPS reads 0, so a write is never pending).
 */
#include "qemu/osdep.h"
#include "qemu/log.h"
#include "qemu/host-utils.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "migration/vmstate.h"
#include "am335x_timer.h"

#define REG_TIDR        0x00
#define REG_TIOCP_CFG   0x10
#define REG_IRQ_EOI     0x20
#define REG_IRQ_RAW     0x24
#define REG_IRQ_STATUS  0x28
#define REG_IRQ_SET     0x2c
#define REG_IRQ_CLR     0x30
#define REG_IRQ_WAKEEN  0x34
#define REG_TCLR        0x38
#define REG_TCRR        0x3c
#define REG_TLDR        0x40
#define REG_TTGR        0x44
#define REG_TWPS        0x48
#define REG_TMAR        0x4c
#define REG_TCAR1       0x50
#define REG_TSICR       0x54
#define REG_TCAR2       0x58

#define TCLR_ST         (1u << 0)
#define TCLR_AR         (1u << 1)
#define TCLR_PTV_SHIFT  2
#define TCLR_PRE        (1u << 5)
#define TCLR_CE         (1u << 6)

#define IRQ_MATCH       (1u << 0)
#define IRQ_OVERFLOW    (1u << 1)

static uint32_t tick_hz(Am335xTimer *s)
{
    uint32_t hz = s->clock_hz;

    if (s->tclr & TCLR_PRE) {
        hz >>= ((s->tclr >> TCLR_PTV_SHIFT) & 7) + 1;
    }
    return hz ? hz : 1;
}

static int64_t ticks_to_ns(Am335xTimer *s, uint64_t ticks)
{
    uint64_t hz = tick_hz(s);

    return (ticks * NANOSECONDS_PER_SECOND + hz - 1) / hz;
}

static uint32_t counter_at(Am335xTimer *s, int64_t now)
{
    if (!(s->tclr & TCLR_ST)) {
        return s->base_val;
    }
    return s->base_val + muldiv64(now - s->base_ns, tick_hz(s),
                                  NANOSECONDS_PER_SECOND);
}

static void dmt_update_irq(Am335xTimer *s)
{
    qemu_set_irq(s->irq, (s->irqraw & s->irqenable) != 0);
}

/* Arm the timer for the next overflow, or the next match if that is first. */
static void dmt_arm(Am335xTimer *s)
{
    uint64_t to_ovf, to_match;

    if (!(s->tclr & TCLR_ST)) {
        timer_del(s->timer);
        return;
    }
    to_ovf = (1ull << 32) - s->base_val;
    s->next_is_match = false;
    if (s->tclr & TCLR_CE) {
        to_match = (uint32_t)(s->tmar - s->base_val);
        if (to_match && to_match < to_ovf) {
            to_ovf = to_match;
            s->next_is_match = true;
        }
    }
    s->next_ns = s->base_ns + ticks_to_ns(s, to_ovf);
    timer_mod(s->timer, s->next_ns);
}

static void dmt_expire(void *opaque)
{
    Am335xTimer *s = opaque;

    s->base_ns = s->next_ns;
    if (s->next_is_match) {
        s->irqraw |= IRQ_MATCH;
        s->base_val = s->tmar;
    } else {
        s->irqraw |= IRQ_OVERFLOW;
        s->overflows++;
        s->base_val = (s->tclr & TCLR_AR) ? s->tldr : 0;
    }
    dmt_update_irq(s);
    dmt_arm(s);
}

/* Fold the elapsed ticks into the base, before a register change. */
static void dmt_sync(Am335xTimer *s)
{
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

    s->base_val = counter_at(s, now);
    s->base_ns = now;
}

static uint64_t dmt_read(void *opaque, hwaddr addr, unsigned size)
{
    Am335xTimer *s = opaque;

    switch (addr) {
    case REG_TIDR:
        return 0x4fff1301;
    case REG_TIOCP_CFG:
        return s->tiocp;
    case REG_IRQ_RAW:
        return s->irqraw;
    case REG_IRQ_STATUS:
        return s->irqraw & s->irqenable;
    case REG_IRQ_SET:
    case REG_IRQ_CLR:
        return s->irqenable;
    case REG_TCLR:
        return s->tclr;
    case REG_TCRR:
        return counter_at(s, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL));
    case REG_TLDR:
        return s->tldr;
    case REG_TWPS:
        return 0;
    case REG_TMAR:
        return s->tmar;
    case REG_TSICR:
        return s->tsicr;
    case REG_IRQ_EOI:
    case REG_IRQ_WAKEEN:
    case REG_TTGR:
    case REG_TCAR1:
    case REG_TCAR2:
        return 0;
    }
    qemu_log_mask(LOG_UNIMP, "am335x-timer: read of 0x%x\n", (unsigned)addr);
    return 0;
}

static void dmt_reset(DeviceState *dev)
{
    Am335xTimer *s = AM335X_TIMER(dev);

    timer_del(s->timer);
    s->tiocp = 0;
    s->irqraw = s->irqenable = 0;
    s->tclr = s->tldr = s->tmar = s->tsicr = 0;
    s->base_val = 0;
    s->base_ns = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    dmt_update_irq(s);
}

static void dmt_write(void *opaque, hwaddr addr, uint64_t val,
                        unsigned size)
{
    Am335xTimer *s = opaque;

    switch (addr) {
    case REG_TIOCP_CFG:
        if (val & 1) {                  /* soft reset, self-clearing */
            dmt_reset(DEVICE(s));
            val &= ~1u;
        }
        s->tiocp = val;
        break;
    case REG_IRQ_STATUS:
        s->irqraw &= ~(uint32_t)val;
        dmt_update_irq(s);
        break;
    case REG_IRQ_RAW:
        s->irqraw |= val & 7;
        dmt_update_irq(s);
        break;
    case REG_IRQ_SET:
        s->irqenable |= val & 7;
        dmt_update_irq(s);
        break;
    case REG_IRQ_CLR:
        s->irqenable &= ~(uint32_t)val;
        dmt_update_irq(s);
        break;
    case REG_TCLR:
        dmt_sync(s);
        s->tclr = val;
        dmt_arm(s);
        break;
    case REG_TCRR:
        s->base_val = val;
        s->base_ns = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
        dmt_arm(s);
        break;
    case REG_TLDR:
        s->tldr = val;
        break;
    case REG_TTGR:
        s->base_val = s->tldr;
        s->base_ns = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
        dmt_arm(s);
        break;
    case REG_TMAR:
        dmt_sync(s);
        s->tmar = val;
        dmt_arm(s);
        break;
    case REG_TSICR:
        s->tsicr = val;
        break;
    case REG_IRQ_EOI:
    case REG_IRQ_WAKEEN:
        break;
    default:
        qemu_log_mask(LOG_UNIMP, "am335x-timer: write of 0x%x to 0x%x\n",
                      (unsigned)val, (unsigned)addr);
    }
}

static const MemoryRegionOps dmt_ops = {
    .read = dmt_read,
    .write = dmt_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void dmt_realize(DeviceState *dev, Error **errp)
{
    Am335xTimer *s = AM335X_TIMER(dev);

    memory_region_init_io(&s->iomem, OBJECT(s), &dmt_ops, s,
                          TYPE_AM335X_TIMER, 0x1000);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
    sysbus_init_irq(SYS_BUS_DEVICE(s), &s->irq);
    s->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, dmt_expire, s);
}

static int dmt_post_load(void *opaque, int version_id)
{
    dmt_arm(opaque);
    return 0;
}

static const VMStateDescription vmstate_dmt = {
    .name = TYPE_AM335X_TIMER,
    .version_id = 1,
    .minimum_version_id = 1,
    .post_load = dmt_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32(tiocp, Am335xTimer),
        VMSTATE_UINT32(irqraw, Am335xTimer),
        VMSTATE_UINT32(irqenable, Am335xTimer),
        VMSTATE_UINT32(tclr, Am335xTimer),
        VMSTATE_UINT32(tldr, Am335xTimer),
        VMSTATE_UINT32(tmar, Am335xTimer),
        VMSTATE_UINT32(tsicr, Am335xTimer),
        VMSTATE_UINT32(base_val, Am335xTimer),
        VMSTATE_INT64(base_ns, Am335xTimer),
        VMSTATE_END_OF_LIST()
    }
};

static const Property dmt_props[] = {
    DEFINE_PROP_UINT32("clock-hz", Am335xTimer, clock_hz, 24000000),
};

static void dmt_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = dmt_realize;
    device_class_set_legacy_reset(dc, dmt_reset);
    device_class_set_props(dc, dmt_props);
    dc->vmsd = &vmstate_dmt;
}

static const TypeInfo dmt_info = {
    .name = TYPE_AM335X_TIMER,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(Am335xTimer),
    .class_init = dmt_class_init,
};

static void dmt_register_types(void)
{
    type_register_static(&dmt_info);
}

type_init(dmt_register_types)
