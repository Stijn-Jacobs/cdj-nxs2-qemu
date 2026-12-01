/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Pioneer CDJ-400 CS3 TransDimension TD242LP (IC113 TDOTG242) USB OTG
 * controller at 0xD0000000.
 */
#ifndef CDJ400_TD242LP_H
#define CDJ400_TD242LP_H

#include "qemu/osdep.h"
#include "hw/core/sysbus.h"
#include "system/memory.h"

#define CDJ400_TD242LP_BASE 0xd0000000
#define CDJ400_TD242LP_SIZE (64 * 1024)

#define TYPE_CDJ400_TD242LP "cdj400.td242lp"
OBJECT_DECLARE_SIMPLE_TYPE(CDJ400TD242LPState, CDJ400_TD242LP)

DeviceState *cdj400_td242lp_init(MemoryRegion *sysmem, DeviceState *mcf5249_soc);
void cdj400_td242lp_set_vbus(CDJ400TD242LPState *s, bool present);
void cdj400_td242lp_dump_stats(DeviceState *dev);

#endif
