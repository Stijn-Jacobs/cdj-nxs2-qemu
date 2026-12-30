/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The 66AK2G's peripherals as QEMU devices. What the registers do is in the
 * k2g_*_core.h headers, which know nothing of QEMU; a device adds the bus,
 * the clock and the interrupt lines.
 */
#ifndef K2G_H
#define K2G_H

#include "hw/core/sysbus.h"
#include "qemu/thread.h"
#include "chardev/char-fe.h"
#include "hw/i2c/i2c.h"
#include "hw/ssi/ssi.h"
#include "ui/console.h"
#include "cdj_host_audio.h"
#include "qom/object.h"
#include "k2g_bootcfg_core.h"
#include "k2g_dss_core.h"
#include "k2g_gpio_core.h"
#include "k2g_i2c_core.h"
#include "k2g_mcasp_core.h"
#include "k2g_panel_core.h"
#include "k2g_psc_core.h"
#include "k2g_qspi_core.h"
#include "k2g_spi_core.h"
#include "k2g_timer_core.h"

/* Regions: BOOT_CFG, PSC. Lines: the IPC interrupts to the DSP and the ARM,
 * and whether the DSP runs. */
#define TYPE_K2G_SYSCTL "k2g-sysctl"
OBJECT_DECLARE_SIMPLE_TYPE(K2gSysctl, K2G_SYSCTL)
struct K2gSysctl {
    SysBusDevice parent_obj;
    MemoryRegion cfg_mr, psc_mr;
    qemu_irq ipc[2], dsp_run;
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
    qemu_irq request, next;
    QEMUTimer *timer;
    bool high, main, stats, led, edges, told; /* told: of a wrong frame */
    char *idle, *answers;
    uint16_t head;                      /* properties: head, idle, answers, stats, */
    uint32_t requests;
    CharFrontend chr;                   /* property chardev: the far end */
    uint8_t heard[K2G_PANEL_MAX], sent[K2G_PANEL_MAX];
    unsigned nheard;
    int64_t sent_ms;
    K2gPanelCore core;                  /* its length and mark */
};

/* The C66x. GPIO in: "event", the CorePac's, and "run". The machine gives it
 * its memory, and boot, the register with its start address. */
#define TYPE_K2G_DSP "k2g-dsp"
OBJECT_DECLARE_SIMPLE_TYPE(K2gDsp, K2G_DSP)
#define K2G_DSP_EVENTS      128
#define K2G_DSP_EVT_EDMA0   6           /* SPRUHY8I table 6-37 */
#define K2G_DSP_EVT_IPC     8
struct K2gDsp {
    SysBusDevice parent_obj;
    struct K2gDspCore *core;
    QemuThread thread;
    QemuEvent wake;
    Notifier exit;
    bool quit;
    struct {
        uint32_t base, size;
        uint8_t *host;
    } ram[8];
    struct {
        uint32_t base;
        struct Am335xEdma *edma;
    } dma[2];
    struct K2gMcasp *audio[3];          /* or NULL: ports it keeps on time */
    int64_t audio_due;
    int64_t QEMU_ALIGNED(8) time;       /* its own, ns */
    const uint32_t *boot;
    uint32_t entry, generation;
    uint32_t events[K2G_DSP_EVENTS / 32], levels[K2G_DSP_EVENTS / 32];
    uint32_t mhz;           /* properties: mhz, stats, hold, own-clock */
    bool stats, hold, own_clock;
};

/* Regions: the registers, the data port. GPIO out: "dma-tx", "dma-rx".
 * chardev takes what it sends and gives what it receives. */
#define TYPE_K2G_MCASP "k2g-mcasp"
OBJECT_DECLARE_SIMPLE_TYPE(K2gMcasp, K2G_MCASP)
struct K2gMcasp {
    SysBusDevice parent_obj;
    MemoryRegion mr, port_mr;
    qemu_irq dma[2];
    QEMUTimer *timer;
    QEMUBH *bh;
    bool busy, running;
    const int64_t *clock;               /* the DSP's time, ns, or NULL */
    uint64_t synced, lost;
    CharFrontend chr;
    uint32_t send[512];
    unsigned sent;
    uint8_t part[4];                    /* of a word that is coming in */
    unsigned part_len;
    CdjHostAudio *speakers;             /* or NULL: one serializer is heard */
    bool hears;
    unsigned heard, loudest;
    int16_t left;
    K2gMcaspCore core;                  /* property: hz */
};

/* The clock's thread, without the big lock: takes a running port up to now */
void k2g_mcasp_catch_up(K2gMcasp *s);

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

/* Line: the display controller's interrupt. */
#define TYPE_K2G_DSS "k2g-dss"
OBJECT_DECLARE_SIMPLE_TYPE(K2gDss, K2G_DSS)
struct K2gDss {
    SysBusDevice parent_obj;
    MemoryRegion mr;
    qemu_irq irq;
    QEMUTimer *timer;
    QemuConsole *con;
    bool screen, turned;                /* properties */
    K2gDssCore core;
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
