/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x I2C (AM335x TRM, chapter 21), polled use: the status bits a
 * driver polls in IRQSTATUS_RAW (ARDY, RRDY, XRDY, BF, BB) follow the
 * transfer, and every 7-bit address ACKs. A slave is 256 registers that
 * read back what was written; the first byte of a write is the register
 * pointer, which then advances with each byte moved.
 *
 * Slave 0x60 stands in for the clock generator: its PLL reset register
 * (177) has self-clearing bits, which firmware polls after setting them.
 * FIFO mode, DMA and 10-bit addressing are not modelled, and the slaves'
 * contents are not part of a saved state.
 */
#include "qemu/osdep.h"
#include "qemu/log.h"
#include "hw/core/irq.h"
#include "migration/vmstate.h"
#include "am335x_i2c.h"

#define REG_SYSC        0x10
#define REG_IRQ_RAW     0x24
#define REG_IRQ_STATUS  0x28
#define REG_IRQ_SET     0x2c
#define REG_IRQ_CLR     0x30
#define REG_SYSS        0x90
#define REG_BUF         0x94
#define REG_CNT         0x98
#define REG_DATA        0x9c
#define REG_CON         0xa4
#define REG_OA          0xa8
#define REG_SA          0xac
#define REG_PSC         0xb0
#define REG_SCLL        0xb4
#define REG_SCLH        0xb8
#define REG_BUFSTAT     0xc0

#define SYSC_SRST       (1u << 1)
#define CON_STT         (1u << 0)
#define CON_STP         (1u << 1)
#define CON_TRX         (1u << 9)
#define CON_EN          (1u << 15)

#define IRQ_ARDY        (1u << 2)
#define IRQ_RRDY        (1u << 3)
#define IRQ_XRDY        (1u << 4)
#define IRQ_BF          (1u << 8)
#define IRQ_BB          (1u << 12)

#define CLOCKGEN_ADDR   0x60
#define CLOCKGEN_PLLRST 177
#define CLOCKGEN_SELFCLR 0xa0

void am335x_i2c_add_slave(Am335xI2c *s, unsigned addr, const Am335xI2cSlave *slave)
{
    g_hash_table_insert(s->custom, GUINT_TO_POINTER(addr),
                        g_memdup2(slave, sizeof(*slave)));
}

static Am335xI2cSlave *i2c_custom(Am335xI2c *s)
{
    return g_hash_table_lookup(s->custom, GUINT_TO_POINTER(s->sa & 0x3ff));
}

static uint8_t *i2c_slave(Am335xI2c *s)
{
    uint32_t addr = s->sa & 0x3ff;
    uint8_t *regs = g_hash_table_lookup(s->slaves, GUINT_TO_POINTER(addr));

    if (!regs) {
        regs = g_malloc0(256);
        g_hash_table_insert(s->slaves, GUINT_TO_POINTER(addr), regs);
    }
    return regs;
}

static void i2c_update_irq(Am335xI2c *s)
{
    qemu_set_irq(s->irq, (s->irqraw & s->irqenable) != 0);
}

void am335x_i2c_watch_writes(Am335xI2c *s, unsigned addr, qemu_irq irq)
{
    s->watch_addr = addr;
    s->watch = irq;
}

static void i2c_slave_write(Am335xI2c *s, uint8_t byte)
{
    uint8_t *regs = i2c_slave(s);
    Am335xI2cSlave *c = i2c_custom(s);

    if (c) {
        c->write(c->opaque, byte);
        return;
    }
    if (s->first) {
        s->ptr = byte;
        s->first = false;
        return;
    }
    if ((s->sa & 0x3ff) == CLOCKGEN_ADDR && s->ptr == CLOCKGEN_PLLRST) {
        byte &= ~CLOCKGEN_SELFCLR;
    }
    regs[s->ptr++] = byte;
    if (s->watch && (s->sa & 0x3ff) == s->watch_addr) {
        qemu_irq_pulse(s->watch);
    }
}

/* The ready flag is up while a byte is wanted; the driver clears it after
 * each byte, which is when the next one is asked for. */
static void i2c_ready(Am335xI2c *s)
{
    if (s->busy && s->left) {
        s->irqraw |= (s->con & CON_TRX) ? IRQ_XRDY : IRQ_RRDY;
    }
}

/* A byte moved: the transfer is done after the last one. */
static void i2c_advance(Am335xI2c *s)
{
    if (s->left && !--s->left) {
        s->irqraw |= IRQ_ARDY;
    }
}

static void i2c_start(Am335xI2c *s)
{
    s->busy = true;
    s->irqraw |= IRQ_BB;
    s->left = s->cnt & 0xffff;
    s->first = s->con & CON_TRX;
    if (i2c_custom(s)) {
        i2c_custom(s)->start(i2c_custom(s)->opaque, s->con & CON_TRX);
    }
    i2c_ready(s);
}

static void i2c_stop(Am335xI2c *s)
{
    s->busy = false;
    s->left = 0;
    s->irqraw &= ~(IRQ_BB | IRQ_XRDY | IRQ_RRDY);
    s->irqraw |= IRQ_BF;
}

static uint64_t i2c_read(void *opaque, hwaddr addr, unsigned size)
{
    Am335xI2c *s = opaque;
    uint8_t byte;

    switch (addr) {
    case REG_SYSC:
        return s->sysc;
    case REG_IRQ_RAW:
        return s->irqraw;
    case REG_IRQ_STATUS:
        return s->irqraw & s->irqenable;
    case REG_IRQ_SET:
    case REG_IRQ_CLR:
        return s->irqenable;
    case REG_SYSS:
        return 1;
    case REG_BUF:
        return s->buf;
    case REG_CNT:
        return s->cnt;
    case REG_DATA:
        if (!s->busy || (s->con & CON_TRX)) {
            return 0;
        }
        byte = i2c_custom(s) ? i2c_custom(s)->read(i2c_custom(s)->opaque)
                             : i2c_slave(s)[s->ptr++];
        i2c_advance(s);
        i2c_update_irq(s);
        return byte;
    case REG_CON:
        return s->con;
    case REG_OA:
        return s->oa;
    case REG_SA:
        return s->sa;
    case REG_PSC:
        return s->psc;
    case REG_SCLL:
        return s->scll;
    case REG_SCLH:
        return s->sclh;
    case REG_BUFSTAT:
        return 0;
    }
    qemu_log_mask(LOG_UNIMP, "am335x-i2c: read of 0x%x\n", (unsigned)addr);
    return 0;
}

static void i2c_reset(DeviceState *dev)
{
    Am335xI2c *s = AM335X_I2C(dev);

    s->sysc = s->irqraw = s->irqenable = s->buf = s->cnt = s->con = 0;
    s->oa = s->sa = s->psc = s->scll = s->sclh = 0;
    s->busy = false;
    s->left = 0;
    if (s->slaves) {
        g_hash_table_remove_all(s->slaves);
    }
    i2c_update_irq(s);
}

static void i2c_write(void *opaque, hwaddr addr, uint64_t val, unsigned size)
{
    Am335xI2c *s = opaque;

    switch (addr) {
    case REG_SYSC:
        if (val & SYSC_SRST) {
            i2c_reset(DEVICE(s));
            val &= ~SYSC_SRST;
        }
        s->sysc = val;
        return;
    case REG_IRQ_RAW:
        s->irqraw |= val;
        break;
    case REG_IRQ_STATUS:
        s->irqraw &= ~(uint32_t)val;
        i2c_ready(s);
        break;
    case REG_IRQ_SET:
        s->irqenable |= val;
        break;
    case REG_IRQ_CLR:
        s->irqenable &= ~(uint32_t)val;
        break;
    case REG_BUF:
        s->buf = val;
        break;
    case REG_CNT:
        s->cnt = val;
        break;
    case REG_DATA:
        if (s->busy && (s->con & CON_TRX)) {
            i2c_slave_write(s, val);
            i2c_advance(s);
        }
        break;
    case REG_CON:
        s->con = val & ~(CON_STT | CON_STP);
        if ((val & CON_EN) && (val & CON_STT)) {
            i2c_start(s);
        }
        if ((val & CON_EN) && (val & CON_STP)) {
            i2c_stop(s);
        }
        break;
    case REG_OA:
        s->oa = val;
        break;
    case REG_SA:
        s->sa = val;
        break;
    case REG_PSC:
        s->psc = val;
        break;
    case REG_SCLL:
        s->scll = val;
        break;
    case REG_SCLH:
        s->sclh = val;
        break;
    default:
        qemu_log_mask(LOG_UNIMP, "am335x-i2c: write of 0x%x to 0x%x\n",
                      (unsigned)val, (unsigned)addr);
    }
    i2c_update_irq(s);
}

static const MemoryRegionOps i2c_ops = {
    .read = i2c_read,
    .write = i2c_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static void i2c_realize(DeviceState *dev, Error **errp)
{
    Am335xI2c *s = AM335X_I2C(dev);

    s->custom = g_hash_table_new_full(g_direct_hash, g_direct_equal, NULL, g_free);
    s->slaves = g_hash_table_new_full(g_direct_hash, g_direct_equal, NULL,
                                      g_free);
    memory_region_init_io(&s->iomem, OBJECT(s), &i2c_ops, s, TYPE_AM335X_I2C,
                          0x1000);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
    sysbus_init_irq(SYS_BUS_DEVICE(s), &s->irq);
}

static const VMStateDescription vmstate_i2c = {
    .name = TYPE_AM335X_I2C,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32(sysc, Am335xI2c),
        VMSTATE_UINT32(irqraw, Am335xI2c),
        VMSTATE_UINT32(irqenable, Am335xI2c),
        VMSTATE_UINT32(buf, Am335xI2c),
        VMSTATE_UINT32(cnt, Am335xI2c),
        VMSTATE_UINT32(con, Am335xI2c),
        VMSTATE_UINT32(sa, Am335xI2c),
        VMSTATE_BOOL(busy, Am335xI2c),
        VMSTATE_BOOL(first, Am335xI2c),
        VMSTATE_UINT32(left, Am335xI2c),
        VMSTATE_UINT8(ptr, Am335xI2c),
        VMSTATE_END_OF_LIST()
    }
};

static void i2c_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = i2c_realize;
    device_class_set_legacy_reset(dc, i2c_reset);
    dc->vmsd = &vmstate_i2c;
}

static const TypeInfo i2c_info = {
    .name = TYPE_AM335X_I2C,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(Am335xI2c),
    .class_init = i2c_class_init,
};

static void i2c_register_types(void)
{
    type_register_static(&i2c_info);
}

type_init(i2c_register_types)
