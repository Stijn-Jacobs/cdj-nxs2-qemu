/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The TI UART registers outside the 16550 block (AM335x TRM, UART chapter).
 * They keep what is written; SYSS reads reset-done and the FIFO level
 * registers read empty, which is what driver start-up polls.
 */
#include "qemu/osdep.h"
#include "hw/core/sysbus.h"
#include "migration/vmstate.h"
#include "am335x_uart_ext.h"

/* offsets are from the block's own start, 0x20 into the UART */
#define REG_SYSS    (0x58 - 0x20)

static uint64_t ext_read(void *opaque, hwaddr addr, unsigned size)
{
    Am335xUartExt *s = opaque;

    uint32_t word = addr == (REG_SYSS & ~3u) ? 1 : s->regs[addr / 4];

    return word >> (8 * (addr & 3));
}

static void ext_write(void *opaque, hwaddr addr, uint64_t val, unsigned size)
{
    Am335xUartExt *s = opaque;

    unsigned shift = 8 * (addr & 3);
    uint32_t mask = (size == 4 ? 0xffffffffu : (1u << (8 * size)) - 1) << shift;

    s->regs[addr / 4] = (s->regs[addr / 4] & ~mask) | ((val << shift) & mask);
}

static const MemoryRegionOps ext_ops = {
    .read = ext_read,
    .write = ext_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static void ext_realize(DeviceState *dev, Error **errp)
{
    Am335xUartExt *s = AM335X_UART_EXT(dev);

    memory_region_init_io(&s->iomem, OBJECT(s), &ext_ops, s,
                          TYPE_AM335X_UART_EXT, AM335X_UART_EXT_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
}

static void ext_reset(DeviceState *dev)
{
    memset(AM335X_UART_EXT(dev)->regs, 0, sizeof(AM335X_UART_EXT(dev)->regs));
}

static const VMStateDescription vmstate_ext = {
    .name = TYPE_AM335X_UART_EXT,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(regs, Am335xUartExt, AM335X_UART_EXT_SIZE / 4),
        VMSTATE_END_OF_LIST()
    }
};

static void ext_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = ext_realize;
    device_class_set_legacy_reset(dc, ext_reset);
    dc->vmsd = &vmstate_ext;
}

static const TypeInfo ext_info = {
    .name = TYPE_AM335X_UART_EXT,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(Am335xUartExt),
    .class_init = ext_class_init,
};

static void ext_register_types(void)
{
    type_register_static(&ext_info);
}

type_init(ext_register_types)
