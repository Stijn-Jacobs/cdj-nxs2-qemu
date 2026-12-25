/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * NXP i.MX RT10xx (Cortex-M7) machine: the parts, and the peripheral models
 * the machine instantiates.
 */
#ifndef HW_CDJ_IMXRT_H
#define HW_CDJ_IMXRT_H

#include "system/memory.h"

/* A block of plain registers: writes are stored and read back, with bits a
 * status register always reports (a PLL's lock bit) forced on read. With sct
 * set, offsets 4, 8 and 0xC of each 16-byte group are the SET, CLR and TOG
 * aliases of offset 0, as in CCM_ANALOG and the PMU. */
typedef struct ImxrtRegRule {
    uint32_t off, ones, zeros;
} ImxrtRegRule;

typedef struct ImxrtRegInit {
    uint32_t off, value;
} ImxrtRegInit;

typedef struct ImxrtRegs ImxrtRegs;

ImxrtRegs *imxrt_regs_new(MemoryRegion *parent, hwaddr base, uint32_t size,
                          const char *name, bool sct,
                          const ImxrtRegRule *rules, const ImxrtRegInit *init);
uint32_t imxrt_regs_get(ImxrtRegs *r, hwaddr off);

/* The rest of the peripheral space: stores like the blocks above and logs
 * the first access to each register, so a run lists what it needs. */
void imxrt_unmodelled_new(MemoryRegion *parent, hwaddr base, uint64_t size);
const char *imxrt_periph_name(hwaddr addr);

/* FlexSPI registers whose IP commands act on the XIP window's RAM as a
 * serial NOR flash. */
void imxrt_flexspi_new(MemoryRegion *parent, hwaddr base, MemoryRegion *xip);

/* PERCLK, which clocks the PIT and GPT, and the IP bus clock, which clocks
 * the quad timers, as the firmware has set the CCM up. */
uint32_t imxrt_perclk_hz(void);
uint32_t imxrt_ipg_hz(void);

#define TYPE_IMXRT_LPUART "imxrt.lpuart"
#define TYPE_IMXRT_LPSPI  "imxrt.lpspi"
#define TYPE_IMXRT_PIT    "imxrt.pit"
#define TYPE_IMXRT_EDMA   "imxrt.edma"
#define TYPE_IMXRT_PXP    "imxrt.pxp"
#define TYPE_IMXRT_QTMR   "imxrt.qtmr"
#define TYPE_IMXRT_ENC    "imxrt.enc"
#define TYPE_IMXRT_ADC    "imxrt.adc"
#define TYPE_IMXRT_LPI2C  "imxrt.lpi2c"

/* Puts the boot ROM of a DSP on an LPSPI master's wire, for the boot script the
 * MCU's flash holds. Returns 0, or -1 when the flash holds none. */
int imxrt_lpspi_boot_dsp(DeviceState *dev, const uint8_t *flash, size_t size);

OBJECT_DECLARE_SIMPLE_TYPE(ImxrtEnc, IMXRT_ENC)

/* The time, after `after`, of the next PHASEA cycle of the encoder's wheel as
 * it is turning now, or INT64_MAX when it stops before that. */
int64_t imxrt_enc_next_cycle(ImxrtEnc *s, int64_t after);

#endif
