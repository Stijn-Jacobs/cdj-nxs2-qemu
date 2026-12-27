/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 66AK2G SPI controller, a master on a QEMU SSI bus. DMA requests go out from
 * a bottom half, one at a time: the DMA moves its word within the request,
 * and a transfer inside another would find the channel half updated.
 */
#include "qemu/osdep.h"
#include "qemu/main-loop.h"
#include "hw/core/irq.h"
#include "k2g.h"

#define DMA_BURST 4096          /* requests before the guest gets a turn */

static void spi_update(K2gSpi *s)
{
    qemu_set_irq(s->irq[0], k2g_spi_line(&s->core, 0));
    qemu_set_irq(s->irq[1], k2g_spi_line(&s->core, 1));
    if (s->core.rx_req || s->core.tx_req) {
        qemu_bh_schedule(s->bh);
    }
}

static void spi_bh(void *opaque)
{
    K2gSpi *s = opaque;

    for (unsigned i = 0; i < DMA_BURST; i++) {
        if (s->core.rx_req) {           /* first, or the next word overruns */
            s->core.rx_req = false;
            qemu_irq_pulse(s->dma_rx);
        } else if (s->core.tx_req) {
            s->core.tx_req = false;
            qemu_irq_pulse(s->dma_tx);
        } else {
            break;
        }
    }
    spi_update(s);
}

static uint32_t spi_xfer(void *opaque, uint32_t word, unsigned bits)
{
    return ssi_transfer(K2G_SPI(opaque)->bus, word);
}

static void spi_select(void *opaque, uint8_t cs)
{
    K2gSpi *s = opaque;

    for (unsigned i = 0; i < ARRAY_SIZE(s->cs); i++) {
        qemu_set_irq(s->cs[i], cs >> i & 1);
    }
}

static uint64_t spi_read(void *opaque, hwaddr off, unsigned size)
{
    K2gSpi *s = opaque;
    uint32_t val = k2g_spi_read(&s->core, off & ~3u);

    spi_update(s);
    return val >> 8 * (off & 3);
}

static void spi_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    K2gSpi *s = opaque;

    k2g_spi_write_part(&s->core, off, val, size);
    spi_update(s);
}

static const MemoryRegionOps spi_ops = {
    .read = spi_read, .write = spi_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
    .impl = { .min_access_size = 1, .max_access_size = 4 },
};

static void spi_reset(DeviceState *dev)
{
    K2gSpi *s = K2G_SPI(dev);

    qemu_bh_cancel(s->bh);
    k2g_spi_reset(&s->core);
    spi_select(s, s->core.cs);
    spi_update(s);
}

static void spi_realize(DeviceState *dev, Error **errp)
{
    K2gSpi *s = K2G_SPI(dev);

    s->core.xfer = spi_xfer;
    s->core.select = spi_select;
    s->core.opaque = s;
    s->bus = ssi_create_bus(dev, "ssi");
    s->bh = qemu_bh_new(spi_bh, s);
    memory_region_init_io(&s->mr, OBJECT(s), &spi_ops, s, TYPE_K2G_SPI, 0x400);
    sysbus_init_mmio(SYS_BUS_DEVICE(dev), &s->mr);
    sysbus_init_irq(SYS_BUS_DEVICE(dev), &s->irq[0]);
    sysbus_init_irq(SYS_BUS_DEVICE(dev), &s->irq[1]);
    qdev_init_gpio_out_named(dev, s->cs, "cs", ARRAY_SIZE(s->cs));
    qdev_init_gpio_out_named(dev, &s->dma_rx, "dma-rx", 1);
    qdev_init_gpio_out_named(dev, &s->dma_tx, "dma-tx", 1);
}

static void spi_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = spi_realize;
    device_class_set_legacy_reset(dc, spi_reset);
}

static const TypeInfo spi_info = {
    .name = TYPE_K2G_SPI,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K2gSpi),
    .class_init = spi_class_init,
};

static void spi_register(void)
{
    type_register_static(&spi_info);
}

type_init(spi_register)
