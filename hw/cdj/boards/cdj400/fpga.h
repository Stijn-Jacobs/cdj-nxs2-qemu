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

DeviceState *cdj400_fpga_init(MemoryRegion *sysmem, DeviceState *soc);
void cdj400_fpga_exit_report(DeviceState *dev);

#endif
