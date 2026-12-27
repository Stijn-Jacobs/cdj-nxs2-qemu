/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Freescale MCF5249 SoC MBAR1 (0x40000000) and MBAR2 (0x80000000) emulation.
 *
 * Implements the blocks needed for CDJ-400 emulation:
 *   MBAR1: SIM/INTC (IPR/IMR/AVR/ICR0-11), Chip Selects, SDRAM ctrl,
 *          Timers 0 & 1 (ptimer @ 70 MHz), UART 0 & 1 (mcf_uart + UBG/UIVR/UIP/UOP),
 *          I2C (I2ADR/I2FDR/I2CR/I2SR/I2DR), DMA 0-3 (4-ch transfer engine), and QSPI.
 *   MBAR2: PLLCR (lock bit 31 set), GPIO 0-63, Secondary INTC, ADC,
 *          and IIS/Audio (IIS1-4CONFIG, EBU1CONFIG, DATAINCONTROL, PDIR3,
 *          AUDIO_INT_EN/STAT W1C, DMA/XTRIM/CDTEXT/AUDIOGLOB).
 */
#include "mcf5249.h"
#include "cdj_unimp_log.h"
#include "qapi/error.h"
#include "qemu/error-report.h"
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

#define I2C_CR_IEN      0x80
#define I2C_CR_IIEN     0x40
#define I2C_CR_MSTA     0x20
#define I2C_CR_MTX      0x10
#define I2C_CR_RSTA     0x04

#define I2C_SR_ICF      0x80
#define I2C_SR_IBB      0x20
#define I2C_SR_IAL      0x10
#define I2C_SR_IIF      0x02
#define I2C_SR_RXAK     0x01

#define DMA_BASE        0x300
#define DMA_CH_STRIDE   0x40
#define DMA_NUM_CH      4

#define DMA_REG_SAR     0x00
#define DMA_REG_DAR     0x04
#define DMA_REG_DCR     0x08
#define DMA_REG_BCR     0x0c
#define DMA_REG_DSR     0x10
#define DMA_REG_DIVR    0x14

#define DMA_DCR_INT     (1u << 31)
#define DMA_DCR_SINC    (1u << 22)
#define DMA_DCR_DINC    (1u << 19)
#define DMA_DCR_START   (1u << 16)
#define DMA_DSR_CE      (1u << 6)
#define DMA_DSR_BES     (1u << 5)
#define DMA_DSR_BED     (1u << 4)
#define DMA_DSR_DONE    (1u << 0)
#define DMA_DSR_ERR     (DMA_DSR_CE | DMA_DSR_BES | DMA_DSR_BED)

#define MBAR2_AUDIO_PDIR3       0x074
#define MBAR2_AUDIO_INT_STAT    0x098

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

typedef struct MCF5249DmaChannel {
    uint32_t sar;
    uint32_t dar;
    uint32_t dcr;
    uint32_t bcr;
    uint8_t dsr;
    uint8_t divr;
} MCF5249DmaChannel;

typedef struct MCF5249I2cState {
    uint8_t adr;
    uint8_t fdr;
    uint8_t cr;
    uint8_t sr;
    uint8_t dr;
} MCF5249I2cState;

struct MCF5249State {
    SysBusDevice parent_obj;

    M68kCPU *cpu;
    MemoryRegion mbar1_mem;
    MemoryRegion mbar2_mem;
    qemu_irq *pic;

    MCF5249Timer timer[2];
    DeviceState *uart[2];
    uint8_t ubg1[2];
    uint8_t ubg2[2];
    uint8_t uivr[2];
    uint8_t uip[2];
    uint8_t uop[2];
    MCF5249I2cState i2c;
    MCF5249DmaChannel dma[DMA_NUM_CH];

    /* SIM / INTC registers */
    uint32_t ipr;
    uint32_t imr;
    uint8_t avr;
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
    bool qspi_log;              /* CDJ400_QSPI_LOG: print each transfer */
    bool gpio_log;              /* CDJ400_GPIO_LOG: print each MBAR2 access */
    uint64_t gpio_high;         /* levels of the inputs the board drives: GPIO_READ | GPIO1_READ << 32 */
    uint64_t gpio_owned;        /* which bits those are; they read back as driven */
    hwaddr gpio_last_off;       /* the previous line, to fold a poll */
    uint64_t gpio_last_val;
    bool gpio_last_write;
    uint64_t gpio_repeats;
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
                        best_vector = s->dma[bit - SIM_IRQ_DMA0].divr;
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

static uint32_t reg32_read(uint32_t reg, hwaddr suboff, unsigned size)
{
    unsigned shift = (4 - suboff - size) * 8;
    uint32_t mask = size == 4 ? 0xffffffffu : (1u << (size * 8)) - 1;

    return (reg >> shift) & mask;
}

static uint32_t reg32_write(uint32_t reg, hwaddr suboff, uint64_t val,
                            unsigned size)
{
    unsigned shift = (4 - suboff - size) * 8;
    uint32_t mask = (size == 4 ? 0xffffffffu : (1u << (size * 8)) - 1) << shift;

    return (reg & ~mask) | (((uint32_t)val << shift) & mask);
}

static unsigned mcf5249_dma_width(unsigned code)
{
    switch (code & 3) {
    case 0:  return 4;
    case 1:  return 1;
    case 2:  return 2;
    default: return 16;
    }
}

static void mcf5249_dma_run(MCF5249State *s, unsigned ch)
{
    MCF5249DmaChannel *d = &s->dma[ch];
    uint32_t dcr = d->dcr;
    unsigned src_w = mcf5249_dma_width(dcr >> 20);
    unsigned dst_w = mcf5249_dma_width(dcr >> 17);
    unsigned step = MAX(src_w, dst_w);
    uint8_t status = DMA_DSR_DONE;

    if ((d->sar & (src_w - 1)) || (d->dar & (dst_w - 1)) ||
        (d->bcr % step) != 0) {
        status |= DMA_DSR_CE;
    } else {
        uint32_t sar = d->sar;
        uint32_t dar = d->dar;
        uint32_t bcr = d->bcr;

        while (bcr != 0) {
            uint8_t buf[16];

            for (unsigned off = 0; off < step; off += src_w) {
                if (address_space_read(&address_space_memory, sar,
                                       MEMTXATTRS_UNSPECIFIED, buf + off,
                                       src_w)) {
                    status |= DMA_DSR_BES;
                    goto done;
                }
                if (dcr & DMA_DCR_SINC) {
                    sar += src_w;
                }
            }
            for (unsigned off = 0; off < step; off += dst_w) {
                if (address_space_write(&address_space_memory, dar,
                                        MEMTXATTRS_UNSPECIFIED, buf + off,
                                        dst_w)) {
                    status |= DMA_DSR_BED;
                    goto done;
                }
                if (dcr & DMA_DCR_DINC) {
                    dar += dst_w;
                }
            }
            bcr -= step;
        }
done:
        d->sar = sar;
        d->dar = dar;
        d->bcr = bcr;
    }

    d->dsr = status;
    mcf5249_set_irq(s, SIM_IRQ_DMA0 + ch, (dcr & DMA_DCR_INT) != 0);
}

static uint64_t mcf5249_dma_read(MCF5249State *s, unsigned ch, hwaddr reg,
                                 unsigned size)
{
    const MCF5249DmaChannel *d = &s->dma[ch];

    if (reg < 0x04 && reg + size <= 0x04) {
        return reg32_read(d->sar, reg, size);
    }
    if (reg >= 0x04 && reg + size <= 0x08) {
        return reg32_read(d->dar, reg - 0x04, size);
    }
    if (reg >= 0x08 && reg + size <= 0x0c) {
        return reg32_read(d->dcr, reg - 0x08, size);
    }
    if (reg >= 0x0c && reg + size <= 0x10) {
        return reg32_read(d->bcr, reg - 0x0c, size);
    }
    if (reg == DMA_REG_DSR && size == 1) {
        return d->dsr;
    }
    if (reg == DMA_REG_DIVR && size == 1) {
        return d->divr;
    }
    return 0;
}

static void mcf5249_dma_write(MCF5249State *s, unsigned ch, hwaddr reg,
                              uint64_t val, unsigned size)
{
    MCF5249DmaChannel *d = &s->dma[ch];

    if (reg < 0x04 && reg + size <= 0x04) {
        d->sar = reg32_write(d->sar, reg, val, size);
        return;
    }
    if (reg >= 0x04 && reg + size <= 0x08) {
        d->dar = reg32_write(d->dar, reg - 0x04, val, size);
        return;
    }
    if (reg >= 0x08 && reg + size <= 0x0c) {
        uint32_t next = reg32_write(d->dcr, reg - 0x08, val, size);
        bool start = (next & DMA_DCR_START) != 0;

        d->dcr = next & ~DMA_DCR_START;
        if (start) {
            mcf5249_dma_run(s, ch);
        }
        return;
    }
    if (reg >= 0x0c && reg + size <= 0x10) {
        d->bcr = reg32_write(d->bcr, reg - 0x0c, val, size) & 0xffffffu;
        return;
    }
    if (reg == DMA_REG_DSR && size == 1) {
        if (val & DMA_DSR_DONE) {
            d->dsr &= ~(DMA_DSR_DONE | DMA_DSR_ERR);
            mcf5249_set_irq(s, SIM_IRQ_DMA0 + ch, 0);
        }
        return;
    }
    if (reg == DMA_REG_DIVR && size == 1) {
        d->divr = val & 0xff;
    }
}

static uint64_t mcf5249_uart_read(MCF5249State *s, unsigned ch, hwaddr uoff,
                                  unsigned size)
{
    if (uoff < 0x18) {
        return mcf_uart_read(s->uart[ch], uoff, size);
    }
    switch (uoff) {
    case 0x18: return s->ubg1[ch];
    case 0x1c: return s->ubg2[ch];
    case 0x30: return s->uivr[ch];
    case 0x34: return s->uip[ch];
    case 0x38:
    case 0x3c: return 0;
    default:   return 0;
    }
}

static void mcf5249_uart_write(MCF5249State *s, unsigned ch, hwaddr uoff,
                               uint64_t val, unsigned size)
{
    if (uoff < 0x18) {
        mcf_uart_write(s->uart[ch], uoff, val, size);
        return;
    }
    switch (uoff) {
    case 0x18: s->ubg1[ch] = val & 0xff; break;
    case 0x1c: s->ubg2[ch] = val & 0xff; break;
    case 0x30: s->uivr[ch] = val & 0xff; break;
    case 0x34: break; /* UIP is read-only */
    case 0x38: s->uop[ch] |= val & 0xff; break;
    case 0x3c: s->uop[ch] &= ~(val & 0xff); break;
    default:   break;
    }
}

static void mcf5249_i2c_update_irq(MCF5249State *s)
{
    bool active = (s->i2c.cr & (I2C_CR_IEN | I2C_CR_IIEN)) ==
                  (I2C_CR_IEN | I2C_CR_IIEN) && (s->i2c.sr & I2C_SR_IIF);

    mcf5249_set_irq(s, SIM_IRQ_I2C0, active);
}

static uint64_t mcf5249_i2c_read(MCF5249State *s, hwaddr off)
{
    switch (off) {
    case 0x280:
        return s->i2c.adr;
    case 0x284:
        return s->i2c.fdr;
    case 0x288:
        return s->i2c.cr & ~I2C_CR_RSTA;
    case 0x28c:
        return s->i2c.sr;
    case 0x290:
        if ((s->i2c.cr & (I2C_CR_IEN | I2C_CR_MSTA | I2C_CR_MTX)) ==
            (I2C_CR_IEN | I2C_CR_MSTA)) {
            s->i2c.dr = 0xff;
            s->i2c.sr |= I2C_SR_ICF | I2C_SR_IIF;
            mcf5249_i2c_update_irq(s);
        }
        return s->i2c.dr;
    default:
        return 0;
    }
}

static void mcf5249_i2c_write(MCF5249State *s, hwaddr off, uint64_t val)
{
    uint8_t b = val & 0xff;

    switch (off) {
    case 0x280:
        s->i2c.adr = b & 0xfe;
        break;
    case 0x284:
        s->i2c.fdr = b & 0x3f;
        break;
    case 0x288:
        s->i2c.cr = b & 0xfc;
        if (!(s->i2c.cr & I2C_CR_IEN)) {
            s->i2c.sr = (s->i2c.sr & ~(I2C_SR_IBB | I2C_SR_IAL | I2C_SR_IIF)) |
                        I2C_SR_ICF;
        } else if (s->i2c.cr & I2C_CR_MSTA) {
            s->i2c.sr |= I2C_SR_IBB | I2C_SR_ICF;
        } else {
            s->i2c.sr &= ~I2C_SR_IBB;
        }
        mcf5249_i2c_update_irq(s);
        break;
    case 0x28c:
        /* IAL and IIF are write-0-to-clear. */
        s->i2c.sr &= b | ~(I2C_SR_IAL | I2C_SR_IIF);
        mcf5249_i2c_update_irq(s);
        break;
    case 0x290:
        s->i2c.dr = b;
        if ((s->i2c.cr & (I2C_CR_IEN | I2C_CR_MSTA | I2C_CR_MTX)) ==
            (I2C_CR_IEN | I2C_CR_MSTA | I2C_CR_MTX)) {
            s->i2c.sr |= I2C_SR_ICF | I2C_SR_IIF | I2C_SR_RXAK;
            mcf5249_i2c_update_irq(s);
        }
        break;
    default:
        break;
    }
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
    if (off >= 0x1c0 && off < 0x240) {
        unsigned ch = off >= 0x200 ? 1 : 0;
        return mcf5249_uart_read(s, ch, off - (ch ? 0x200 : 0x1c0), size);
    }
    if (off >= 0x280 && off < 0x2c0) {
        return mcf5249_i2c_read(s, off);
    }
    if (off >= DMA_BASE && off < DMA_BASE + DMA_NUM_CH * DMA_CH_STRIDE) {
        unsigned ch = (off - DMA_BASE) / DMA_CH_STRIDE;
        hwaddr reg = (off - DMA_BASE) % DMA_CH_STRIDE;
        return mcf5249_dma_read(s, ch, reg, size);
    }

    /* INTC */
    if (off == 0x40 && size == 4) {
        return s->ipr;
    }
    if (off == 0x44 && size == 4) {
        return s->imr;
    }
    if (off >= 0x48 && off + size <= 0x4c) {
        return (off + size == 0x4c) ? s->avr : 0;
    }
    if (off >= 0x4c && off < 0x4c + SIM_NUM_ICRS && size == 1) {
        return s->icr[off - 0x4c];
    }
    if (off == 0x02 && size == 1) {
        return s->swivr;
    }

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

    /* Known SIM / Chip Select / SDRAM controller ranges: silent readback */
    if ((off < 0x10) || (off >= 0x80 && off < 0x130)) {
        return raw_read(s->mbar1_raw, off, size);
    }

    cdj_log_unimp("cdj400.mbar1", &s->unimp_log_count, 256, false, off, 0, size);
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
    if (off >= 0x1c0 && off < 0x240) {
        unsigned ch = off >= 0x200 ? 1 : 0;
        mcf5249_uart_write(s, ch, off - (ch ? 0x200 : 0x1c0), val, size);
        return;
    }
    if (off >= 0x280 && off < 0x2c0) {
        mcf5249_i2c_write(s, off, val);
        return;
    }
    if (off >= DMA_BASE && off < DMA_BASE + DMA_NUM_CH * DMA_CH_STRIDE) {
        unsigned ch = (off - DMA_BASE) / DMA_CH_STRIDE;
        hwaddr reg = (off - DMA_BASE) % DMA_CH_STRIDE;
        mcf5249_dma_write(s, ch, reg, val, size);
        return;
    }

    if (off == 0x44 && size == 4) {
        s->imr = val;
        mcf5249_intc_update(s);
        return;
    }
    if (off >= 0x48 && off + size <= 0x4c) {
        if (off + size == 0x4c) {
            s->avr = val & 0xff;
        }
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
                if (s->qspi_log) {
                    info_report("cdj400.qspi: slot %u cmd=0x%04x tx=0x%02x "
                                "rx=0x%02x", idx, s->qspi_cmd[idx], tx, rx);
                }
                s->qspi_rx[idx] = rx;
            }
            raw_write(s->mbar1_raw, 0x404, val & ~0x8000, 2);
            s->mbar1_raw[0x40d] |= 0x01; /* QIR.SPIF */
        }
        return;
    }

    raw_write(s->mbar1_raw, off, val, size);

    if ((off < 0x10) || (off == 0x40) || (off >= 0x80 && off < 0x130)) {
        return;
    }
    cdj_log_unimp("cdj400.mbar1", &s->unimp_log_count, 256, true, off, val, size);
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

/* One line a change: a poll that reads the same value again is counted. */
static void mcf5249_gpio_log(MCF5249State *s, bool write, hwaddr off,
                             unsigned size, uint64_t val)
{
    if (s->gpio_last_write == write && s->gpio_last_off == off &&
        s->gpio_last_val == val) {
        s->gpio_repeats++;
        return;
    }
    if (s->gpio_repeats) {
        info_report("cdj400.mbar2: ... repeated %" PRIu64 " more",
                    s->gpio_repeats);
        s->gpio_repeats = 0;
    }
    s->gpio_last_write = write;
    s->gpio_last_off = off;
    s->gpio_last_val = val;
    info_report("cdj400.mbar2: %c +0x%03" HWADDR_PRIx " size=%u val=0x%"
                PRIx64, write ? 'W' : 'R', off, size, val);
}

static uint64_t mcf5249_mbar2_read_reg(MCF5249State *s, hwaddr off,
                                       unsigned size)
{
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

    if (off >= MBAR2_AUDIO_PDIR3 && off + size <= MBAR2_AUDIO_PDIR3 + 4) {
        return 0; /* PDIR3: no CD-DA/IIS audio stream active */
    }

    /* Known MBAR2 ranges: GPIO, IIS/Audio (0x10..0xAF, 0xC8..0xDF),
     * GPIO1/GPIO_INT, Secondary INTC + PLLCR, ADC. */
    if ((off >= 0x04 && off < 0xb0) || (off >= 0xb4 && off < 0xe0) ||
        (off >= 0x140 && off < 0x190) || (off >= 0x400 && off < 0x410)) {
        return v;
    }

    cdj_log_unimp("cdj400.mbar2", &s->unimp_log_count, 256, false, off, 0, size);
    return v;
}

static uint64_t mcf5249_mbar2_read(void *opaque, hwaddr off, unsigned size)
{
    MCF5249State *s = opaque;
    uint64_t v = mcf5249_mbar2_read_reg(s, off, size);
    unsigned i;

    /* An input the board drives reads as driven, whatever was written. */
    for (i = 0; i < size; i++) {
        hwaddr b = off + i;
        unsigned at = 8 * (size - 1 - i);
        unsigned shift;

        if (b < 4) {
            shift = 8 * (3 - b);
        } else if (b >= 0xb0 && b < 0xb4) {
            shift = 32 + 8 * (3 - (b - 0xb0));
        } else {
            continue;
        }
        v = (v & ~(((s->gpio_owned >> shift) & 0xff) << at)) |
            (((s->gpio_high >> shift) & 0xff) << at);
    }

    if (s->gpio_log && off < 0xb8) {
        mcf5249_gpio_log(s, false, off, size, v);
    }
    return v;
}

static void mcf5249_mbar2_write(void *opaque, hwaddr off, uint64_t val,
                                unsigned size)
{
    MCF5249State *s = opaque;

    if (s->gpio_log && off < 0xb8) {
        mcf5249_gpio_log(s, true, off, size, val);
    }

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
    if (off >= MBAR2_AUDIO_INT_STAT && off + size <= MBAR2_AUDIO_INT_STAT + 4) {
        /* Audio InterruptStat is write-1-to-clear. */
        uint8_t clr[4] = { 0 };
        raw_write(clr, off - MBAR2_AUDIO_INT_STAT, val, size);
        for (unsigned i = 0; i < 4; i++) {
            s->mbar2_raw[MBAR2_AUDIO_INT_STAT + i] &= ~clr[i];
        }
        return;
    }
    if (off >= MBAR2_AUDIO_PDIR3 && off + size <= MBAR2_AUDIO_PDIR3 + 4) {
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

    if ((off < 0xb0) || (off >= 0xb0 && off < 0xe0) ||
        (off >= 0x140 && off < 0x190) || (off >= 0x400 && off < 0x410)) {
        return;
    }
    cdj_log_unimp("cdj400.mbar2", &s->unimp_log_count, 256, true, off, val, size);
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
    s->avr = 0;
    memset(s->icr, 0, sizeof(s->icr));
    s->swivr = 0x0f;
    memset(s->ubg1, 0, sizeof(s->ubg1));
    memset(s->ubg2, 0, sizeof(s->ubg2));
    s->uivr[0] = 0x0f;
    s->uivr[1] = 0x0f;
    memset(s->uip, 0, sizeof(s->uip));
    memset(s->uop, 0, sizeof(s->uop));
    s->i2c = (MCF5249I2cState) { .sr = I2C_SR_ICF };
    for (unsigned ch = 0; ch < DMA_NUM_CH; ch++) {
        s->dma[ch] = (MCF5249DmaChannel) { .divr = 0x0f };
    }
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
    s->qspi_log = getenv("CDJ400_QSPI_LOG") != NULL;
    s->gpio_log = getenv("CDJ400_GPIO_LOG") != NULL;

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

void mcf5249_soc_set_gpio_high(DeviceState *dev, uint64_t bits)
{
    MCF5249State *s = MCF5249_SOC(dev);

    s->gpio_high = bits;
    s->gpio_owned = bits;
}

void mcf5249_soc_set_gpio_input(DeviceState *dev, unsigned bit, bool level)
{
    MCF5249State *s = MCF5249_SOC(dev);

    if (bit < 64) {
        s->gpio_high = deposit64(s->gpio_high, bit, 1, level);
        s->gpio_owned |= 1ull << bit;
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
    info_report("cdj400: timer0_irqs=%" PRIu64 " timer1_irqs=%" PRIu64
                " gpio0_irqs=%" PRIu64 " gpio1_irqs=%" PRIu64
                " gpio2_irqs=%" PRIu64 " gpio7_irqs=%" PRIu64
                " adc_irqs=%" PRIu64
                " ipr=0x%08x imr=0x%08x unimp_logs=%u",
                s->timer[0].irq_count, s->timer[1].irq_count,
                s->gpio0_irqs, s->gpio1_irqs, s->gpio2_irqs, s->gpio7_irqs,
                s->adc_irqs,
                s->ipr, s->imr, s->unimp_log_count);
}
