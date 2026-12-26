/* SPDX-License-Identifier: GPL-2.0-or-later */
/* TI AM335x clock/reset management registers (CM_PER, CM_WKUP, CM_DPLL, PRM). */
#ifndef CDJ_AM335X_CM_H
#define CDJ_AM335X_CM_H

#include "hw/core/sysbus.h"
#include "qom/object.h"

#define TYPE_AM335X_CM "am335x-cm"
OBJECT_DECLARE_SIMPLE_TYPE(Am335xCm, AM335X_CM)

#define AM335X_CM_SIZE 0x1000

struct Am335xCm {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    uint32_t regs[AM335X_CM_SIZE / 4];
};

#endif
