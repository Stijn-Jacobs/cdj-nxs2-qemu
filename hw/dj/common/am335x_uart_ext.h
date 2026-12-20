/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The registers a TI UART has beyond the 16550's eight (MDR1, SCR, SYSC,
 * SYSS, the FIFO levels...), for the block that follows the 16550 in
 * hw/char/serial-mm.c at 0x20.
 */
#ifndef CDJ_AM335X_UART_EXT_H
#define CDJ_AM335X_UART_EXT_H

#include "hw/core/sysbus.h"
#include "qom/object.h"

#define TYPE_AM335X_UART_EXT "am335x-uart-ext"
OBJECT_DECLARE_SIMPLE_TYPE(Am335xUartExt, AM335X_UART_EXT)

#define AM335X_UART_EXT_SIZE 0xe0

struct Am335xUartExt {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    uint32_t regs[AM335X_UART_EXT_SIZE / 4];
};

#endif
