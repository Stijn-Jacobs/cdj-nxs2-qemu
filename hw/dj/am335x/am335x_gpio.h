/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x GPIO bank: 32 pins with direction, data in and out, set/clear
 * registers, edge and level detection and two interrupt lines.
 *
 * Inputs are the device's own qdev input lines; an output pin drives the
 * output line of the same number.
 */
#ifndef CDJ_AM335X_GPIO_H
#define CDJ_AM335X_GPIO_H

#include "hw/core/sysbus.h"
#include "qom/object.h"

#define TYPE_AM335X_GPIO "am335x-gpio"
OBJECT_DECLARE_SIMPLE_TYPE(Am335xGpio, AM335X_GPIO)

struct Am335xGpio {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    qemu_irq irq[2];
    qemu_irq out[32];

    uint32_t sysconfig, ctrl, oe, dataout, in;
    uint32_t level0, level1, rising, falling, debounce_en, debounce_time;
    uint32_t raw, enable[2];
    uint32_t prev;          /* the pin levels at the last update */
    uint32_t driven;        /* the levels last sent on the output lines */
    uint32_t known;         /* the pins whose output line has been sent */
    uint32_t oe_reset;      /* the directions the board's earlier boot stages left: 1 = input */
    unsigned traced;
    bool trace;             /* report each pin change on stderr */
    uint64_t base;          /* for the reports */
};

#endif
