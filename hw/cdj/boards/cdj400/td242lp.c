/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Pioneer CDJ-400 CS3 TransDimension TD242LP (IC113 TDOTG242) USB OTG
 * controller at 0xD0000000.
 *
 * The ColdFire firmware accesses TD242LP 32-bit registers as two consecutive
 * big-endian 16-bit halfwords (low 16 bits at +off, high 16 bits at +off+2,
 * see td242lp_write32/read32 at 0x310ffd30/0x310ffd64), and polls byte
 * +0x00F9 bit 0 (low byte of 16-bit reg 0x00F8) for VBUS/OTG link status.
 * Interrupt output XUSBIRQ (active low) routes to MCF5249 GPIO7 (vec 0x67).
 */
#include "td242lp.h"
#include "mcf5249.h"
#include "qapi/error.h"
#include "hw/core/irq.h"
#include "qemu/log.h"

#define TD242LP_REG_WORDS 0x400 /* 0x0000..0x07FF */
#define TD242LP_REG_STAT_F8 0x00f8

struct CDJ400TD242LPState {
    SysBusDevice parent_obj;

    MemoryRegion iomem;
    DeviceState *soc;
    qemu_irq irq;

    uint16_t regs[TD242LP_REG_WORDS];
    uint64_t reads;
    uint64_t writes;
    uint64_t f8_reads;
    uint32_t unimp_logs;
    bool irq_asserted;
};

static void td242lp_update_irq(CDJ400TD242LPState *s, bool asserted)
{
    s->irq_asserted = asserted;
    qemu_set_irq(s->irq, asserted ? 1 : 0);
    if (s->soc) {
        /* XUSBIRQ on GPIO7 is active low */
        mcf5249_soc_set_gpio7(s->soc, !asserted);
    }
}

static void td242lp_log_unimp(CDJ400TD242LPState *s, bool is_write, hwaddr off,
                              uint64_t val, unsigned size)
{
    if (s->unimp_logs >= 64) {
        return;
    }
    s->unimp_logs++;
    if (is_write) {
        qemu_log_mask(LOG_UNIMP,
                      "cdj400.td242lp: write +0x%04" HWADDR_PRIx
                      " size=%u val=0x%" PRIx64 "\n",
                      off, size, val);
    } else {
        qemu_log_mask(LOG_UNIMP,
                      "cdj400.td242lp: read  +0x%04" HWADDR_PRIx " size=%u\n",
                      off, size);
    }
}

static uint64_t td242lp_read(void *opaque, hwaddr off, unsigned size)
{
    CDJ400TD242LPState *s = opaque;

    s->reads++;
    if (off == TD242LP_REG_STAT_F8 || off == TD242LP_REG_STAT_F8 + 1) {
        s->f8_reads++;
    } else {
        td242lp_log_unimp(s, false, off, 0, size);
    }

    if (off + size > TD242LP_REG_WORDS * 2) {
        return 0;
    }

    uint16_t w = s->regs[off >> 1];
    switch (size) {
    case 1:
        return (off & 1) ? (w & 0xff) : ((w >> 8) & 0xff);
    case 2:
        return w;
    case 4:
        return ((uint32_t)w << 16) | s->regs[(off >> 1) + 1];
    default:
        return 0;
    }
}

static void td242lp_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    CDJ400TD242LPState *s = opaque;

    s->writes++;
    td242lp_log_unimp(s, true, off, val, size);

    if (off + size > TD242LP_REG_WORDS * 2) {
        return;
    }

    hwaddr idx = off >> 1;
    switch (size) {
    case 1:
        if (off & 1) {
            s->regs[idx] = (s->regs[idx] & 0xff00) | (val & 0x00ff);
        } else {
            s->regs[idx] = (s->regs[idx] & 0x00ff) | ((val & 0x00ff) << 8);
        }
        break;
    case 2:
        s->regs[idx] = val & 0xffff;
        break;
    case 4:
        s->regs[idx] = (val >> 16) & 0xffff;
        s->regs[idx + 1] = val & 0xffff;
        break;
    default:
        break;
    }
}

static const MemoryRegionOps td242lp_ops = {
    .read = td242lp_read,
    .write = td242lp_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
};

static void cdj400_td242lp_reset(DeviceState *dev)
{
    CDJ400TD242LPState *s = CDJ400_TD242LP(dev);

    memset(s->regs, 0, sizeof(s->regs));
    s->reads = 0;
    s->writes = 0;
    s->f8_reads = 0;
    s->unimp_logs = 0;
    td242lp_update_irq(s, false);
}

static void cdj400_td242lp_realize(DeviceState *dev, Error **errp)
{
    CDJ400TD242LPState *s = CDJ400_TD242LP(dev);

    memory_region_init_io(&s->iomem, OBJECT(s), &td242lp_ops, s,
                          "cdj400.td242lp", CDJ400_TD242LP_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
    qdev_init_gpio_out(dev, &s->irq, 1);
}

static void cdj400_td242lp_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = cdj400_td242lp_realize;
    device_class_set_legacy_reset(dc, cdj400_td242lp_reset);
}

static const TypeInfo cdj400_td242lp_info = {
    .name = TYPE_CDJ400_TD242LP,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(CDJ400TD242LPState),
    .class_init = cdj400_td242lp_class_init,
};

static void cdj400_td242lp_register_types(void)
{
    type_register_static(&cdj400_td242lp_info);
}

type_init(cdj400_td242lp_register_types)

DeviceState *cdj400_td242lp_init(MemoryRegion *sysmem, DeviceState *mcf5249_soc)
{
    DeviceState *dev = qdev_new(TYPE_CDJ400_TD242LP);
    CDJ400TD242LPState *s = CDJ400_TD242LP(dev);
    SysBusDevice *sbd = SYS_BUS_DEVICE(dev);

    s->soc = mcf5249_soc;
    sysbus_realize_and_unref(sbd, &error_fatal);
    memory_region_add_subregion(sysmem, CDJ400_TD242LP_BASE,
                                sysbus_mmio_get_region(sbd, 0));
    return dev;
}

void cdj400_td242lp_set_vbus(CDJ400TD242LPState *s, bool present)
{
    if (present) {
        s->regs[TD242LP_REG_STAT_F8 >> 1] |= 0x0001;
    } else {
        s->regs[TD242LP_REG_STAT_F8 >> 1] &= ~0x0001;
    }
}

void cdj400_td242lp_dump_stats(DeviceState *dev)
{
    CDJ400TD242LPState *s = CDJ400_TD242LP(dev);
    fprintf(stderr,
            "cdj400.td242lp: reads=%" PRIu64 " writes=%" PRIu64
            " f8_reads=%" PRIu64 " unimp_logs=%u\n",
            s->reads, s->writes, s->f8_reads, s->unimp_logs);
}
