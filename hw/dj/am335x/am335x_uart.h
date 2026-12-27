/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The UART of a TI AM335x (AM335x TRM, chapter 19): a 16550 with FIFOs of 64
 * bytes, a second face of its first registers behind LCR, and registers of
 * its own from 0x20 on.
 */
#ifndef CDJ_AM335X_UART_H
#define CDJ_AM335X_UART_H

#include "hw/core/sysbus.h"
#include "chardev/char-fe.h"
#include "qom/object.h"

#define TYPE_AM335X_UART "am335x-uart"
OBJECT_DECLARE_SIMPLE_TYPE(Am335xUart, AM335X_UART)

#define AM335X_UART_SIZE 0x100
#define AM335X_UART_FIFO 64

struct Am335xUart {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    CharFrontend chr;
    qemu_irq irq;

    uint8_t fifo[AM335X_UART_FIFO];
    uint32_t head, count;
    bool overrun, thr_empty;            /* not yet told the CPU */
    uint32_t ier, fcr, efr, dll, dlh;
    uint32_t regs[AM335X_UART_SIZE / 4];        /* the others, as written */
};

#endif
