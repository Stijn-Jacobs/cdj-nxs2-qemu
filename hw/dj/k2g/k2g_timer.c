/* SPDX-License-Identifier: GPL-2.0-or-later */
/* 66AK2G 64-bit timer on QEMU's virtual clock */
#include "qemu/osdep.h"
#include "qapi/error.h"
#include "qemu/timer.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "k2g.h"

static uint64_t timer_clocks(K2gTimer *s)
{
    return muldiv64(qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL), s->hz,
                    NANOSECONDS_PER_SECOND);
}

static void timer_sync(K2gTimer *s)
{
    unsigned hit = k2g_timer_sync(&s->core, timer_clocks(s));

    for (unsigned h = 0; h < 2; h++) {
        if (hit >> h & 1) {
            qemu_irq_pulse(s->irq[h]);
        }
    }
}

static void timer_arm(K2gTimer *s)
{
    uint64_t next = k2g_timer_next(&s->core);

    if (next == K2G_TIMER_NEVER) {
        timer_del(s->timer);
        return;
    }
    /* a far one is looked at again on the way, which keeps the sum small */
    next = MIN(next, (uint64_t)s->hz * 60);
    timer_mod(s->timer, muldiv64(s->core.seen + next, NANOSECONDS_PER_SECOND,
                                 s->hz) + 1);
}

static void timer_expire(void *opaque)
{
    timer_sync(opaque);
    timer_arm(opaque);
}

static uint64_t timer_read(void *opaque, hwaddr off, unsigned size)
{
    timer_sync(opaque);
    return k2g_timer_read(&K2G_TIMER(opaque)->core, off);
}

static void timer_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    K2gTimer *s = opaque;

    timer_sync(s);
    k2g_timer_write(&s->core, off, val);
    timer_arm(s);
}

static const MemoryRegionOps timer_ops = {
    .read = timer_read, .write = timer_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void timer_reset(DeviceState *dev)
{
    K2gTimer *s = K2G_TIMER(dev);

    timer_del(s->timer);
    k2g_timer_reset(&s->core, timer_clocks(s));
}

static void timer_realize(DeviceState *dev, Error **errp)
{
    K2gTimer *s = K2G_TIMER(dev);

    if (!s->hz) {
        error_setg(errp, "k2g-timer: hz is not set");
        return;
    }
    s->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, timer_expire, s);
    memory_region_init_io(&s->mr, OBJECT(s), &timer_ops, s, TYPE_K2G_TIMER,
                          0x1000);
    sysbus_init_mmio(SYS_BUS_DEVICE(dev), &s->mr);
    sysbus_init_irq(SYS_BUS_DEVICE(dev), &s->irq[0]);
    sysbus_init_irq(SYS_BUS_DEVICE(dev), &s->irq[1]);
}

static const Property timer_props[] = {
    DEFINE_PROP_UINT32("hz", K2gTimer, hz, 0),
};

static void timer_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = timer_realize;
    device_class_set_legacy_reset(dc, timer_reset);
    device_class_set_props(dc, timer_props);
}

static const TypeInfo timer_info = {
    .name = TYPE_K2G_TIMER,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K2gTimer),
    .class_init = timer_class_init,
};

static void timer_register(void)
{
    type_register_static(&timer_info);
}

type_init(timer_register)
