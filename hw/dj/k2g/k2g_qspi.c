/* SPDX-License-Identifier: GPL-2.0-or-later */
/* 66AK2G quad SPI flash controller, a master on a QEMU SSI bus */
#include "qemu/osdep.h"
#include "hw/core/irq.h"
#include "k2g.h"

static uint8_t qspi_xfer(void *opaque, uint8_t byte)
{
    return ssi_transfer(K2G_QSPI(opaque)->bus, byte);
}

static void qspi_select(void *opaque, bool on)
{
    qemu_set_irq(K2G_QSPI(opaque)->cs, !on);
}

static uint64_t qspi_read(void *opaque, hwaddr off, unsigned size)
{
    return k2g_qspi_read(&K2G_QSPI(opaque)->core, off);
}

static void qspi_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    K2gQspi *s = opaque;

    k2g_qspi_write(&s->core, off, val);
    qemu_set_irq(s->irq, k2g_qspi_irq(&s->core));
}

static uint64_t qspi_data_read(void *opaque, hwaddr off, unsigned size)
{
    K2gQspi *s = opaque;
    uint32_t val = k2g_qspi_data_read(&s->core, off, size);

    qemu_set_irq(s->irq, k2g_qspi_irq(&s->core));
    return val;
}

static void qspi_data_write(void *opaque, hwaddr off, uint64_t val,
                            unsigned size)
{
    K2gQspi *s = opaque;

    k2g_qspi_data_write(&s->core, off, val, size);
    qemu_set_irq(s->irq, k2g_qspi_irq(&s->core));
}

static const MemoryRegionOps qspi_ops = {
    .read = qspi_read, .write = qspi_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static const MemoryRegionOps qspi_data_ops = {
    .read = qspi_data_read, .write = qspi_data_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static void qspi_reset(DeviceState *dev)
{
    K2gQspi *s = K2G_QSPI(dev);

    k2g_qspi_reset(&s->core);
    qemu_irq_raise(s->cs);
    qemu_set_irq(s->irq, 0);
}

static void qspi_realize(DeviceState *dev, Error **errp)
{
    K2gQspi *s = K2G_QSPI(dev);

    s->core.xfer = qspi_xfer;
    s->core.select = qspi_select;
    s->core.opaque = s;
    s->bus = ssi_create_bus(dev, "ssi");
    memory_region_init_io(&s->mr, OBJECT(s), &qspi_ops, s, TYPE_K2G_QSPI,
                          0x1000);
    memory_region_init_io(&s->data_mr, OBJECT(s), &qspi_data_ops, s,
                          "k2g-qspi.data", K2G_QSPI_DATA_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(dev), &s->mr);
    sysbus_init_mmio(SYS_BUS_DEVICE(dev), &s->data_mr);
    sysbus_init_irq(SYS_BUS_DEVICE(dev), &s->irq);
    qdev_init_gpio_out_named(dev, &s->cs, "cs", 1);
}

static void qspi_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = qspi_realize;
    device_class_set_legacy_reset(dc, qspi_reset);
}

static const TypeInfo qspi_info = {
    .name = TYPE_K2G_QSPI,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K2gQspi),
    .class_init = qspi_class_init,
};

static void qspi_register(void)
{
    type_register_static(&qspi_info);
}

type_init(qspi_register)
