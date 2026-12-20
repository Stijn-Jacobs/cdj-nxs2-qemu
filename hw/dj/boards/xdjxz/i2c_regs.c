/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * An I2C chip that is a bank of registers behind an index: the first byte
 * written after the address selects a register, later bytes write it and
 * the ones after it, and a read returns from the selected register on. The
 * mixer's codecs (0x9A, 0x22 on IIC3 channel 0) and its USB hub (0x58 on
 * channel 2) are set up this way, and the firmware reads every register
 * back to check it (0x1C008362, 0x1C008312, the hub task 0x1C01353A).
 */
#include "qemu/osdep.h"
#include "hw/i2c/i2c.h"
#include "migration/vmstate.h"
#include "xdjxz.h"

#define I2C_REGS_SIZE   256

OBJECT_DECLARE_SIMPLE_TYPE(CdjI2cRegs, CDJ_I2C_REGS)

struct CdjI2cRegs {
    I2CSlave parent;
    uint8_t reg[I2C_REGS_SIZE];
    uint8_t index;
    bool index_next;
};

static int i2c_regs_event(I2CSlave *i2c, enum i2c_event event)
{
    CdjI2cRegs *s = CDJ_I2C_REGS(i2c);

    if (event == I2C_START_SEND) {
        s->index_next = true;
    }
    return 0;
}

static int i2c_regs_send(I2CSlave *i2c, uint8_t data)
{
    CdjI2cRegs *s = CDJ_I2C_REGS(i2c);

    if (s->index_next) {
        s->index = data;
        s->index_next = false;
    } else {
        s->reg[s->index++] = data;
    }
    return 0;
}

static uint8_t i2c_regs_recv(I2CSlave *i2c)
{
    CdjI2cRegs *s = CDJ_I2C_REGS(i2c);

    return s->reg[s->index++];
}

static const VMStateDescription vmstate_i2c_regs = {
    .name = TYPE_CDJ_I2C_REGS,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_I2C_SLAVE(parent, CdjI2cRegs),
        VMSTATE_UINT8_ARRAY(reg, CdjI2cRegs, I2C_REGS_SIZE),
        VMSTATE_UINT8(index, CdjI2cRegs),
        VMSTATE_BOOL(index_next, CdjI2cRegs),
        VMSTATE_END_OF_LIST()
    }
};

static void i2c_regs_class_init(ObjectClass *klass, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);
    I2CSlaveClass *k = I2C_SLAVE_CLASS(klass);

    k->event = i2c_regs_event;
    k->send = i2c_regs_send;
    k->recv = i2c_regs_recv;
    dc->vmsd = &vmstate_i2c_regs;
}

static const TypeInfo i2c_regs_info = {
    .name = TYPE_CDJ_I2C_REGS,
    .parent = TYPE_I2C_SLAVE,
    .instance_size = sizeof(CdjI2cRegs),
    .class_init = i2c_regs_class_init,
};

static void i2c_regs_register(void)
{
    type_register_static(&i2c_regs_info);
}

type_init(i2c_regs_register)
