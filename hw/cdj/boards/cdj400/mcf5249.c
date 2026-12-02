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
#include "system/address-spaces.h"
#include "system/system.h"

#define TIMER_TMR_RST   0x0001
#define TIMER_TMR_CLK   0x0006
#define TIMER_TMR_FRR   0x0008
#define TIMER_TMR_ORI   0x0010
#define TIMER_TMR_OM    0x0020
#define TIMER_TMR_CE    0x00c0

#define TIMER_TER_CAP   0x01
#define TIMER_TER_REF   0x02

#define ADC_CONFIG      0x402
#define ADC_VALUE       0x406
#define ADC_IRQ_ENABLE  0x0040
#define ADC_IRQ_STATUS  0x0080
#define ADC_CLK_SELECT  0x000f

#define DMA1_SAR        0x340
#define DMA1_DAR        0x344
#define DMA1_DCR        0x348
#define DMA1_BCR        0x34c
#define DMA1_DSR        0x350
#define DMA1_DIVR       0x354

#define DMA_DCR_INT     (1u << 31)
#define DMA_DCR_SINC    (1u << 22)
#define DMA_DCR_DSIZE16 (2u << 17)
#define DMA_DCR_START   (1u << 16)
#define DMA_DSR_CE      (1u << 6)
#define DMA_DSR_BES     (1u << 5)
#define DMA_DSR_BED     (1u << 4)
#define DMA_DSR_DONE    (1u << 0)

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

    /* Panel-link GPIO0 pulse + MBAR2 GPIO0..7 / ADC interrupt state */
    QEMUTimer *gpio0_timer;
    QEMUTimer *adc_timer;
    uint8_t gpio0_level;
    uint8_t gpio1_level;
    uint8_t gpio2_level;
    uint8_t gpio7_level;
    uint32_t gpio_int_stat;
    uint32_t gpio_int_en;
    bool adc_irq_pending;
    uint64_t gpio0_irqs;
    uint64_t gpio1_irqs;
    uint64_t gpio2_irqs;
    uint64_t gpio7_irqs;
    uint64_t adc_irqs;

    /* QSPI RAM + DSP56371 peer signals */
    uint16_t qspi_tx[16];
    uint16_t qspi_rx[16];
    uint16_t qspi_cmd[16];
    uint16_t qspi_qar;
    MCF5249QspiPeer qspi_peer;
    bool dsp_dreq;
    bool dsp_cs_active;
    bool dsp_rst_released;
    uint8_t dsp_play;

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
    uint32_t gpio_active = s->gpio_int_stat & s->gpio_int_en;
    uint32_t intpri5 = raw_read(s->mbar2_raw, 0x150, 4);
    int best_prio = -1;
    int best_level = 0;
    int best_vector = 0;

    for (int i = 0; i < SIM_NUM_ICRS; i++) {
        int bit = SIM_IRQ_BASE + i;
        if (active & (1u << bit)) {
            uint8_t icr = s->icr[i];
            int ipl = (icr >> 2) & 7;
            int prio = icr & 0x1f;
            if (ipl > 0 && prio > best_prio) {
                best_prio = prio;
                best_level = ipl;
                if (icr & 0x80) {
                    best_vector = 24 + ipl;
                } else {
                    switch (bit) {
                    case SIM_IRQ_SWT:
                        best_vector = s->swivr;
                        break;
                    case SIM_IRQ_UART0:
                        best_vector = s->uivr[0];
                        break;
                    case SIM_IRQ_UART1:
                        best_vector = s->uivr[1];
                        break;
                    case SIM_IRQ_DMA0 ... SIM_IRQ_DMA3:
                        best_vector = s->dma_divr[bit - SIM_IRQ_DMA0];
                        break;
                    default:
                        best_vector = 0x0f;
                        break;
                    }
                }
            }
        }
    }

    for (int i = 0; i < 8; i++) {
        /* Bits 7:0 = rising-edge GPIO0..7; bits 15:8 = falling-edge GPIO0..7 */
        if (gpio_active & ((1u << i) | (1u << (i + 8)))) {
            int ipl = (intpri5 >> (4 * i)) & 7;
            int prio = ipl << 2;
            if (ipl > 0 && prio > best_prio) {
                best_prio = prio;
                best_level = ipl;
                best_vector = s->mbar2_raw[0x16b] + 32 + i;
            }
        }
    }

    /* Source 63 (ADC conversion complete): INTPRI8 (0x15C) bits 31:28 */
    if (s->adc_irq_pending &&
        (raw_read(s->mbar2_raw, ADC_CONFIG, 2) & ADC_IRQ_ENABLE)) {
        int ipl = (raw_read(s->mbar2_raw, 0x15c, 4) >> 28) & 7;
        int prio = ipl << 2;
        if (ipl > 0 && prio > best_prio) {
            best_prio = prio;
            best_level = ipl;
            best_vector = s->mbar2_raw[0x16b] + 63;
        }
    }

    m68k_set_irq_level(s->cpu, best_level, best_vector);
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

static void mcf5249_dma1_write_dcr(MCF5249State *s, uint32_t control)
{
    uint32_t source = raw_read(s->mbar1_raw, DMA1_SAR, 4);
    uint32_t dest = raw_read(s->mbar1_raw, DMA1_DAR, 4);
    uint32_t count = raw_read(s->mbar1_raw, DMA1_BCR, 4) & 0xffff;
    uint8_t status = DMA_DSR_DONE;
    const uint32_t audio_mode = DMA_DCR_SINC | DMA_DCR_DSIZE16;

    raw_write(s->mbar1_raw, DMA1_DCR, control & ~DMA_DCR_START, 4);
    if (!(control & DMA_DCR_START)) {
        return;
    }

    /* Firmware uses software-start DMA1 to move 32-bit RAM words into
     * the 16-bit FPGA audio FIFO with a fixed destination address. */
    if ((control & ~(DMA_DCR_INT | DMA_DCR_START)) != audio_mode ||
        (source & 3) || (count & 3) || (dest & 1)) {
        status |= DMA_DSR_CE;
    } else {
        while (count != 0) {
            uint8_t word[4];

            if (address_space_read(&address_space_memory, source,
                                   MEMTXATTRS_UNSPECIFIED, word, sizeof(word))) {
                status |= DMA_DSR_BES;
                break;
            }
            if (address_space_write(&address_space_memory, dest,
                                    MEMTXATTRS_UNSPECIFIED, word, 2) ||
                address_space_write(&address_space_memory, dest,
                                    MEMTXATTRS_UNSPECIFIED, word + 2, 2)) {
                status |= DMA_DSR_BED;
                break;
            }
            source += sizeof(word);
            count -= sizeof(word);
        }
        raw_write(s->mbar1_raw, DMA1_SAR, source, 4);
        raw_write(s->mbar1_raw, DMA1_BCR, count, 4);
    }
    raw_write(s->mbar1_raw, DMA1_DSR, status, 1);
    mcf5249_set_irq(s, SIM_IRQ_DMA1, (control & DMA_DCR_INT) != 0);
}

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
    if (off == DMA1_DIVR) return s->dma_divr[1];
    if (off == 0x394) return s->dma_divr[2];
    if (off == 0x3d4) return s->dma_divr[3];

    /* QSPI (0x400..0x41F) */
    if (off >= 0x400 && off < 0x420) {
        if (off == 0x410 && size == 2) {
            return s->qspi_qar;
        }
        if (off == 0x414 && size == 2) {
            uint16_t qar = s->qspi_qar;
            uint16_t v = 0;
            if (qar < 0x10) {
                v = s->qspi_tx[qar];
            } else if (qar < 0x20) {
                v = s->qspi_rx[qar - 0x10];
            } else if (qar < 0x30) {
                v = s->qspi_cmd[qar - 0x20];
            }
            s->qspi_qar = (qar + 1) & 0x3f;
            return v;
        }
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
    if (off == DMA1_DIVR) { s->dma_divr[1] = val & 0xff; return; }
    if (off == 0x394) { s->dma_divr[2] = val & 0xff; return; }
    if (off == 0x3d4) { s->dma_divr[3] = val & 0xff; return; }

    if (off == DMA1_DCR && size == 4) {
        mcf5249_dma1_write_dcr(s, val);
        return;
    }
    if (off == DMA1_DSR && size == 1) {
        if (val & DMA_DSR_DONE) {
            raw_write(s->mbar1_raw, DMA1_DSR, 0, 1);
            mcf5249_set_irq(s, SIM_IRQ_DMA1, 0);
        }
        return;
    }

    /* QSPI (0x400..0x41F): RAM access via QAR/QDR + immediate QDLYR.SPE transfer. */
    if (off >= 0x400 && off < 0x420) {
        if (off == 0x40c && size == 2) {
            /* QIR: bits 0, 2, 4 (SPIF, ABORT, WCEF) are write-1-to-clear */
            uint16_t cur = raw_read(s->mbar1_raw, 0x40c, 2);
            uint16_t clr = val & 0x0015;
            uint16_t nxt = (val & ~0x0015) | (cur & ~clr);
            raw_write(s->mbar1_raw, 0x40c, nxt, 2);
            return;
        }
        if (off == 0x410 && size == 2) {
            s->qspi_qar = val & 0x3f;
            return;
        }
        if (off == 0x414 && size == 2) {
            uint16_t qar = s->qspi_qar;
            if (qar < 0x10) {
                s->qspi_tx[qar] = val & 0xffff;
            } else if (qar < 0x20) {
                s->qspi_rx[qar - 0x10] = val & 0xffff;
            } else if (qar < 0x30) {
                s->qspi_cmd[qar - 0x20] = val & 0xffff;
            }
            s->qspi_qar = (qar + 1) & 0x3f;
            return;
        }
        raw_write(s->mbar1_raw, off, val, size);
        if (off == 0x404 && size == 2 && (val & 0x8000)) {
            uint16_t qwr = raw_read(s->mbar1_raw, 0x408, 2);
            unsigned newqp = qwr & 0x000f;
            unsigned endqp = (qwr >> 8) & 0x000f;
            for (unsigned idx = newqp; idx <= endqp && idx < 16; idx++) {
                uint8_t tx = s->qspi_tx[idx] & 0xff;
                uint8_t rx = s->qspi_peer.xfer
                    ? s->qspi_peer.xfer(s->qspi_peer.opaque, tx)
                    : 0xff;
                s->qspi_rx[idx] = rx;
            }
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

static void mcf5249_adc_schedule(MCF5249State *s, uint16_t config)
{
    unsigned divisor = 1u << MIN(config & ADC_CLK_SELECT, 8);
    int64_t period = DIV_ROUND_UP(4096 * NANOSECONDS_PER_SECOND * divisor,
                                  MCF5249_BUS_HZ);

    timer_mod_ns(s->adc_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + period);
}

static uint64_t mcf5249_mbar2_read(void *opaque, hwaddr off, unsigned size)
{
    MCF5249State *s = opaque;
    uint64_t v = raw_read(s->mbar2_raw, off, size);

    /* PLLCR (0x180): report PLL locked (bit 31 = 1) */
    if (off == 0x180 && size == 4) {
        return v | 0x80000000u;
    }
    if (off == ADC_CONFIG && size == 2) {
        return v | (s->adc_irq_pending ? ADC_IRQ_STATUS : 0);
    }
    /* GPIO_READ (0x00) / GPIO1_READ (0xB0) mirror GPIO_OUT when read back;
     * wire GPIO0 (0x03 bit 0) to the Panel link handshake pulse,
     * wire GPIO1 (0x03 bit 1) to active-low TD242LP XUSBIRQ,
     * wire GPIO2 (0x03 bit 2) to active-low FPGADREQ,
     * wire GPIO7 (0x03 bit 7) to the DAC ZERO net, and
     * wire XC3S50 FPGA PROG_B (GPIO_OUT[0x04] bit 0) -> INIT_B (0xB2 bit 4) & DONE (0xB1 bit 0). */
    if (off + size <= 0x04) {
        uint8_t gpio0[4];
        memcpy(gpio0, &s->mbar2_raw[0x04], 4);
        gpio0[3] = (gpio0[3] & ~0x87) | (s->gpio0_level & 0x01) |
                   ((s->gpio1_level & 0x01) << 1) |
                   ((s->gpio2_level & 0x01) << 2) |
                   ((s->gpio7_level & 0x01) << 7);
        return raw_read(gpio0, off, size);
    }
    if (off >= 0xc0 && off + size <= 0xc4) {
        uint8_t stat[4];
        raw_write(stat, 0, s->gpio_int_stat, 4);
        return raw_read(stat, off - 0xc0, size);
    }
    if (off >= 0xc4 && off + size <= 0xc8) {
        uint8_t en[4];
        raw_write(en, 0, s->gpio_int_en, 4);
        return raw_read(en, off - 0xc4, size);
    }
    if (off >= 0xb0 && off + size <= 0xb4) {
        uint8_t gpio1[4];
        bool prog_b = (s->mbar2_raw[0x04] & 0x01) != 0;
        memcpy(gpio1, &s->mbar2_raw[0xb4], 4);
        gpio1[1] = (gpio1[1] & ~0x01) | (prog_b ? 0x01 : 0x00); /* 0xB1: DONE */
        gpio1[2] = (gpio1[2] & ~0x10) | (prog_b ? 0x10 : 0x00); /* 0xB2: INIT_B */
        gpio1[3] = (gpio1[3] & ~0x80) | (s->dsp_dreq ? 0x80 : 0x00); /* 0xB3: DSPDREQ */
        return raw_read(gpio1, off - 0xb0, size);
    }

    if ((off >= 0x04 && off < 0x10) || (off >= 0xb4 && off < 0xd0) ||
        (off >= 0x140 && off < 0x190) || (off >= 0x400 && off < 0x410)) {
        return v;
    }

    mcf5249_log_unimp(s, "mbar2", false, off, 0, size);
    return v;
}

static void mcf5249_mbar2_write(void *opaque, hwaddr off, uint64_t val,
                                unsigned size)
{
    MCF5249State *s = opaque;

    if (off >= 0xc0 && off + size <= 0xc4) {
        uint8_t clr[4] = { 0 };
        raw_write(clr, off - 0xc0, val, size);
        s->gpio_int_stat &= ~raw_read(clr, 0, 4);
        mcf5249_intc_update(s);
        return;
    }
    if (off >= 0xc4 && off + size <= 0xc8) {
        raw_write(s->mbar2_raw, off, val, size);
        s->gpio_int_en = raw_read(s->mbar2_raw, 0xc4, 4);
        mcf5249_intc_update(s);
        return;
    }

    /* ADCONFIG bit 7 reads as pending and clears the interrupt on write.
     * Bit 6 gates interrupts from the periodic 4096-clock conversions. */
    if (off == ADC_CONFIG && size == 2) {
        uint16_t old = raw_read(s->mbar2_raw, ADC_CONFIG, 2);

        if (val & ADC_IRQ_STATUS) {
            s->adc_irq_pending = false;
        }
        raw_write(s->mbar2_raw, ADC_CONFIG, val & ~ADC_IRQ_STATUS, 2);
        if (!(val & ADC_IRQ_ENABLE)) {
            timer_del(s->adc_timer);
        } else if (!(old & ADC_IRQ_ENABLE) || ((old ^ val) & ADC_CLK_SELECT)) {
            mcf5249_adc_schedule(s, val);
        }
        mcf5249_intc_update(s);
        return;
    }
    if (off == ADC_VALUE && size == 2) {
        return;
    }

    raw_write(s->mbar2_raw, off, val, size);

    /* XDSPCS: MBAR2 +0x04 bit 5 (active low) */
    if (off <= 0x07 && off + size > 0x04) {
        bool cs_active = (s->mbar2_raw[0x04] & 0x20) == 0;
        if (cs_active != s->dsp_cs_active) {
            s->dsp_cs_active = cs_active;
            if (s->qspi_peer.cs) {
                s->qspi_peer.cs(s->qspi_peer.opaque, cs_active);
            }
        }
    }

    /* DSPRST: MBAR2 +0xB5 bit 2 (high = reset released) */
    if (off <= 0xb7 && off + size > 0xb5) {
        bool rst_released = (s->mbar2_raw[0xb5] & 0x04) != 0;
        if (rst_released != s->dsp_rst_released) {
            s->dsp_rst_released = rst_released;
            if (s->qspi_peer.rst) {
                s->qspi_peer.rst(s->qspi_peer.opaque, rst_released);
            }
        }
    }

    /* DSP PLAY (PF10): MBAR2 +0xB7 bit 6 (GPIO38, high = audio enabled) */
    if (off <= 0xb7 && off + size > 0xb7) {
        qatomic_set(&s->dsp_play, (s->mbar2_raw[0xb7] & 0x40) != 0);
    }

    if ((off < 0x10) || (off >= 0xb0 && off < 0xd0) ||
        (off >= 0x140 && off < 0x190) || (off >= 0x400 && off < 0x410)) {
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

static void mcf5249_adc_tick(void *opaque)
{
    MCF5249State *s = opaque;
    uint16_t config = raw_read(s->mbar2_raw, ADC_CONFIG, 2);

    if (config & ADC_IRQ_ENABLE) {
        raw_write(s->mbar2_raw, ADC_VALUE, 0x0800, 2);
        s->adc_irq_pending = true;
        s->adc_irqs++;
        mcf5249_intc_update(s);
        mcf5249_adc_schedule(s, config);
    }
}

static void mcf5249_gpio0_tick(void *opaque)
{
    MCF5249State *s = opaque;

    s->gpio0_level ^= 1;
    if (s->gpio0_level) {
        s->gpio_int_stat |= 1u;
        if (s->gpio_int_en & 1u) {
            s->gpio0_irqs++;
        }
        mcf5249_intc_update(s);
    }
    timer_mod_ns(s->gpio0_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 5000000);
}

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
    s->gpio0_level = 1;
    s->gpio1_level = 1;
    s->gpio2_level = 1;
    s->gpio7_level = 1;
    s->gpio_int_stat = 0;
    s->gpio_int_en = 0;
    s->adc_irq_pending = false;
    s->gpio0_irqs = 0;
    s->gpio1_irqs = 0;
    s->gpio2_irqs = 0;
    s->gpio7_irqs = 0;
    s->adc_irqs = 0;
    memset(s->qspi_tx, 0, sizeof(s->qspi_tx));
    memset(s->qspi_rx, 0, sizeof(s->qspi_rx));
    memset(s->qspi_cmd, 0, sizeof(s->qspi_cmd));
    s->qspi_qar = 0;
    if (s->qspi_peer.rst) {
        s->qspi_peer.rst(s->qspi_peer.opaque, false);
    }
    if (s->qspi_peer.cs) {
        s->qspi_peer.cs(s->qspi_peer.opaque, false);
    }
    s->dsp_dreq = false;
    s->dsp_cs_active = false;
    s->dsp_rst_released = false;
    qatomic_set(&s->dsp_play, 0);
    memset(s->mbar1_raw, 0, sizeof(s->mbar1_raw));
    memset(s->mbar2_raw, 0, sizeof(s->mbar2_raw));
    raw_write(s->mbar1_raw, 0x00, 0x80, 1); /* RSR: power-on reset */

    mcf5249_timer_reset(&s->timer[0]);
    mcf5249_timer_reset(&s->timer[1]);
    mcf5249_intc_update(s);
    if (s->gpio0_timer) {
        timer_mod_ns(s->gpio0_timer,
                     qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 5000000);
    }
    if (s->adc_timer) {
        timer_del(s->adc_timer);
    }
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
    s->gpio0_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, mcf5249_gpio0_tick, s);
    s->adc_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, mcf5249_adc_tick, s);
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

void mcf5249_soc_set_qspi_peer(DeviceState *dev, const MCF5249QspiPeer *peer)
{
    MCF5249State *s = MCF5249_SOC(dev);
    if (peer) {
        s->qspi_peer = *peer;
    } else {
        memset(&s->qspi_peer, 0, sizeof(s->qspi_peer));
    }
}

void mcf5249_soc_set_dsp_dreq(DeviceState *dev, bool level)
{
    MCF5249State *s = MCF5249_SOC(dev);
    s->dsp_dreq = level;
}

bool mcf5249_soc_get_dsp_dreq(DeviceState *dev)
{
    MCF5249State *s = MCF5249_SOC(dev);
    return s->dsp_dreq;
}

bool mcf5249_soc_get_dsp_play(DeviceState *dev)
{
    MCF5249State *s = MCF5249_SOC(dev);
    return qatomic_read(&s->dsp_play) != 0;
}

static void mcf5249_set_gpio_pin(MCF5249State *s, unsigned bit, uint8_t *pin,
                                 uint64_t *irqs, bool level)
{
    bool prev = *pin != 0;

    *pin = level ? 1 : 0;
    if (prev && !level) {
        s->gpio_int_stat |= 1u << (bit + 8);
        if (s->gpio_int_en & (1u << (bit + 8))) {
            (*irqs)++;
        }
    } else if (!prev && level) {
        s->gpio_int_stat |= 1u << bit;
        if (s->gpio_int_en & (1u << bit)) {
            (*irqs)++;
        }
    }
    mcf5249_intc_update(s);
}

void mcf5249_soc_set_gpio1(DeviceState *dev, bool level)
{
    MCF5249State *s = MCF5249_SOC(dev);
    mcf5249_set_gpio_pin(s, 1, &s->gpio1_level, &s->gpio1_irqs, level);
}

void mcf5249_soc_set_gpio2(DeviceState *dev, bool level)
{
    MCF5249State *s = MCF5249_SOC(dev);
    mcf5249_set_gpio_pin(s, 2, &s->gpio2_level, &s->gpio2_irqs, level);
}

void mcf5249_soc_set_gpio7(DeviceState *dev, bool level)
{
    MCF5249State *s = MCF5249_SOC(dev);
    mcf5249_set_gpio_pin(s, 7, &s->gpio7_level, &s->gpio7_irqs, level);
}

void mcf5249_soc_exit_report(DeviceState *dev)
{
    MCF5249State *s = MCF5249_SOC(dev);
    fprintf(stderr,
            "cdj400: timer0_irqs=%" PRIu64 " timer1_irqs=%" PRIu64
            " gpio0_irqs=%" PRIu64 " gpio1_irqs=%" PRIu64
            " gpio2_irqs=%" PRIu64 " gpio7_irqs=%" PRIu64
            " adc_irqs=%" PRIu64
            " ipr=0x%08x imr=0x%08x unimp_logs=%u\n",
            s->timer[0].irq_count, s->timer[1].irq_count,
            s->gpio0_irqs, s->gpio1_irqs, s->gpio2_irqs, s->gpio7_irqs,
            s->adc_irqs,
            s->ipr, s->imr, s->unimp_log_count);
}
