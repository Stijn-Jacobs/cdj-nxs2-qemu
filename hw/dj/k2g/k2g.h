/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The 66AK2G's peripherals as QEMU devices. What the registers do is in the
 * k2g_*_core.h headers, which know nothing of QEMU; a device adds the bus,
 * the clock and the interrupt lines.
 */
#ifndef K2G_H
#define K2G_H

#include "hw/core/sysbus.h"
#include "hw/i2c/i2c.h"
#include "hw/ssi/ssi.h"
#include "qom/object.h"
#include "k2g_bootcfg_core.h"
#include "k2g_gpio_core.h"
#include "k2g_i2c_core.h"
#include "k2g_panel_core.h"
#include "k2g_psc_core.h"
#include "k2g_qspi_core.h"
#include "k2g_spi_core.h"
#include "k2g_timer_core.h"

/* Regions: BOOT_CFG, PSC. Lines: the IPC interrupts to the DSP and the ARM. */
#define TYPE_K2G_SYSCTL "k2g-sysctl"
OBJECT_DECLARE_SIMPLE_TYPE(K2gSysctl, K2G_SYSCTL)
struct K2gSysctl {
    SysBusDevice parent_obj;
    MemoryRegion cfg_mr, psc_mr;
    qemu_irq ipc[2];
    K2gBootcfgCore cfg;                 /* property: speed-mhz */
    K2gPscCore psc;
};

/* Lines: one for each bank. GPIO in and out: the pins. */
#define TYPE_K2G_GPIO "k2g-gpio"
OBJECT_DECLARE_SIMPLE_TYPE(K2gGpio, K2G_GPIO)
struct K2gGpio {
    SysBusDevice parent_obj;
    MemoryRegion mr;
    qemu_irq bank[K2G_GPIO_BANKS];
    qemu_irq out[K2G_GPIO_PINS];
    uint32_t driven[K2G_GPIO_GROUPS];   /* what the out lines carry */
    K2gGpioCore core;
};

/* Lines: the low and the high counter. */
#define TYPE_K2G_TIMER "k2g-timer"
OBJECT_DECLARE_SIMPLE_TYPE(K2gTimer, K2G_TIMER)
struct K2gTimer {
    SysBusDevice parent_obj;
    MemoryRegion mr;
    qemu_irq irq[2];
    QEMUTimer *timer;
    uint32_t hz;                        /* property: the input clock */
    K2gTimerCore core;
};

/* Lines: INT0, INT1. GPIO out: "cs" four, "dma-rx", "dma-tx". */
#define TYPE_K2G_SPI "k2g-spi"
OBJECT_DECLARE_SIMPLE_TYPE(K2gSpi, K2G_SPI)
struct K2gSpi {
    SysBusDevice parent_obj;
    MemoryRegion mr;
    qemu_irq irq[2], cs[4], dma_rx, dma_tx;
    SSIBus *bus;
    QEMUBH *bh;
    K2gSpiCore core;
};

/* On an SPI bus. GPIO out: "request", in: "main". */
#define TYPE_K2G_PANEL "k2g-panel"
OBJECT_DECLARE_SIMPLE_TYPE(K2gPanel, K2G_PANEL)
struct K2gPanel {
    SSIPeripheral parent_obj;
    qemu_irq request;
    QEMUTimer *timer;
    bool high, main, stats;
    uint16_t head;                      /* properties: head, stats, and */
    uint32_t requests;
    K2gPanelCore core;                  /* its length and mark */
};

#define TYPE_K2G_I2C "k2g-i2c"
OBJECT_DECLARE_SIMPLE_TYPE(K2gI2c, K2G_I2C)
struct K2gI2c {
    SysBusDevice parent_obj;
    MemoryRegion mr;
    qemu_irq irq;
    I2CBus *bus;
    bool reading;
    K2gI2cCore core;
};

/* Regions: the registers, the data window. GPIO out: "cs". */
#define TYPE_K2G_QSPI "k2g-qspi"
OBJECT_DECLARE_SIMPLE_TYPE(K2gQspi, K2G_QSPI)
#define K2G_QSPI_DATA_SIZE 0x4000000
struct K2gQspi {
    SysBusDevice parent_obj;
    MemoryRegion mr, data_mr;
    qemu_irq irq, cs;
    SSIBus *bus;
    K2gQspiCore core;
};

#endif
