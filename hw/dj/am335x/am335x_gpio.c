/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x GPIO (AM335x TRM, chapter 25). An input pin reads the level on
 * its input line, an output pin its data-out bit. Both interrupt lines are
 * level outputs of the pending status ANDed with their enable. The debounce
 * registers keep what is written and do nothing.
 */
#include "qemu/osdep.h"
#include "qemu/log.h"
#include "hw/core/irq.h"
#include "hw/core/cpu.h"
#include "hw/core/qdev-properties.h"
#include "migration/vmstate.h"
#include "am335x_gpio.h"

#define REG_SYSCONFIG   0x10
#define REG_IRQ_RAW0    0x24
#define REG_IRQ_RAW1    0x28
#define REG_IRQ_STATUS0 0x2c
#define REG_IRQ_STATUS1 0x30
#define REG_IRQ_SET0    0x34
#define REG_IRQ_SET1    0x38
#define REG_IRQ_CLR0    0x3c
#define REG_IRQ_CLR1    0x40
#define REG_SYSSTATUS   0x114
#define REG_CTRL        0x130
#define REG_OE          0x134
#define REG_DATAIN      0x138
#define REG_DATAOUT     0x13c
#define REG_LEVEL0      0x140
#define REG_LEVEL1      0x144
#define REG_RISING      0x148
#define REG_FALLING     0x14c
#define REG_DEBOUNCE_EN 0x150
#define REG_DEBOUNCE_T  0x154
#define REG_CLEARDATA   0x190
#define REG_SETDATA     0x194

/* the reports stop after this many changes per bank */
#define GPIO_TRACE_MAX  200

#define SYSCONFIG_SOFTRESET (1u << 1)

/* A pin reads its input line while it is an input (OE bit set). */
static uint32_t gpio_pins(Am335xGpio *s)
{
    return (s->in & s->oe) | (s->dataout & ~s->oe);
}

static void gpio_update(Am335xGpio *s)
{
    uint32_t now = gpio_pins(s);
    uint32_t changed = now ^ s->prev;
    uint32_t outs, diff;

    if (s->trace && changed && s->traced++ < GPIO_TRACE_MAX) {
        fprintf(stderr, "gpio %08" PRIx64 ": pins 0x%08x -> 0x%08x (oe 0x%08x) pc 0x%08" PRIx64 "\n",
                s->base, s->prev, now, s->oe,
                current_cpu ? (uint64_t)CPU_GET_CLASS(current_cpu)->get_pc(current_cpu) : 0);
    }
    s->raw |= (changed & now & s->rising) | (changed & ~now & s->falling);
    s->prev = now;
    /* a level-detected pin stays pending while the level holds */
    s->raw |= (now & s->level1) | (~now & s->level0);

    qemu_set_irq(s->irq[0], (s->raw & s->enable[0]) != 0);
    qemu_set_irq(s->irq[1], (s->raw & s->enable[1]) != 0);

    /* an output pin that is new, or has changed, drives its line */
    outs = ~s->oe;
    diff = (now ^ s->driven) | (outs & ~s->known);
    for (int i = 0; i < 32; i++) {
        if ((outs & diff) & (1u << i)) {
            qemu_set_irq(s->out[i], !!(now & (1u << i)));
        }
    }
    s->driven = (s->driven & ~outs) | (now & outs);
    s->known = outs;
}

static void gpio_set_input(void *opaque, int n, int level)
{
    Am335xGpio *s = opaque;

    s->in = (s->in & ~(1u << n)) | ((uint32_t)!!level << n);
    gpio_update(s);
}

static uint64_t gpio_read(void *opaque, hwaddr addr, unsigned size)
{
    Am335xGpio *s = opaque;

    switch (addr) {
    case REG_SYSCONFIG:
        return s->sysconfig;
    case REG_SYSSTATUS:
        return 1;                       /* reset done */
    case REG_IRQ_RAW0:
    case REG_IRQ_RAW1:
        return s->raw;
    case REG_IRQ_STATUS0:
        return s->raw & s->enable[0];
    case REG_IRQ_STATUS1:
        return s->raw & s->enable[1];
    case REG_IRQ_SET0:
    case REG_IRQ_CLR0:
        return s->enable[0];
    case REG_IRQ_SET1:
    case REG_IRQ_CLR1:
        return s->enable[1];
    case REG_CTRL:
        return s->ctrl;
    case REG_OE:
        return s->oe;
    case REG_DATAIN:
        return gpio_pins(s);
    case REG_DATAOUT:
    case REG_CLEARDATA:
    case REG_SETDATA:
        return s->dataout;
    case REG_LEVEL0:
        return s->level0;
    case REG_LEVEL1:
        return s->level1;
    case REG_RISING:
        return s->rising;
    case REG_FALLING:
        return s->falling;
    case REG_DEBOUNCE_EN:
        return s->debounce_en;
    case REG_DEBOUNCE_T:
        return s->debounce_time;
    case 0x00:                          /* revision */
        return 0x50600801;
    }
    qemu_log_mask(LOG_UNIMP, "am335x-gpio: read of 0x%x\n", (unsigned)addr);
    return 0;
}

static void gpio_reset(DeviceState *dev)
{
    Am335xGpio *s = AM335X_GPIO(dev);

    s->sysconfig = s->ctrl = 0;
    s->oe = s->oe_reset;
    s->dataout = 0;
    s->level0 = s->level1 = s->rising = s->falling = 0;
    s->debounce_en = s->debounce_time = 0;
    s->raw = s->enable[0] = s->enable[1] = 0;
    s->known = 0;
    s->prev = gpio_pins(s);
    gpio_update(s);
}

static void gpio_write(void *opaque, hwaddr addr, uint64_t val, unsigned size)
{
    Am335xGpio *s = opaque;

    switch (addr) {
    case REG_SYSCONFIG:
        if (val & SYSCONFIG_SOFTRESET) {
            gpio_reset(DEVICE(s));
            val &= ~SYSCONFIG_SOFTRESET;
        }
        s->sysconfig = val;
        return;
    case REG_IRQ_RAW0:
    case REG_IRQ_RAW1:
        s->raw |= val;
        break;
    case REG_IRQ_STATUS0:
    case REG_IRQ_STATUS1:
        s->raw &= ~(uint32_t)val;
        break;
    case REG_IRQ_SET0:
        s->enable[0] |= val;
        break;
    case REG_IRQ_SET1:
        s->enable[1] |= val;
        break;
    case REG_IRQ_CLR0:
        s->enable[0] &= ~(uint32_t)val;
        break;
    case REG_IRQ_CLR1:
        s->enable[1] &= ~(uint32_t)val;
        break;
    case REG_CTRL:
        s->ctrl = val;
        break;
    case REG_OE:
        s->oe = val;
        break;
    case REG_DATAOUT:
        s->dataout = val;
        break;
    case REG_CLEARDATA:
        s->dataout &= ~(uint32_t)val;
        break;
    case REG_SETDATA:
        s->dataout |= val;
        break;
    case REG_LEVEL0:
        s->level0 = val;
        break;
    case REG_LEVEL1:
        s->level1 = val;
        break;
    case REG_RISING:
        s->rising = val;
        break;
    case REG_FALLING:
        s->falling = val;
        break;
    case REG_DEBOUNCE_EN:
        s->debounce_en = val;
        break;
    case REG_DEBOUNCE_T:
        s->debounce_time = val;
        break;
    default:
        qemu_log_mask(LOG_UNIMP, "am335x-gpio: write of 0x%x to 0x%x\n",
                      (unsigned)val, (unsigned)addr);
        return;
    }
    gpio_update(s);
}

static const MemoryRegionOps gpio_ops = {
    .read = gpio_read,
    .write = gpio_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void gpio_realize(DeviceState *dev, Error **errp)
{
    Am335xGpio *s = AM335X_GPIO(dev);

    memory_region_init_io(&s->iomem, OBJECT(s), &gpio_ops, s, TYPE_AM335X_GPIO,
                          0x1000);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
    sysbus_init_irq(SYS_BUS_DEVICE(s), &s->irq[0]);
    sysbus_init_irq(SYS_BUS_DEVICE(s), &s->irq[1]);
    qdev_init_gpio_in(dev, gpio_set_input, 32);
    qdev_init_gpio_out(dev, s->out, 32);
}

static const VMStateDescription vmstate_gpio = {
    .name = TYPE_AM335X_GPIO,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32(sysconfig, Am335xGpio),
        VMSTATE_UINT32(ctrl, Am335xGpio),
        VMSTATE_UINT32(oe, Am335xGpio),
        VMSTATE_UINT32(dataout, Am335xGpio),
        VMSTATE_UINT32(in, Am335xGpio),
        VMSTATE_UINT32(level0, Am335xGpio),
        VMSTATE_UINT32(level1, Am335xGpio),
        VMSTATE_UINT32(rising, Am335xGpio),
        VMSTATE_UINT32(falling, Am335xGpio),
        VMSTATE_UINT32(raw, Am335xGpio),
        VMSTATE_UINT32_ARRAY(enable, Am335xGpio, 2),
        VMSTATE_UINT32(prev, Am335xGpio),
        VMSTATE_END_OF_LIST()
    }
};

static const Property gpio_props[] = {
    DEFINE_PROP_UINT32("oe-reset", Am335xGpio, oe_reset, 0xffffffff),
    DEFINE_PROP_BOOL("trace", Am335xGpio, trace, false),
    DEFINE_PROP_UINT64("base", Am335xGpio, base, 0),
};

static void gpio_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = gpio_realize;
    device_class_set_legacy_reset(dc, gpio_reset);
    dc->vmsd = &vmstate_gpio;
    device_class_set_props(dc, gpio_props);
}

static const TypeInfo gpio_info = {
    .name = TYPE_AM335X_GPIO,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(Am335xGpio),
    .class_init = gpio_class_init,
};

static void gpio_register_types(void)
{
    type_register_static(&gpio_info);
}

type_init(gpio_register_types)
