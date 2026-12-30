/* SPDX-License-Identifier: GPL-2.0-or-later */
/* 66AK2G BOOT_CFG and Power Sleep Controller */
#include "qemu/osdep.h"
#include "qemu/error-report.h"
#include "qemu/timer.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "k2g.h"

static uint64_t cfg_read(void *opaque, hwaddr off, unsigned size)
{
    return k2g_bootcfg_read(&K2G_SYSCTL(opaque)->cfg, off);
}

static void cfg_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    K2gSysctl *s = opaque;
    int core = k2g_bootcfg_write(&s->cfg, off, val);

    if (core == K2G_IPC_DSP) {
        qemu_irq_pulse(s->ipc[0]);
    } else if (core == K2G_IPC_ARM) {
        qemu_irq_pulse(s->ipc[1]);
    }
}

static uint64_t psc_read(void *opaque, hwaddr off, unsigned size)
{
    return k2g_psc_read(&K2G_SYSCTL(opaque)->psc, off);
}

static void psc_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    K2gSysctl *s = opaque;
    bool ran = k2g_psc_runs(&s->psc, K2G_LPSC_DSP), runs;

    k2g_psc_write(&s->psc, off, val);
    runs = k2g_psc_runs(&s->psc, K2G_LPSC_DSP);
    if (!ran && runs) {
        info_report("k2g: the DSP is let go at 0x%08x, t=%.3fs",
                    s->cfg.regs[K2G_BOOTCFG_DSP_BOOT / 4] & ~0x3ffu,
                    qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) / 1000.0);
    }
    /* after a chip reset the DSP is in its own ROM until the first change */
    if (ran != runs) {
        qemu_set_irq(s->dsp_run, runs);
    }
}

static const MemoryRegionOps cfg_ops = {
    .read = cfg_read, .write = cfg_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static const MemoryRegionOps psc_ops = {
    .read = psc_read, .write = psc_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void sysctl_reset(DeviceState *dev)
{
    K2gSysctl *s = K2G_SYSCTL(dev);

    k2g_bootcfg_reset(&s->cfg);
    k2g_psc_reset(&s->psc);
}

static void sysctl_realize(DeviceState *dev, Error **errp)
{
    K2gSysctl *s = K2G_SYSCTL(dev);
    SysBusDevice *sbd = SYS_BUS_DEVICE(dev);

    memory_region_init_io(&s->cfg_mr, OBJECT(s), &cfg_ops, s, "k2g.bootcfg",
                          K2G_BOOTCFG_SIZE);
    memory_region_init_io(&s->psc_mr, OBJECT(s), &psc_ops, s, "k2g.psc",
                          0x1000);
    sysbus_init_mmio(sbd, &s->cfg_mr);
    sysbus_init_mmio(sbd, &s->psc_mr);
    sysbus_init_irq(sbd, &s->ipc[0]);
    sysbus_init_irq(sbd, &s->ipc[1]);
    sysbus_init_irq(sbd, &s->dsp_run);
}

static const Property sysctl_props[] = {
    DEFINE_PROP_UINT32("speed-mhz", K2gSysctl, cfg.speed_mhz, 1000),
};

static void sysctl_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = sysctl_realize;
    device_class_set_legacy_reset(dc, sysctl_reset);
    device_class_set_props(dc, sysctl_props);
}

static const TypeInfo sysctl_info = {
    .name = TYPE_K2G_SYSCTL,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(K2gSysctl),
    .class_init = sysctl_class_init,
};

static void sysctl_register(void)
{
    type_register_static(&sysctl_info);
}

type_init(sysctl_register)
