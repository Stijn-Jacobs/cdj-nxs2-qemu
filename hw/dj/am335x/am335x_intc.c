/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x interrupt controller (AM335x TRM, chapter 6, MPU INTC).
 *
 * A line is pending when its input or its software-set bit is up and it is
 * not masked. The best pending line of each kind (IRQ, FIQ) is the one with
 * the lowest priority number, the lowest line number on a tie. An IRQ also
 * has to beat the threshold. The CPU reads SIR_IRQ for the line and writes
 * CONTROL.NEWIRQAGR when it is done; the output stays down in between.
 */
#include "qemu/osdep.h"
#include "qemu/log.h"
#include "hw/core/irq.h"
#include "migration/vmstate.h"
#include "am335x_intc.h"

#define REG_REVISION    0x00
#define REG_SYSCONFIG   0x10
#define REG_SYSSTATUS   0x14
#define REG_SIR_IRQ     0x40
#define REG_SIR_FIQ     0x44
#define REG_CONTROL     0x48
#define REG_PROTECTION  0x4c
#define REG_IDLE        0x50
#define REG_IRQ_PRIO    0x60
#define REG_FIQ_PRIO    0x64
#define REG_THRESHOLD   0x68
#define REG_BANK        0x80    /* ITR, MIR, MIR_CLEAR, MIR_SET, ISR_SET,
                                 * ISR_CLEAR, PENDING_IRQ, PENDING_FIQ */
#define REG_ILR         0x100

#define CONTROL_NEWIRQ  (1u << 0)
#define CONTROL_NEWFIQ  (1u << 1)
#define SPURIOUS        0xffffffffu

/* Priority 0x40 is what IRQ_PRIORITY reads with nothing pending. */
#define NO_PRIO         0x40

static int intc_best(Am335xIntc *s, bool fiq, uint32_t *prio)
{
    int best = -1;
    uint32_t best_prio = NO_PRIO;

    for (int n = 0; n < AM335X_INTC_LINES; n++) {
        uint32_t bit = 1u << (n & 31);
        uint32_t p = (s->ilr[n] >> 2) & 0x3f;

        if (!((s->itr[n / 32] | s->isr[n / 32]) & ~s->mir[n / 32] & bit)) {
            continue;
        }
        if (!!(s->ilr[n] & 1) != fiq) {
            continue;
        }
        if (!fiq && s->threshold < NO_PRIO && p >= s->threshold) {
            continue;
        }
        if (p < best_prio) {
            best = n;
            best_prio = p;
        }
    }
    if (prio) {
        *prio = best_prio;
    }
    return best;
}

static void intc_update(Am335xIntc *s)
{
    qemu_set_irq(s->irq, !s->irq_held && intc_best(s, false, NULL) >= 0);
    qemu_set_irq(s->fiq, !s->fiq_held && intc_best(s, true, NULL) >= 0);
}

static void intc_set_line(void *opaque, int n, int level)
{
    Am335xIntc *s = opaque;
    uint32_t bit = 1u << (n & 31);

    if (level) {
        s->itr[n / 32] |= bit;
    } else {
        s->itr[n / 32] &= ~bit;
    }
    intc_update(s);
}

static uint32_t intc_pending(Am335xIntc *s, int bank, bool fiq)
{
    uint32_t v = 0;

    for (int i = 0; i < 32; i++) {
        if ((s->ilr[bank * 32 + i] & 1) == fiq) {
            v |= 1u << i;
        }
    }
    return (s->itr[bank] | s->isr[bank]) & ~s->mir[bank] & v;
}

static uint64_t intc_read(void *opaque, hwaddr addr, unsigned size)
{
    Am335xIntc *s = opaque;
    uint32_t prio;
    int n;

    if (addr >= REG_ILR && addr < REG_ILR + 4 * AM335X_INTC_LINES) {
        return s->ilr[(addr - REG_ILR) / 4];
    }
    if (addr >= REG_BANK && addr < REG_BANK + 0x20 * 4) {
        int bank = (addr - REG_BANK) / 0x20;

        switch ((addr - REG_BANK) % 0x20) {
        case 0x00:
            return s->itr[bank];
        case 0x04:
        case 0x08:
        case 0x0c:
            return s->mir[bank];
        case 0x10:
        case 0x14:
            return s->isr[bank];
        case 0x18:
            return intc_pending(s, bank, false);
        case 0x1c:
            return intc_pending(s, bank, true);
        }
    }

    switch (addr) {
    case REG_REVISION:
        return 0x50;
    case REG_SYSCONFIG:
        return s->sysconfig;
    case REG_SYSSTATUS:
        return 1;               /* reset done */
    case REG_SIR_IRQ:
        n = intc_best(s, false, NULL);
        if (n < 0) {
            return SPURIOUS;
        }
        s->taken[n]++;
        s->irq_held = true;
        intc_update(s);
        return n;
    case REG_SIR_FIQ:
        n = intc_best(s, true, NULL);
        if (n < 0) {
            return SPURIOUS;
        }
        s->fiq_held = true;
        intc_update(s);
        return n;
    case REG_IRQ_PRIO:
        intc_best(s, false, &prio);
        return prio;
    case REG_FIQ_PRIO:
        intc_best(s, true, &prio);
        return prio;
    case REG_THRESHOLD:
        return s->threshold;
    case REG_PROTECTION:
    case REG_IDLE:
    case REG_CONTROL:
        return 0;
    }
    qemu_log_mask(LOG_UNIMP, "am335x-intc: read of 0x%x\n", (unsigned)addr);
    return 0;
}

static void intc_reset(DeviceState *dev)
{
    Am335xIntc *s = AM335X_INTC(dev);

    memset(s->isr, 0, sizeof(s->isr));
    memset(s->ilr, 0, sizeof(s->ilr));
    memset(s->mir, 0xff, sizeof(s->mir));
    s->threshold = 0xff;
    s->sysconfig = 0;
    s->irq_held = s->fiq_held = false;
    intc_update(s);
}

static void intc_write(void *opaque, hwaddr addr, uint64_t val, unsigned size)
{
    Am335xIntc *s = opaque;

    if (addr >= REG_ILR && addr < REG_ILR + 4 * AM335X_INTC_LINES) {
        s->ilr[(addr - REG_ILR) / 4] = val & 0xfd;
        intc_update(s);
        return;
    }
    if (addr >= REG_BANK && addr < REG_BANK + 0x20 * 4) {
        int bank = (addr - REG_BANK) / 0x20;

        switch ((addr - REG_BANK) % 0x20) {
        case 0x04:
            s->mir[bank] = val;
            break;
        case 0x08:
            s->mir[bank] &= ~(uint32_t)val;
            break;
        case 0x0c:
            s->mir[bank] |= val;
            break;
        case 0x10:
            s->isr[bank] |= val;
            break;
        case 0x14:
            s->isr[bank] &= ~(uint32_t)val;
            break;
        default:
            break;
        }
        intc_update(s);
        return;
    }

    switch (addr) {
    case REG_SYSCONFIG:
        s->sysconfig = val & ~2u;
        if (val & 2) {
            intc_reset(DEVICE(s));
        }
        break;
    case REG_CONTROL:
        if (val & CONTROL_NEWIRQ) {
            s->irq_held = false;
        }
        if (val & CONTROL_NEWFIQ) {
            s->fiq_held = false;
        }
        intc_update(s);
        break;
    case REG_THRESHOLD:
        s->threshold = val & 0xff;
        intc_update(s);
        break;
    case REG_PROTECTION:
    case REG_IDLE:
        break;
    default:
        qemu_log_mask(LOG_UNIMP, "am335x-intc: write of 0x%x to 0x%x\n",
                      (unsigned)val, (unsigned)addr);
    }
}

static const MemoryRegionOps intc_ops = {
    .read = intc_read,
    .write = intc_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void intc_realize(DeviceState *dev, Error **errp)
{
    Am335xIntc *s = AM335X_INTC(dev);

    memory_region_init_io(&s->iomem, OBJECT(s), &intc_ops, s,
                          TYPE_AM335X_INTC, 0x1000);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
    sysbus_init_irq(SYS_BUS_DEVICE(s), &s->irq);
    sysbus_init_irq(SYS_BUS_DEVICE(s), &s->fiq);
    qdev_init_gpio_in(dev, intc_set_line, AM335X_INTC_LINES);
}

static const VMStateDescription vmstate_intc = {
    .name = TYPE_AM335X_INTC,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32_ARRAY(itr, Am335xIntc, AM335X_INTC_LINES / 32),
        VMSTATE_UINT32_ARRAY(isr, Am335xIntc, AM335X_INTC_LINES / 32),
        VMSTATE_UINT32_ARRAY(mir, Am335xIntc, AM335X_INTC_LINES / 32),
        VMSTATE_UINT32_ARRAY(ilr, Am335xIntc, AM335X_INTC_LINES),
        VMSTATE_UINT32(threshold, Am335xIntc),
        VMSTATE_UINT32(sysconfig, Am335xIntc),
        VMSTATE_BOOL(irq_held, Am335xIntc),
        VMSTATE_BOOL(fiq_held, Am335xIntc),
        VMSTATE_END_OF_LIST()
    }
};

static void intc_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = intc_realize;
    device_class_set_legacy_reset(dc, intc_reset);
    dc->vmsd = &vmstate_intc;
}

static const TypeInfo intc_info = {
    .name = TYPE_AM335X_INTC,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(Am335xIntc),
    .class_init = intc_class_init,
};

static void intc_register_types(void)
{
    type_register_static(&intc_info);
}

type_init(intc_register_types)
