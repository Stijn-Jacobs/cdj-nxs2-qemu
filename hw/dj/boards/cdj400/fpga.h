/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Pioneer CDJ-400 CS1 Xilinx XC3S50 FPGA (IC106) at 0xC0000000.
 */
#ifndef CDJ400_FPGA_H
#define CDJ400_FPGA_H

#include "qemu/osdep.h"
#include "hw/core/sysbus.h"
#include "system/memory.h"

#define CDJ400_FPGA_BASE    0xc0000000
#define CDJ400_FPGA_SIZE    (64 * 1024)

#define TYPE_CDJ400_FPGA    "cdj400-fpga"
OBJECT_DECLARE_SIMPLE_TYPE(CDJ400FPGAState, CDJ400_FPGA)

#define CDJ400_FPGA_RX_WORDS 12
#define CDJ400_FPGA_TX_WORDS 57

/* A loader carriage moved by the drive word at +0x18, seen as a GPIO input. */
typedef struct CDJ400Carriage {
    unsigned bit;       /* MBAR2 GPIO input bit (see mcf5249_soc_set_gpio_high), 64 = none */
    unsigned ms;        /* travel time until the input changes */
    unsigned fall;      /* drive word that takes the input low */
    unsigned rise;      /* drive word that takes it high */
} CDJ400Carriage;

DeviceState *cdj400_fpga_init(MemoryRegion *sysmem, DeviceState *soc,
                              hwaddr base, unsigned rx_words,
                              unsigned tx_words, const CDJ400Carriage *car);
void cdj400_fpga_exit_report(DeviceState *dev);

#endif
