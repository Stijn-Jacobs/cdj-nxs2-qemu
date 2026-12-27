/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * SH7269 IIC3 channel n at 0xFFFEE000 + n * 0x400 as a bus master (manual
 * section 23). The bus is a QEMU I2C bus; a byte moves the moment it is
 * written or asked for, so the flags the driver waits on are set at once.
 *
 *   +0 ICCR1  bit7 ICE, bit6 RCVD, bit5 MST, bit4 TRS
 *   +1 ICCR2  bit7 BBSY, bit6 SCP: BBSY=1 SCP=0 issues a start condition,
 *             BBSY=0 SCP=0 a stop condition
 *   +3 ICIER  bit1 ACKBR, the acknowledge received (0 = ACK)
 *   +4 ICSR   bit7 TDRE, bit6 TEND, bit5 RDRF, bit4 NACKF, bit3 STOP;
 *             a flag clears when 0 is written to it
 *   +6 ICDRT  the byte to send; the first after a start is the address
 *   +7 ICDRR  the byte received. Reading it, as master receiver, receives
 *             the next byte; with RCVD set that byte is the last (the
 *             mixer's one-byte read sets RCVD before its dummy read).
 */
#include "sh7269.h"
#include "hw/i2c/i2c.h"

#define ICCR1_RCVD      0x40
#define ICCR1_MST       0x20
#define ICCR1_TRS       0x10
#define ICCR2_BBSY      0x80
#define ICCR2_SCP       0x40
#define ICIER_ACKBR     0x02
#define ICSR_TDRE       0x80
#define ICSR_TEND       0x40
#define ICSR_RDRF       0x20
#define ICSR_NACKF      0x10
#define ICSR_STOP       0x08

#define TYPE_SH7269_IIC3 "sh7269-iic3"
OBJECT_DECLARE_SIMPLE_TYPE(Sh7269Iic3, SH7269_IIC3)

struct Sh7269Iic3 {
    SysBusDevice parent;
    MemoryRegion iomem;
    I2CBus *bus;
    uint8_t iccr1, iccr2, icmr, icier, icsr, sar, icdrt, icdrr, nf2cyc;
    bool address_next;          /* the next ICDRT byte is an address */
    bool active;                /* a slave acknowledged its address */
    bool receiving;
};

static void iic3_ack(Sh7269Iic3 *s, bool nack)
{
    s->icier = (s->icier & ~ICIER_ACKBR) | (nack ? ICIER_ACKBR : 0);
    if (nack) {
        s->icsr |= ICSR_NACKF;
    }
}

static void iic3_receive(Sh7269Iic3 *s)
{
    s->icdrr = s->active ? i2c_recv(s->bus) : 0xff;
    s->icsr |= ICSR_RDRF;
}

static uint64_t iic3_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269Iic3 *s = opaque;
    uint8_t v;

    switch (off) {
    case 0: return s->iccr1;
    case 1: return s->iccr2;
    case 2: return s->icmr;
    case 3: return s->icier;
    case 4: return s->icsr;
    case 5: return s->sar;
    case 6: return s->icdrt;
    case 7:
        v = s->icdrr;
        s->icsr &= ~ICSR_RDRF;
        if (s->receiving) {
            iic3_receive(s);
            s->receiving = !(s->iccr1 & ICCR1_RCVD);
        }
        return v;
    case 8: return s->nf2cyc;
    default: return 0;
    }
}

static void iic3_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269Iic3 *s = opaque;

    switch (off) {
    case 0:
        s->iccr1 = val;
        s->receiving = s->active && (val & (ICCR1_MST | ICCR1_TRS)) ==
                       ICCR1_MST;
        break;
    case 1: {
        uint8_t busy = s->iccr2 & ICCR2_BBSY;

        if ((val & (ICCR2_BBSY | ICCR2_SCP)) == ICCR2_BBSY) {
            s->address_next = true;
            s->receiving = false;
            s->icsr = (s->icsr & ~ICSR_STOP) | ICSR_TDRE;
            busy = ICCR2_BBSY;
        } else if (!(val & (ICCR2_BBSY | ICCR2_SCP))) {
            if (s->active) {
                i2c_end_transfer(s->bus);
            }
            s->active = s->receiving = false;
            s->icsr = (s->icsr & ~ICSR_TDRE) | ICSR_STOP;
            busy = 0;
        }
        s->iccr2 = (val & ~(ICCR2_BBSY | ICCR2_SCP)) | busy;
        break;
    }
    case 2: s->icmr = val; break;
    case 3: s->icier = (s->icier & ICIER_ACKBR) | (val & ~ICIER_ACKBR); break;
    case 4: s->icsr &= val; break;
    case 5: s->sar = val; break;
    case 6:
        s->icdrt = val;
        if (s->address_next) {
            bool nack = i2c_start_transfer(s->bus, val >> 1, val & 1);

            s->address_next = false;
            s->active = !nack;
            iic3_ack(s, nack);
        } else {
            iic3_ack(s, !s->active || i2c_send(s->bus, val));
        }
        s->icsr |= ICSR_TDRE | ICSR_TEND;
        break;
    case 8: s->nf2cyc = val; break;
    }
}

static const MemoryRegionOps iic3_ops = {
    .read = iic3_read,
    .write = iic3_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 1 },
};

static const VMStateDescription vmstate_iic3 = {
    .name = "sh7269-iic3",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT8(iccr1, Sh7269Iic3),
        VMSTATE_UINT8(iccr2, Sh7269Iic3),
        VMSTATE_UINT8(icmr, Sh7269Iic3),
        VMSTATE_UINT8(icier, Sh7269Iic3),
        VMSTATE_UINT8(icsr, Sh7269Iic3),
        VMSTATE_UINT8(sar, Sh7269Iic3),
        VMSTATE_UINT8(icdrt, Sh7269Iic3),
        VMSTATE_UINT8(icdrr, Sh7269Iic3),
        VMSTATE_UINT8(nf2cyc, Sh7269Iic3),
        VMSTATE_BOOL(address_next, Sh7269Iic3),
        VMSTATE_BOOL(active, Sh7269Iic3),
        VMSTATE_BOOL(receiving, Sh7269Iic3),
        VMSTATE_END_OF_LIST()
    }
};

static void iic3_init(Object *obj)
{
    Sh7269Iic3 *s = SH7269_IIC3(obj);

    s->bus = i2c_init_bus(DEVICE(obj), "i2c");
    memory_region_init_io(&s->iomem, obj, &iic3_ops, s, "sh7269.iic3", 0x10);
    sysbus_init_mmio(SYS_BUS_DEVICE(obj), &s->iomem);
}

static void iic3_class_init(ObjectClass *klass, const void *data)
{
    DEVICE_CLASS(klass)->vmsd = &vmstate_iic3;
}

static const TypeInfo iic3_info = {
    .name = TYPE_SH7269_IIC3,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(Sh7269Iic3),
    .instance_init = iic3_init,
    .class_init = iic3_class_init,
};

static void iic3_register(void)
{
    type_register_static(&iic3_info);
}

type_init(iic3_register)

I2CBus *sh7269_iic3_init(MemoryRegion *sysmem, hwaddr base, unsigned ch)
{
    DeviceState *dev = qdev_new(TYPE_SH7269_IIC3);
    g_autofree char *name = g_strdup_printf("iic3-%u", ch);

    object_property_add_child(qdev_get_machine(), name, OBJECT(dev));
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    memory_region_add_subregion(sysmem, base,
                                sysbus_mmio_get_region(SYS_BUS_DEVICE(dev), 0));
    return SH7269_IIC3(dev)->bus;
}
