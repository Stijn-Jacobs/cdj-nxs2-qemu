/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Freescale MCF5249 (SCF5249VM140) SoC peripherals for the Pioneer CDJ-400.
 */
#ifndef CDJ400_MCF5249_H
#define CDJ400_MCF5249_H

#include "qemu/osdep.h"
#include "target/m68k/cpu.h"
#include "hw/core/sysbus.h"
#include "hw/core/irq.h"
#include "system/memory.h"

#define MCF5249_MBAR1_BASE  0x40000000
#define MCF5249_MBAR1_SIZE  0x800
#define MCF5249_MBAR2_BASE  0x80000000
#define MCF5249_MBAR2_SIZE  0x500

/* Bus clock: 70 MHz (the board's CLK_70M). */
#define MCF5249_BUS_HZ      70000000

#define TYPE_MCF5249_SOC    "mcf5249-soc"
OBJECT_DECLARE_SIMPLE_TYPE(MCF5249State, MCF5249_SOC)

typedef struct MCF5249QspiPeer {
    void *opaque;
    uint8_t (*xfer)(void *opaque, uint8_t tx);
    void (*cs)(void *opaque, bool active);
    void (*rst)(void *opaque, bool released);
} MCF5249QspiPeer;

DeviceState *mcf5249_soc_init(M68kCPU *cpu, MemoryRegion *sysmem);
void mcf5249_soc_set_qspi_peer(DeviceState *dev, const MCF5249QspiPeer *peer);
void mcf5249_soc_set_dsp_dreq(DeviceState *dev, bool level);
bool mcf5249_soc_get_dsp_dreq(DeviceState *dev);
bool mcf5249_soc_get_dsp_play(DeviceState *dev);
void mcf5249_soc_set_gpio_high(DeviceState *dev, uint64_t bits);
void mcf5249_soc_set_gpio_input(DeviceState *dev, unsigned bit, bool level);
void mcf5249_soc_set_gpio1(DeviceState *dev, bool level);
void mcf5249_soc_set_gpio2(DeviceState *dev, bool level);
void mcf5249_soc_set_gpio7(DeviceState *dev, bool level);
void mcf5249_soc_exit_report(DeviceState *dev);

#endif
