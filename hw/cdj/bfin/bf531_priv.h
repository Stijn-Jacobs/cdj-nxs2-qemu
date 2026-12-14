/* SPDX-License-Identifier: GPL-2.0-or-later */
/* BF531 chip state, shared by bf531.c and the boot flash in bf531_flash.c. */
#ifndef BF531_PRIV_H
#define BF531_PRIV_H

#include "bf531.h"
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#define SYS_BASE    0xFFC00000u
#define SYS_SIZE    0x2000u

#define ASYNC_BASE  0x20000000u
#define FLASH_SIZE  (2u << 20)
/* The update section (after its title) sits at flash +0x10000: the firmware
 * reads its resources at 0x200EBBA0, which is file offset 0xDBBC0 there.
 * The first 64 KB hold the loader the boot ROM runs, which no update
 * carries; it stays erased, since the model boots the stream directly. */
#define FLASH_APP   0x10000u

#define L1_DATA_A   0xFF800000u
#define L1_DATA_B   0xFF900000u
#define L1_CODE     0xFFA00000u
#define L1_SCRATCH  0xFFB00000u

/* The BF531/532 boot ROM enters the loaded program at the start of their
 * only L1 instruction bank. */
#define BOOT_ENTRY  0xFFA08000u

enum {
    PLL_CTL = 0x000, PLL_DIV = 0x004, PLL_STAT = 0x00C, CHIPID = 0x014,
    SIC_IMASK = 0x10C, SIC_IAR0 = 0x110, SIC_ISR = 0x120, SIC_IWR = 0x124,
    WDOG_CTL = 0x200, WDOG_CNT = 0x204, WDOG_STAT = 0x208,
    SPI_CTL = 0x500, SPI_STAT = 0x508, SPI_TDBR = 0x50C, SPI_RDBR = 0x510,
    SPORT1_TCR1 = 0x900,
    TIMER0 = 0x600, TIMER_ENABLE = 0x640, TIMER_DISABLE = 0x644,
    TIMER_STATUS = 0x648,
    FIO_FLAG_D = 0x700, FIO_FLAG_C = 0x704, FIO_FLAG_S = 0x708,
    FIO_FLAG_T = 0x70C, FIO_DIR = 0x730,
    EBIU_SDSTAT = 0xA1C,
    DMA0 = 0xC00, DMA_END = 0xE00,
    PPI_CONTROL = 0x1000,
};

/* DMA channel registers, offsets within a channel's 0x40 bytes. */
enum {
    D_NEXT = 0x00, D_START = 0x04, D_CONFIG = 0x08, D_XCOUNT = 0x10,
    D_XMOD = 0x14, D_YCOUNT = 0x18, D_YMOD = 0x1C, D_CURR_DESC = 0x20,
    D_CURR_ADDR = 0x24, D_IRQ_STATUS = 0x28, D_PMAP = 0x2C,
    D_CURR_X = 0x30, D_CURR_Y = 0x38,
};

#define DMAEN       0x0001
#define TSPEN       0x0001
#define DMA2D       0x0010
#define DI_EN       0x0080
#define DI_SEL      0x0100
#define DMA_DONE    0x0001
#define DMA_RUN     0x0008

/* SIC peripheral interrupt numbers. */
enum { IRQ_PPI_DMA = 8, IRQ_TIMER0 = 16 };

#define TIMER_PWM_OUT   0x0001
#define TIMER_IRQ_ENA   0x0010

#define NEVER UINT64_MAX

typedef struct bf531_timer {
    uint32_t config, counter, period, width;
    uint64_t due;
} bf531_timer;

typedef struct bf531_dma {
    uint32_t reg[0x40 / 4];
    uint64_t due;
} bf531_dma;

struct bf531 {
    bfin_core *core;
    bf531_host host;
    FILE *log;
    /* Host-side flash config and bookkeeping: not in the snapshot. */
    bool     fl_mapped;             /* the core reads the array directly */
    bool     code_range_on;
    uint32_t code_lo, code_hi;
    /* Host-only diagnostics, excluded from every snapshot run. */
    bf531_ppi_injection ppi_injection;
    bool ppi_injection_configured, ppi_started;
    bf531_watchdog_timing ownership_watchdog[2];
    uint64_t ownership_overflow, ownership_arm;
    struct {
        bool active, expired, sampled;
        unsigned phase;
        uint64_t id, scheduled, observed;
    } ownership_pending;

    uint8_t *sdram;
    uint32_t sdram_size;
    uint8_t  l1_data_a[0x8000], l1_data_b[0x8000], l1_code[0x14000];
    uint8_t  l1_scratch[0x1000];
    uint8_t  flash[FLASH_SIZE];

    uint32_t mmr[SYS_SIZE / 4];
    uint8_t  logged[SYS_SIZE / 4];
    uint32_t sic_isr;

    bf531_timer timer[3];
    uint32_t timer_status;
    uint64_t wdog_stamp;
    uint32_t wdog_left, wdog_fraction;
    bool wdog_unsupported;
    bf531_dma dma[8];
    uint16_t *fb;
    uint64_t frames;

    /* One standing SPORT1 RX packet from the host, consumed the next time
     * the firmware arms DMA3 (see bf531_sport1_rx). MAIN's packets are at
     * most its 2 KB transmit buffer. */
    uint8_t  sport1_rx[2048];
    size_t   sport1_rx_len;
    bool     sport1_rx_armed;
    /* Packets that land while one is standing wait here in order
     * (a free-running link sends without waiting for an answer). Lives after
     * sport1_rx, so the snapshot's tail run carries it. */
    uint8_t  sport1_q[16][2048];
    uint16_t sport1_q_len[16];
    unsigned sport1_q_head, sport1_q_count;
    uint64_t sport1_q_dropped;
    uint64_t sport1_rx_waits;   /* arms too small for the standing record */
    /* The flash's command state (AMD command set). After sport1_rx, so the
     * snapshot's tail run carries it. */
    uint8_t  fl_mode, fl_cyc, fl_op, fl_toggle;
    uint16_t fl_data;
    uint16_t fl_pad;
    uint32_t fl_reads;
    uint64_t fl_until;
    uint32_t fl_words, fl_sectors;
};

void __attribute__((format(printf, 2, 3))) flog(bf531 *s, const char *fmt, ...);
void fl_sync(bf531 *s);
uint32_t fl_ready(bf531 *s);
uint32_t fl_read(bf531 *s, uint32_t addr, unsigned size);
void fl_write(bf531 *s, uint32_t addr, uint32_t val, unsigned size);

#endif
