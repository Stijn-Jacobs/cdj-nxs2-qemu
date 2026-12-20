/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x clock and reset management, as a register file: CM_PER, CM_WKUP,
 * the DPLL registers and the PRM blocks that follow them (0x44E00000..).
 *
 * Nothing is clocked from it. Registers keep what is written, with the two
 * status fields firmware polls made to read as "done":
 *   - a module's IDLEST field (CLKCTRL bits 17:16) reads 0, functional;
 *   - the DPLL status registers read locked (bit 0), and the DPLL mode
 *     registers read the mode that was written with the lock bit set, so a
 *     poll for lock or for bypass-exit ends.
 */
#include "qemu/osdep.h"
#include "qemu/log.h"
#include "hw/core/sysbus.h"
#include "migration/vmstate.h"
#include "am335x_cm.h"

#define IDLEST_MASK     0x00030000u

/* CM_WKUP (0x400): CM_IDLEST_DPLL_{MPU,DDR,DISP,CORE,PER} */
static bool dpll_idlest(hwaddr off)
{
    return off == 0x420 || off == 0x434 || off == 0x448 || off == 0x45c ||
           off == 0x470;
}

static uint64_t cm_read(void *opaque, hwaddr addr, unsigned size)
{
    Am335xCm *s = opaque;
    uint32_t v = s->regs[addr / 4];

    if (dpll_idlest(addr)) {
        return v | 1;
    }
    if (addr < 0x400 || (addr >= 0x400 && addr < 0x420)) {
        return v & ~IDLEST_MASK;
    }
    if (addr >= 0x488 && addr < 0x49c) {    /* CM_CLKMODE_DPLL_*: locked */
        return (v & ~3u) | (v & 7 ? 1 : 0);
    }
    return v;
}

static void cm_write(void *opaque, hwaddr addr, uint64_t val, unsigned size)
{
    Am335xCm *s = opaque;

    s->regs[addr / 4] = val;
}

static const MemoryRegionOps cm_ops = {
    .read = cm_read,
    .write = cm_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void cm_realize(DeviceState *dev, Error **errp)
{
    Am335xCm *s = AM335X_CM(dev);

    memory_region_init_io(&s->iomem, OBJECT(s), &cm_ops, s, TYPE_AM335X_CM,
                         AM335X_CM_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
}

static void cm_reset(DeviceState *dev)
{
    memset(AM335X_CM(dev)->regs, 0, sizeof(AM335X_CM(dev)->regs));
}

static const VMStateDescription vmstate_cm = {
    .name = TYPE_AM335X_CM,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(regs, Am335xCm, AM335X_CM_SIZE / 4),
        VMSTATE_END_OF_LIST()
    }
};

static void cm_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = cm_realize;
    device_class_set_legacy_reset(dc, cm_reset);
    dc->vmsd = &vmstate_cm;
}

static const TypeInfo cm_info = {
    .name = TYPE_AM335X_CM,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(Am335xCm),
    .class_init = cm_class_init,
};

static void cm_register_types(void)
{
    type_register_static(&cm_info);
}

type_init(cm_register_types)
