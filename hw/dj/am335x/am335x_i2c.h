/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x I2C controller as bus master, with every address on the bus
 * answered by a plain register-file slave (a register pointer written by the
 * first byte of a transfer, then data from there on).
 */
#ifndef CDJ_AM335X_I2C_H
#define CDJ_AM335X_I2C_H

#include "hw/core/sysbus.h"
#include "qom/object.h"

#define TYPE_AM335X_I2C "am335x-i2c"
OBJECT_DECLARE_SIMPLE_TYPE(Am335xI2c, AM335X_I2C)

/*
 * A slave that answers by itself instead of as a register file: the bytes
 * of a write go to write() as they come, a read takes its bytes from read(),
 * and start() opens each message.
 */
typedef struct Am335xI2cSlave {
    void (*start)(void *opaque, bool write);
    void (*write)(void *opaque, uint8_t byte);
    uint8_t (*read)(void *opaque);
    void *opaque;
} Am335xI2cSlave;

struct Am335xI2c {
    SysBusDevice parent_obj;
    MemoryRegion iomem;
    qemu_irq irq;

    uint32_t sysc, irqraw, irqenable, buf, cnt, con, oa, sa, psc, scll, sclh;
    bool busy;              /* between START and STOP */
    bool first;             /* the next written byte is the register pointer */
    uint32_t left;          /* bytes still to move in this transfer */
    uint8_t ptr;            /* the addressed slave's register pointer */
    GHashTable *slaves;     /* address -> uint8_t[256] */
    GHashTable *custom;     /* address -> Am335xI2cSlave */
    qemu_irq watch;         /* pulsed by each byte written to watch_addr */
    unsigned watch_addr;
};

void am335x_i2c_add_slave(Am335xI2c *s, unsigned addr, const Am335xI2cSlave *slave);
/* Pulse irq for every byte a master writes to the register-file slave at addr. */
void am335x_i2c_watch_writes(Am335xI2c *s, unsigned addr, qemu_irq irq);

#endif
