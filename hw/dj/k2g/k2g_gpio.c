/* SPDX-License-Identifier: GPL-2.0-or-later */
/* 66AK2G GPIO controller */
#include "qemu/osdep.h"
#include "hw/core/irq.h"
#include "k2g.h"

static void gpio_banks(K2gGpio *s, uint32_t banks)
{
    for (unsigned i = 0; i < K2G_GPIO_BANKS; i++) {
        if (banks >> i & 1) {
            qemu_irq_pulse(s->bank[i]);
        }
    }
}

static void gpio_outputs(K2gGpio *s)
{
    for (unsigned n = 0; n < K2G_GPIO_GROUPS; n++) {
        uint32_t now = s->core.g[n].out & ~s->core.g[n].dir;
        uint32_t diff = now ^ s->driven[n];

        s->driven[n] = now;
        for (unsigned i = 0; diff; i++, diff >>= 1) {
            if (diff & 1) {
                qemu_set_irq(s->out[32 * n + i], now >> i & 1);
            }
        }
    }
}

static uint64_t gpio_read(void *opaque, hwaddr off, unsigned size)
{
    return k2g_gpio_read(&K2G_GPIO(opaque)->core, off);
}

static void gpio_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    K2gGpio *s = opaque;

    gpio_banks(s, k2g_gpio_write(&s->core, off, val));
    gpio_outputs(s);
}

static void gpio_in(void *opaque, int pin, int level)
{
    K2gGpio *s = opaque;

    gpio_banks(s, k2g_gpio_drive(&s->core, pin, level));
}

static const MemoryRegionOps gpio_ops = {
    .read = gpio_read, .write = gpio_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void gpio_reset(DeviceState *dev)
{
    K2gGpio *s = K2G_GPIO(dev);

    k2g_gpio_reset(&s->core);
    gpio_outputs(s);
}

static void gpio_realize(DeviceState *dev, Error **errp)
{
    K2gGpio *s = K2G_GPIO(dev);

    memory_region_init_io(&s->mr, OBJECT(s), &gpio_ops, s, TYPE_K2G_GPIO,
                          0x1000);
    sysbus_init_mmio(SYS_BUS_DEVICE(dev), &s->mr);
    for (unsigned i = 0; i < K2G_GPIO_BANKS; i++) {
        sysbus_init_irq(SYS_BUS_DEVICE(dev), &s->bank[i]);
    }
    qdev_init_gpio_in(dev, gpio_in, K2G_GPIO_PINS);
    qdev_init_gpio_out(dev, s->out, K2G_GPIO_PINS);
}

static void gpio_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = gpio_realize;
    device_class_set_legacy_reset(dc, gpio_reset);
}

static const TypeInfo gpio_info = {
    .name = TYPE_K2G_GPIO,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K2gGpio),
    .class_init = gpio_class_init,
};

static void gpio_register(void)
{
    type_register_static(&gpio_info);
}

type_init(gpio_register)
