/* SPDX-License-Identifier: GPL-2.0-or-later */
/* 66AK2G I2C controller, a master on a QEMU I2C bus */
#include "qemu/osdep.h"
#include "hw/core/irq.h"
#include "k2g.h"

static bool i2c_core_start(void *opaque, uint8_t addr, bool read)
{
    K2gI2c *s = opaque;

    s->reading = read;
    return i2c_start_transfer(s->bus, addr, read) == 0;
}

static bool i2c_core_send(void *opaque, uint8_t byte)
{
    return i2c_send(K2G_I2C(opaque)->bus, byte) == 0;
}

static uint8_t i2c_core_recv(void *opaque)
{
    return i2c_recv(K2G_I2C(opaque)->bus);
}

static void i2c_core_stop(void *opaque)
{
    K2gI2c *s = opaque;

    if (s->reading) {
        i2c_nack(s->bus);
    }
    i2c_end_transfer(s->bus);
}

static uint64_t k2g_i2c_mmio_read(void *opaque, hwaddr off, unsigned size)
{
    K2gI2c *s = opaque;
    uint32_t val = k2g_i2c_read(&s->core, off);

    qemu_set_irq(s->irq, k2g_i2c_irq(&s->core));
    return val;
}

static void k2g_i2c_mmio_write(void *opaque, hwaddr off, uint64_t val,
                               unsigned size)
{
    K2gI2c *s = opaque;

    k2g_i2c_write(&s->core, off, val);
    qemu_set_irq(s->irq, k2g_i2c_irq(&s->core));
}

static const MemoryRegionOps k2g_i2c_ops = {
    .read = k2g_i2c_mmio_read, .write = k2g_i2c_mmio_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void k2g_i2c_dev_reset(DeviceState *dev)
{
    K2gI2c *s = K2G_I2C(dev);

    k2g_i2c_reset(&s->core);
    qemu_set_irq(s->irq, 0);
}

static void k2g_i2c_realize(DeviceState *dev, Error **errp)
{
    K2gI2c *s = K2G_I2C(dev);

    s->core.bus = (K2gI2cBus) { i2c_core_start, i2c_core_send, i2c_core_recv,
                                i2c_core_stop, s };
    s->bus = i2c_init_bus(dev, "i2c");
    memory_region_init_io(&s->mr, OBJECT(s), &k2g_i2c_ops, s, TYPE_K2G_I2C,
                          0x400);
    sysbus_init_mmio(SYS_BUS_DEVICE(dev), &s->mr);
    sysbus_init_irq(SYS_BUS_DEVICE(dev), &s->irq);
}

static void k2g_i2c_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = k2g_i2c_realize;
    device_class_set_legacy_reset(dc, k2g_i2c_dev_reset);
}

static const TypeInfo k2g_i2c_info = {
    .name = TYPE_K2G_I2C,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K2gI2c),
    .class_init = k2g_i2c_class_init,
};

static void k2g_i2c_register(void)
{
    type_register_static(&k2g_i2c_info);
}

type_init(k2g_i2c_register)
