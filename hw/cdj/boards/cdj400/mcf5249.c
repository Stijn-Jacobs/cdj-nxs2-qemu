/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Freescale MCF5249 SoC MBAR1 (0x40000000) and MBAR2 (0x80000000) emulation.
 *
 * Implements the blocks needed for CDJ-400 Phase 1 bring-up:
 *   MBAR1: SIM/INTC (IPR/IMR/ICR0-11), Chip Selects, SDRAM ctrl,
 *          Timers 0 & 1 (ptimer @ 70 MHz), UART 0 & 1 (mcf_uart),
 *          plus byte-backed logging stubs for I2C, DMA 0-3, and QSPI.
 *   MBAR2: PLLCR (lock bit 31 set), GPIO 0-63, Secondary INTC,
 *          and byte-backed logging stubs for IIS/Audio and misc regs.
 */
#include "mcf5249.h"
#include "qapi/error.h"
#include "qemu/log.h"
#include "qemu/timer.h"
#include "hw/core/ptimer.h"
#include "hw/core/qdev-properties.h"
#include "hw/m68k/mcf.h"
#include "system/system.h"

#define TIMER_TMR_RST   0x0001
#define TIMER_TMR_CLK   0x0006
#define TIMER_TMR_FRR   0x0008
#define TIMER_TMR_ORI   0x0010
#define TIMER_TMR_OM    0x0020
#define TIMER_TMR_CE    0x00c0

#define TIMER_TER_CAP   0x01
#define TIMER_TER_REF   0x02

/* SIM IPR/IMR bit positions for internal peripherals (ICR0..ICR11 = bits 8..19). */
#define SIM_IRQ_BASE    8
#define SIM_IRQ_SWT     8
#define SIM_IRQ_TIMER0  9
#define SIM_IRQ_TIMER1  10
#define SIM_IRQ_I2C0    11
#define SIM_IRQ_UART0   12
#define SIM_IRQ_UART1   13
#define SIM_IRQ_DMA0    14
#define SIM_IRQ_DMA1    15
#define SIM_IRQ_DMA2    16
#define SIM_IRQ_DMA3    17
#define SIM_IRQ_QSPI    18
#define SIM_NUM_ICRS    12

typedef struct MCF5249Timer {
    uint16_t tmr;
    uint16_t trr;
    uint16_t tcr;
    uint8_t ter;
    ptimer_state *timer;
    qemu_irq irq;
    uint64_t irq_count;
} MCF5249Timer;

struct MCF5249State {
    SysBusDevice parent_obj;

    M68kCPU *cpu;
    MemoryRegion mbar1_mem;
    MemoryRegion mbar2_mem;
    qemu_irq *pic;

    MCF5249Timer timer[2];
    DeviceState *uart[2];
    uint8_t uivr[2];
    uint8_t uip[2];
    uint8_t uop[2];
    uint8_t dma_divr[4];

    /* SIM / INTC registers */
    uint32_t ipr;
    uint32_t imr;
    uint8_t icr[SIM_NUM_ICRS];
    uint8_t swivr;

    /* Byte-backed storage for MBAR1 config/DMA/QSPI and all of MBAR2 */
    uint8_t mbar1_raw[MCF5249_MBAR1_SIZE];
    uint8_t mbar2_raw[MCF5249_MBAR2_SIZE];

    uint32_t unimp_log_count;
};

static uint64_t raw_read(const uint8_t *buf, hwaddr off, unsigned size)
{
    uint64_t v = 0;
    for (unsigned i = 0; i < size; i++) {
        v = (v << 8) | buf[off + i];
    }
    return v;
}

static void raw_write(uint8_t *buf, hwaddr off, uint64_t val, unsigned size)
{
    for (unsigned i = 0; i < size; i++) {
        buf[off + i] = (val >> ((size - 1 - i) * 8)) & 0xff;
    }
}

static void mcf5249_log_unimp(MCF5249State *s, const char *space,
                              bool is_write, hwaddr off, uint64_t val,
                              unsigned size)
{
    if (s->unimp_log_count < 256) {
        s->unimp_log_count++;
        if (is_write) {
            qemu_log_mask(LOG_UNIMP,
                          "cdj400.%s: unimplemented write +0x%03" HWADDR_PRIx
                          " size=%u val=0x%" PRIx64 "\n",
                          space, off, size, val);
        } else {
            qemu_log_mask(LOG_UNIMP,
                          "cdj400.%s: unimplemented read  +0x%03" HWADDR_PRIx
                          " size=%u\n",
                          space, off, size);
        }
    }
}

/* --- Timers ---------------------------------------------------------------- */

static void mcf5249_timer_update(MCF5249Timer *t)
{
    if ((t->tmr & TIMER_TMR_ORI) && (t->ter & TIMER_TER_REF)) {
        qemu_irq_raise(t->irq);
    } else {
        qemu_irq_lower(t->irq);
    }
}

static void mcf5249_timer_reset(MCF5249Timer *t)
{
    t->tmr = 0;
    t->trr = 0xffff;
    t->tcr = 0;
    t->ter = 0;
    if (t->timer) {
        ptimer_transaction_begin(t->timer);
        ptimer_stop(t->timer);
        ptimer_transaction_commit(t->timer);
    }
}

static uint32_t mcf5249_timer_limit(const MCF5249Timer *t)
{
    uint32_t limit = (t->tmr & TIMER_TMR_FRR) ? t->trr : 0xffff;
    return limit ? limit : 0x10000;
}

static void mcf5249_timer_recalibrate(MCF5249Timer *t)
{
    int prescale;
    int clk_mode;

    ptimer_transaction_begin(t->timer);
    ptimer_stop(t->timer);

    if ((t->tmr & TIMER_TMR_RST) == 0) {
        goto out;
    }

    prescale = ((t->tmr >> 8) & 0xff) + 1;
    clk_mode = (t->tmr & TIMER_TMR_CLK) >> 1;
    if (clk_mode == 2) {
        prescale *= 16;
    } else if (clk_mode == 0 || clk_mode == 3) {
        qemu_log_mask(LOG_UNIMP,
                      "mcf5249_timer: clock mode %d not implemented\n",
                      clk_mode);
        goto out;
    }

    ptimer_set_freq(t->timer, MCF5249_BUS_HZ / prescale);
    ptimer_set_limit(t->timer, mcf5249_timer_limit(t), 1);
    ptimer_run(t->timer, 0);

out:
    ptimer_transaction_commit(t->timer);
}

static void mcf5249_timer_trigger(void *opaque)
{
    MCF5249Timer *t = opaque;
    t->ter |= TIMER_TER_REF;
    if (t->tmr & TIMER_TMR_ORI) {
        t->irq_count++;
    }
    mcf5249_timer_update(t);
}

static uint64_t mcf5249_timer_read(MCF5249Timer *t, hwaddr off, unsigned size)
{
    switch (off) {
    case 0x00:
        return t->tmr;
    case 0x04:
        return t->trr;
    case 0x08:
        return t->tcr;
    case 0x0c:
        return (mcf5249_timer_limit(t) - ptimer_get_count(t->timer)) & 0xffff;
    case 0x10:
        return size == 2 ? t->ter : 0;
    case 0x11:
        return t->ter;
    default:
        return 0;
    }
}

static void mcf5249_timer_write(MCF5249Timer *t, hwaddr off, uint64_t val,
                                unsigned size)
{
    switch (off) {
    case 0x00:
        if ((t->tmr & TIMER_TMR_RST) && !(val & TIMER_TMR_RST)) {
            mcf5249_timer_reset(t);
        }
        t->tmr = val & 0xffff;
        mcf5249_timer_recalibrate(t);
        break;
    case 0x04:
        t->trr = val & 0xffff;
        mcf5249_timer_recalibrate(t);
        break;
    case 0x08:
        t->tcr = val & 0xffff;
        break;
    case 0x0c:
        /* ColdFire writes to TCN reset the up-counter to 0. */
        ptimer_transaction_begin(t->timer);
        ptimer_set_count(t->timer, mcf5249_timer_limit(t));
        ptimer_transaction_commit(t->timer);
        break;
    case 0x10:
        if (size == 2) {
            t->ter &= ~(val & 0xff);
        }
        break;
    case 0x11:
        t->ter &= ~(val & 0xff);
        break;
    default:
        break;
    }
    mcf5249_timer_update(t);
}

/* --- Interrupt Controller -------------------------------------------------- */

static void mcf5249_intc_update(MCF5249State *s)
{
    uint32_t active = s->ipr & ~s->imr;
    int best_prio = -1;
    int best_bit = -1;

    if (!active) {
        m68k_set_irq_level(s->cpu, 0, 0);
        return;
    }

    for (int i = 0; i < SIM_NUM_ICRS; i++) {
        int bit = SIM_IRQ_BASE + i;
        if (active & (1u << bit)) {
            uint8_t icr = s->icr[i];
            int ipl = (icr >> 2) & 7;
            int prio = icr & 0x1f;
            if (ipl > 0 && prio > best_prio) {
                best_prio = prio;
                best_bit = bit;
            }
        }
    }

    if (best_bit < 0) {
        m68k_set_irq_level(s->cpu, 0, 0);
        return;
    }

    uint8_t icr = s->icr[best_bit - SIM_IRQ_BASE];
    int level = (icr >> 2) & 7;
    int vector;

    if (icr & 0x80) {
        vector = 24 + level;
    } else {
        switch (best_bit) {
        case SIM_IRQ_SWT:
            vector = s->swivr;
            break;
        case SIM_IRQ_UART0:
            vector = s->uivr[0];
            break;
        case SIM_IRQ_UART1:
            vector = s->uivr[1];
            break;
        case SIM_IRQ_DMA0 ... SIM_IRQ_DMA3:
            vector = s->dma_divr[best_bit - SIM_IRQ_DMA0];
            break;
        default:
            vector = 0x0f;
            break;
        }
    }
    m68k_set_irq_level(s->cpu, level, vector);
}

static void mcf5249_set_irq(void *opaque, int irq, int level)
{
    MCF5249State *s = opaque;
    if (irq < 0 || irq >= 32) {
        return;
    }
    if (level) {
        s->ipr |= 1u << irq;
    } else {
        s->ipr &= ~(1u << irq);
    }
    mcf5249_intc_update(s);
}

/* --- MBAR1 MMIO ------------------------------------------------------------ */

static uint64_t mcf5249_mbar1_read(void *opaque, hwaddr off, unsigned size)
{
    MCF5249State *s = opaque;

    if (off >= 0x140 && off < 0x160) {
        return mcf5249_timer_read(&s->timer[0], off - 0x140, size);
    }
    if (off >= 0x180 && off < 0x1a0) {
        return mcf5249_timer_read(&s->timer[1], off - 0x180, size);
    }
    if (off >= 0x1c0 && off < 0x200) {
        hwaddr uoff = off - 0x1c0;
        if (uoff < 0x20) {
            return mcf_uart_read(s->uart[0], uoff, size);
        }
        switch (uoff) {
        case 0x30: return s->uivr[0];
        case 0x34: return s->uip[0];
        case 0x38: case 0x3c: return s->uop[0];
        }
        return 0;
    }
    if (off >= 0x200 && off < 0x240) {
        hwaddr uoff = off - 0x200;
        if (uoff < 0x20) {
            return mcf_uart_read(s->uart[1], uoff, size);
        }
        switch (uoff) {
        case 0x30: return s->uivr[1];
        case 0x34: return s->uip[1];
        case 0x38: case 0x3c: return s->uop[1];
        }
        return 0;
    }

    /* INTC */
    if (off == 0x40 && size == 4) {
        return s->ipr;
    }
    if (off == 0x44 && size == 4) {
        return s->imr;
    }
    if (off >= 0x4c && off < 0x4c + SIM_NUM_ICRS && size == 1) {
        return s->icr[off - 0x4c];
    }
    if (off == 0x02 && size == 1) {
        return s->swivr;
    }

    /* DMA vector registers */
    if (off == 0x314) return s->dma_divr[0];
    if (off == 0x354) return s->dma_divr[1];
    if (off == 0x394) return s->dma_divr[2];
    if (off == 0x3d4) return s->dma_divr[3];

    /* QSPI (0x400..0x41F) */
    if (off >= 0x400 && off < 0x420) {
        return raw_read(s->mbar1_raw, off, size);
    }

    /* Known config/SIM/CS/SDRAM/I2C/DMA ranges: silent readback */
    if ((off < 0x10) || (off >= 0x80 && off < 0x130) ||
        (off >= 0x280 && off < 0x400)) {
        return raw_read(s->mbar1_raw, off, size);
    }

    mcf5249_log_unimp(s, "mbar1", false, off, 0, size);
    return raw_read(s->mbar1_raw, off, size);
}

static void mcf5249_mbar1_write(void *opaque, hwaddr off, uint64_t val,
                                unsigned size)
{
    MCF5249State *s = opaque;

    if (off >= 0x140 && off < 0x160) {
        mcf5249_timer_write(&s->timer[0], off - 0x140, val, size);
        return;
    }
    if (off >= 0x180 && off < 0x1a0) {
        mcf5249_timer_write(&s->timer[1], off - 0x180, val, size);
        return;
    }
    if (off >= 0x1c0 && off < 0x200) {
        hwaddr uoff = off - 0x1c0;
        if (uoff < 0x20) {
            mcf_uart_write(s->uart[0], uoff, val, size);
            return;
        }
        switch (uoff) {
        case 0x30: s->uivr[0] = val & 0xff; break;
        case 0x34: s->uip[0] = val & 0xff; break;
        case 0x38: s->uop[0] |= val & 0xff; break;
        case 0x3c: s->uop[0] &= ~(val & 0xff); break;
        }
        return;
    }
    if (off >= 0x200 && off < 0x240) {
        hwaddr uoff = off - 0x200;
        if (uoff < 0x20) {
            mcf_uart_write(s->uart[1], uoff, val, size);
            return;
        }
        switch (uoff) {
        case 0x30: s->uivr[1] = val & 0xff; break;
        case 0x34: s->uip[1] = val & 0xff; break;
        case 0x38: s->uop[1] |= val & 0xff; break;
        case 0x3c: s->uop[1] &= ~(val & 0xff); break;
        }
        return;
    }

    if (off == 0x44 && size == 4) {
        s->imr = val;
        mcf5249_intc_update(s);
        return;
    }
    if (off >= 0x4c && off < 0x4c + SIM_NUM_ICRS) {
        for (unsigned i = 0; i < size && (off - 0x4c + i) < SIM_NUM_ICRS; i++) {
            s->icr[off - 0x4c + i] = (val >> ((size - 1 - i) * 8)) & 0xff;
        }
        mcf5249_intc_update(s);
        return;
    }
    if (off == 0x02 && size == 1) {
        s->swivr = val & 0xff;
        return;
    }

    if (off == 0x314) { s->dma_divr[0] = val & 0xff; return; }
    if (off == 0x354) { s->dma_divr[1] = val & 0xff; return; }
    if (off == 0x394) { s->dma_divr[2] = val & 0xff; return; }
    if (off == 0x3d4) { s->dma_divr[3] = val & 0xff; return; }

    /* QSPI (0x400..0x41F): complete transfer immediately when QDLYR.SPE (bit 15) is written. */
    if (off >= 0x400 && off < 0x420) {
        if (off == 0x40c && size == 2) {
            /* QIR: bits 0, 2, 4 (SPIF, ABORT, WCEF) are write-1-to-clear */
            uint16_t cur = raw_read(s->mbar1_raw, 0x40c, 2);
            uint16_t clr = val & 0x0015;
            uint16_t nxt = (val & ~0x0015) | (cur & ~clr);
            raw_write(s->mbar1_raw, 0x40c, nxt, 2);
            return;
        }
        raw_write(s->mbar1_raw, off, val, size);
        if (off == 0x404 && size == 2 && (val & 0x8000)) {
            raw_write(s->mbar1_raw, 0x404, val & ~0x8000, 2);
            s->mbar1_raw[0x40d] |= 0x01; /* QIR.SPIF */
        }
        return;
    }

    raw_write(s->mbar1_raw, off, val, size);

    if ((off < 0x10) || (off == 0x40) || (off >= 0x80 && off < 0x130) ||
        (off >= 0x280 && off < 0x400)) {
        return;
    }
    mcf5249_log_unimp(s, "mbar1", true, off, val, size);
}

static const MemoryRegionOps mcf5249_mbar1_ops = {
    .read = mcf5249_mbar1_read,
    .write = mcf5249_mbar1_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
};

/* --- MBAR2 MMIO ------------------------------------------------------------ */

static uint64_t mcf5249_mbar2_read(void *opaque, hwaddr off, unsigned size)
{
    MCF5249State *s = opaque;
    uint64_t v = raw_read(s->mbar2_raw, off, size);

    /* PLLCR (0x180): report PLL locked (bit 31 = 1) */
    if (off == 0x180 && size == 4) {
        return v | 0x80000000u;
    }
    /* GPIO_READ (0x00) / GPIO1_READ (0xB0) mirror GPIO_OUT when read back;
     * wire XC3S50 FPGA PROG_B (GPIO_OUT[0x04] bit 0) -> INIT_B (0xB2 bit 4) & DONE (0xB1 bit 0). */
    if (off + size <= 0x04) {
        return raw_read(s->mbar2_raw, 0x04 + off, size);
    }
    if (off >= 0xb0 && off + size <= 0xb4) {
        uint8_t gpio1[4];
        bool prog_b = (s->mbar2_raw[0x04] & 0x01) != 0;
        memcpy(gpio1, &s->mbar2_raw[0xb4], 4);
        gpio1[1] = (gpio1[1] & ~0x01) | (prog_b ? 0x01 : 0x00); /* 0xB1: DONE */
        gpio1[2] = (gpio1[2] & ~0x10) | (prog_b ? 0x10 : 0x00); /* 0xB2: INIT_B */
        return raw_read(gpio1, off - 0xb0, size);
    }

    if ((off >= 0x04 && off < 0x10) || (off >= 0xb4 && off < 0xd0) ||
        (off >= 0x140 && off < 0x190)) {
        return v;
    }

    mcf5249_log_unimp(s, "mbar2", false, off, 0, size);
    return v;
}

static void mcf5249_mbar2_write(void *opaque, hwaddr off, uint64_t val,
                                unsigned size)
{
    MCF5249State *s = opaque;
    raw_write(s->mbar2_raw, off, val, size);

    if ((off < 0x10) || (off >= 0xb0 && off < 0xd0) ||
        (off >= 0x140 && off < 0x190)) {
        return;
    }
    mcf5249_log_unimp(s, "mbar2", true, off, val, size);
}

static const MemoryRegionOps mcf5249_mbar2_ops = {
    .read = mcf5249_mbar2_read,
    .write = mcf5249_mbar2_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
};

/* --- Lifecycle & Init ------------------------------------------------------ */

static void mcf5249_soc_reset(DeviceState *dev)
{
    MCF5249State *s = MCF5249_SOC(dev);

    s->ipr = 0;
    s->imr = 0x0003fffe;
    memset(s->icr, 0, sizeof(s->icr));
    s->swivr = 0x0f;
    s->uivr[0] = 0x0f;
    s->uivr[1] = 0x0f;
    memset(s->uip, 0, sizeof(s->uip));
    memset(s->uop, 0, sizeof(s->uop));
    memset(s->dma_divr, 0x0f, sizeof(s->dma_divr));
    memset(s->mbar1_raw, 0, sizeof(s->mbar1_raw));
    memset(s->mbar2_raw, 0, sizeof(s->mbar2_raw));
    raw_write(s->mbar1_raw, 0x00, 0x80, 1); /* RSR: power-on reset */

    mcf5249_timer_reset(&s->timer[0]);
    mcf5249_timer_reset(&s->timer[1]);
    mcf5249_intc_update(s);
}

static void mcf5249_soc_realize(DeviceState *dev, Error **errp)
{
    MCF5249State *s = MCF5249_SOC(dev);

    memory_region_init_io(&s->mbar1_mem, OBJECT(s), &mcf5249_mbar1_ops, s,
                          "mcf5249.mbar1", MCF5249_MBAR1_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->mbar1_mem);

    memory_region_init_io(&s->mbar2_mem, OBJECT(s), &mcf5249_mbar2_ops, s,
                          "mcf5249.mbar2", MCF5249_MBAR2_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->mbar2_mem);

    s->pic = qemu_allocate_irqs(mcf5249_set_irq, s, 32);

    s->timer[0].timer = ptimer_init(mcf5249_timer_trigger, &s->timer[0],
                                    PTIMER_POLICY_LEGACY);
    s->timer[0].irq = s->pic[SIM_IRQ_TIMER0];

    s->timer[1].timer = ptimer_init(mcf5249_timer_trigger, &s->timer[1],
                                    PTIMER_POLICY_LEGACY);
    s->timer[1].irq = s->pic[SIM_IRQ_TIMER1];

    s->uart[0] = mcf_uart_create(s->pic[SIM_IRQ_UART0], serial_hd(0));
    s->uart[1] = mcf_uart_create(s->pic[SIM_IRQ_UART1], serial_hd(1));
}

static const Property mcf5249_soc_properties[] = {
    DEFINE_PROP_LINK("m68k-cpu", MCF5249State, cpu, TYPE_M68K_CPU, M68kCPU *),
};

static void mcf5249_soc_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = mcf5249_soc_realize;
    device_class_set_legacy_reset(dc, mcf5249_soc_reset);
    device_class_set_props(dc, mcf5249_soc_properties);
}

static const TypeInfo mcf5249_soc_info = {
    .name = TYPE_MCF5249_SOC,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(MCF5249State),
    .class_init = mcf5249_soc_class_init,
};

static void mcf5249_register_types(void)
{
    type_register_static(&mcf5249_soc_info);
}

type_init(mcf5249_register_types)

DeviceState *mcf5249_soc_init(M68kCPU *cpu, MemoryRegion *sysmem)
{
    DeviceState *dev = qdev_new(TYPE_MCF5249_SOC);
    object_property_set_link(OBJECT(dev), "m68k-cpu", OBJECT(cpu),
                             &error_abort);
    SysBusDevice *s = SYS_BUS_DEVICE(dev);
    sysbus_realize_and_unref(s, &error_fatal);

    memory_region_add_subregion(sysmem, MCF5249_MBAR1_BASE,
                                sysbus_mmio_get_region(s, 0));
    memory_region_add_subregion(sysmem, MCF5249_MBAR2_BASE,
                                sysbus_mmio_get_region(s, 1));
    return dev;
}

void mcf5249_soc_exit_report(DeviceState *dev)
{
    MCF5249State *s = MCF5249_SOC(dev);
    fprintf(stderr,
            "cdj400: timer0_irqs=%" PRIu64 " timer1_irqs=%" PRIu64
            " ipr=0x%08x imr=0x%08x unimp_logs=%u\n",
            s->timer[0].irq_count, s->timer[1].irq_count,
            s->ipr, s->imr, s->unimp_log_count);
}
