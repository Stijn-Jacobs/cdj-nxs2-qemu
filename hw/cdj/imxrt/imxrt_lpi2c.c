/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * i.MX RT10xx LPI2C, master only, on a QEMU I2C bus. A command written to
 * MTDR is carried out at once: START sends the address, DATA a byte, RECEIVE
 * reads its bytes into the RX FIFO, STOP ends the transfer. An address or a
 * byte no device acknowledges sets NDF and ends the transfer. So the TX FIFO
 * is always empty and TDF always set; the RX FIFO holds a whole RECEIVE.
 * The slave side, DMA requests, glitch filters and timeouts are not
 * modelled.
 */
#include "qemu/osdep.h"
#include "hw/core/irq.h"
#include "hw/core/sysbus.h"
#include "hw/i2c/i2c.h"
#include "imxrt.h"

OBJECT_DECLARE_SIMPLE_TYPE(ImxrtLpi2c, IMXRT_LPI2C)

enum {
    VERID = 0x00, PARAM = 0x04, MCR = 0x10, MSR = 0x14, MIER = 0x18,
    MFSR = 0x5C, MTDR = 0x60, MRDR = 0x70, REGS = 0x74,
};

#define MCR_RST   (1u << 1)
#define MCR_RTF   (1u << 8)
#define MCR_RRF   (1u << 9)
#define MSR_TDF   (1u << 0)
#define MSR_RDF   (1u << 1)
#define MSR_SDF   (1u << 9)
#define MSR_NDF   (1u << 10)
#define MSR_W1C   0x7F00u
#define MSR_MBF   (1u << 24)
#define MSR_BBF   (1u << 25)
#define MRDR_RXEMPTY (1u << 14)

enum { CMD_TX, CMD_RX, CMD_STOP, CMD_RX_DISCARD, CMD_START, CMD_START_NACK };

struct ImxrtLpi2c {
    SysBusDevice parent_obj;
    MemoryRegion mr;
    I2CBus *bus;
    qemu_irq irq;
    uint32_t regs[REGS / 4];
    uint32_t flags;             /* MSR's write-1-to-clear bits */
    bool busy;
    uint8_t rx[256];
    unsigned rx_head, rx_count;
};

static uint32_t lpi2c_msr(ImxrtLpi2c *s)
{
    return MSR_TDF | (s->rx_count ? MSR_RDF : 0) | s->flags | (s->busy ? MSR_MBF | MSR_BBF : 0);
}

static void lpi2c_update(ImxrtLpi2c *s)
{
    qemu_set_irq(s->irq, !!(lpi2c_msr(s) & s->regs[MIER / 4]));
}

static void lpi2c_end(ImxrtLpi2c *s, uint32_t flags)
{
    if (s->busy) {
        i2c_end_transfer(s->bus);
        s->busy = false;
    }
    s->flags |= flags | MSR_SDF;
}

static void lpi2c_command(ImxrtLpi2c *s, uint32_t val)
{
    uint8_t data = val;

    /* After a NACK the master sends nothing more until the flag is cleared. */
    if (s->flags & MSR_NDF) {
        return;
    }
    switch (extract32(val, 8, 3)) {
    case CMD_START:
    case CMD_START_NACK:
        s->busy = true;
        if (i2c_start_transfer(s->bus, data >> 1, data & 1)) {
            lpi2c_end(s, MSR_NDF);
        }
        break;
    case CMD_TX:
        if (s->busy && i2c_send(s->bus, data)) {
            lpi2c_end(s, MSR_NDF);
        }
        break;
    case CMD_RX:
    case CMD_RX_DISCARD:
        for (unsigned n = 0; n <= data && s->busy; n++) {
            uint8_t byte = i2c_recv(s->bus);

            if (extract32(val, 8, 3) == CMD_RX && s->rx_count < sizeof(s->rx)) {
                s->rx[(s->rx_head + s->rx_count++) % sizeof(s->rx)] = byte;
            }
        }
        break;
    case CMD_STOP:
        lpi2c_end(s, 0);
        break;
    }
}

static uint64_t lpi2c_read(void *opaque, hwaddr off, unsigned size)
{
    ImxrtLpi2c *s = opaque;
    uint32_t val;

    switch (off) {
    case PARAM:
        return 0x0202;          /* 4-word TX and RX FIFOs */
    case MSR:
        return lpi2c_msr(s);
    case MFSR:
        return MIN(s->rx_count, 4) << 16;
    case MRDR:
        if (!s->rx_count) {
            return MRDR_RXEMPTY;
        }
        val = s->rx[s->rx_head];
        s->rx_head = (s->rx_head + 1) % sizeof(s->rx);
        s->rx_count--;
        lpi2c_update(s);
        return val;
    }
    return off < REGS ? s->regs[off / 4] : 0;
}

static void lpi2c_reset_master(ImxrtLpi2c *s)
{
    if (s->busy) {
        i2c_end_transfer(s->bus);
    }
    memset(s->regs, 0, sizeof(s->regs));
    s->flags = 0;
    s->busy = false;
    s->rx_head = s->rx_count = 0;
}

static void lpi2c_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    ImxrtLpi2c *s = opaque;

    switch (off) {
    case MCR:
        if (val & MCR_RST) {
            lpi2c_reset_master(s);
        }
        if (val & MCR_RRF) {
            s->rx_head = s->rx_count = 0;
        }
        s->regs[MCR / 4] = val & ~(MCR_RTF | MCR_RRF);
        break;
    case MSR:
        s->flags &= ~(val & MSR_W1C);
        break;
    case MTDR:
        lpi2c_command(s, val);
        break;
    case MFSR:
    case MRDR:
        break;
    default:
        if (off < REGS) {
            s->regs[off / 4] = val;
        }
    }
    lpi2c_update(s);
}

static const MemoryRegionOps lpi2c_ops = {
    .read = lpi2c_read,
    .write = lpi2c_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl.min_access_size = 4,
    .impl.max_access_size = 4,
};

static void lpi2c_reset(DeviceState *dev)
{
    ImxrtLpi2c *s = IMXRT_LPI2C(dev);

    lpi2c_reset_master(s);
    lpi2c_update(s);
}

static void lpi2c_init(Object *obj)
{
    ImxrtLpi2c *s = IMXRT_LPI2C(obj);

    memory_region_init_io(&s->mr, obj, &lpi2c_ops, s, "imxrt.lpi2c", 0x4000);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->mr);
    sysbus_init_irq(SYS_BUS_DEVICE(obj), &s->irq);
    s->bus = i2c_init_bus(DEVICE(obj), "i2c");
}

static void lpi2c_class_init(ObjectClass *klass, const void *data)
{
    device_class_set_legacy_reset(DEVICE_CLASS(klass), lpi2c_reset);
}

static const TypeInfo lpi2c_info = {
    .name = TYPE_IMXRT_LPI2C,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(ImxrtLpi2c),
    .instance_init = lpi2c_init,
    .class_init = lpi2c_class_init,
};

static void lpi2c_register_types(void)
{
    type_register_static(&lpi2c_info);
}

type_init(lpi2c_register_types)
