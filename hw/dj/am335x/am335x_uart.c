/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * TI AM335x UART (see am335x_uart.h). What is sent goes to the chardev at
 * once, whatever the speed set. A byte that finds the receive FIFO full is
 * lost and sets the overrun bit, as on the chip. No DMA, no modem lines, no
 * flow control: their registers keep what is written.
 */
#include "qemu/osdep.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/qdev-properties-system.h"
#include "migration/vmstate.h"
#include "am335x_uart.h"

#define REG_RHR         0x00            /* THR; DLL behind LCR */
#define REG_IER         0x04            /* DLH */
#define REG_IIR         0x08            /* FCR; EFR when LCR is 0xbf */
#define REG_LCR         0x0c
#define REG_LSR         0x14
#define REG_SYSS        0x58
#define REG_RXFIFO_LVL  0x64
#define REG_TXFIFO_LVL  0x68

#define LCR_DIVISOR     0x80
#define LCR_MODE_B      0xbf
#define IER_RHR         (1 << 0)
#define IER_THR         (1 << 1)
#define IER_LINE        (1 << 2)
#define IIR_NONE        0x01
#define IIR_THR         0x02
#define IIR_RHR         0x04
#define IIR_LINE        0x06
#define IIR_TIMEOUT     0x0c
#define IIR_FIFOS       0xc0
#define FCR_ENABLE      (1 << 0)
#define FCR_CLEAR_RX    (1 << 1)
#define FCR_CLEAR_TX    (1 << 2)
#define LSR_DATA        (1 << 0)
#define LSR_OVERRUN     (1 << 1)
#define LSR_TX_EMPTY    0x60

static unsigned rx_trigger(Am335xUart *s)
{
    static const uint8_t levels[] = { 8, 16, 56, 60 };

    return s->fcr & FCR_ENABLE ? levels[s->fcr >> 6 & 3] : 1;
}

static unsigned rx_depth(Am335xUart *s)
{
    return s->fcr & FCR_ENABLE ? AM335X_UART_FIFO : 1;
}

static uint32_t irq_reason(Am335xUart *s)
{
    if (s->ier & IER_LINE && s->overrun) {
        return IIR_LINE;
    }
    if (s->ier & IER_RHR && s->count) {
        /* fewer than the trigger level: the chip waits four more characters */
        return s->count >= rx_trigger(s) ? IIR_RHR : IIR_TIMEOUT;
    }
    return s->ier & IER_THR && s->thr_empty ? IIR_THR : IIR_NONE;
}

static void uart_update(Am335xUart *s)
{
    qemu_set_irq(s->irq, irq_reason(s) != IIR_NONE);
}

static void rx_clear(Am335xUart *s)
{
    s->head = s->count = 0;
}

static int uart_can_receive(void *opaque)
{
    Am335xUart *s = opaque;

    return rx_depth(s) - s->count;
}

static void uart_receive(void *opaque, const uint8_t *buf, int size)
{
    Am335xUart *s = opaque;

    for (int i = 0; i < size; i++) {
        if (s->count >= rx_depth(s)) {
            s->overrun = true;
            break;
        }
        s->fifo[(s->head + s->count++) % AM335X_UART_FIFO] = buf[i];
    }
    uart_update(s);
}

static uint32_t uart_take(Am335xUart *s)
{
    uint8_t byte = 0;

    if (s->count) {
        byte = s->fifo[s->head];
        s->head = (s->head + 1) % AM335X_UART_FIFO;
        s->count--;
        uart_update(s);
        qemu_chr_fe_accept_input(&s->chr);
    }
    return byte;
}

static uint64_t uart_read(void *opaque, hwaddr addr, unsigned size)
{
    Am335xUart *s = opaque;
    uint32_t lcr = s->regs[REG_LCR / 4], v;

    switch (addr & ~3u) {
    case REG_RHR:
        return lcr & LCR_DIVISOR ? s->dll : uart_take(s);
    case REG_IER:
        return lcr & LCR_DIVISOR ? s->dlh : s->ier;
    case REG_IIR:
        if (lcr == LCR_MODE_B) {
            return s->efr;
        }
        v = irq_reason(s);
        if (v == IIR_THR) {
            s->thr_empty = false;
            uart_update(s);
        }
        return v | (s->fcr & FCR_ENABLE ? IIR_FIFOS : 0);
    case REG_LSR:
        if (lcr == LCR_MODE_B) {
            break;
        }
        v = LSR_TX_EMPTY | (s->count ? LSR_DATA : 0) | (s->overrun ? LSR_OVERRUN : 0);
        s->overrun = false;
        uart_update(s);
        return v;
    case REG_SYSS:
        return 1;                       /* reset done */
    case REG_RXFIFO_LVL:
        return s->count;
    case REG_TXFIFO_LVL:
        return 0;
    }
    return s->regs[addr / 4];
}

static void uart_write(void *opaque, hwaddr addr, uint64_t val, unsigned size)
{
    Am335xUart *s = opaque;
    uint32_t lcr = s->regs[REG_LCR / 4];
    uint8_t byte = val;

    switch (addr & ~3u) {
    case REG_RHR:
        if (lcr & LCR_DIVISOR) {
            s->dll = byte;
            return;
        }
        qemu_chr_fe_write_all(&s->chr, &byte, 1);
        s->thr_empty = true;
        break;
    case REG_IER:
        if (lcr & LCR_DIVISOR) {
            s->dlh = byte;
            return;
        }
        s->thr_empty |= byte & ~s->ier & IER_THR;
        s->ier = byte;
        break;
    case REG_IIR:
        if (lcr == LCR_MODE_B) {
            s->efr = byte;
            return;
        }
        if (byte & FCR_CLEAR_RX || (byte ^ s->fcr) & FCR_ENABLE) {
            rx_clear(s);
        }
        s->fcr = byte & ~(FCR_CLEAR_RX | FCR_CLEAR_TX);
        qemu_chr_fe_accept_input(&s->chr);
        break;
    default:
        s->regs[addr / 4] = val;
        return;
    }
    uart_update(s);
}

static const MemoryRegionOps uart_ops = {
    .read = uart_read,
    .write = uart_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static void uart_realize(DeviceState *dev, Error **errp)
{
    Am335xUart *s = AM335X_UART(dev);

    memory_region_init_io(&s->iomem, OBJECT(s), &uart_ops, s,
                          TYPE_AM335X_UART, AM335X_UART_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
    sysbus_init_irq(SYS_BUS_DEVICE(s), &s->irq);
    qemu_chr_fe_set_handlers(&s->chr, uart_can_receive, uart_receive, NULL,
                             NULL, s, NULL, true);
}

static void uart_reset(DeviceState *dev)
{
    Am335xUart *s = AM335X_UART(dev);

    rx_clear(s);
    s->overrun = s->thr_empty = false;
    s->ier = s->fcr = s->efr = s->dll = s->dlh = 0;
    memset(s->regs, 0, sizeof(s->regs));
}

static const Property uart_properties[] = {
    DEFINE_PROP_CHR("chardev", Am335xUart, chr),
};

static const VMStateDescription vmstate_uart = {
    .name = TYPE_AM335X_UART,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT8_ARRAY(fifo, Am335xUart, AM335X_UART_FIFO),
        VMSTATE_UINT32(head, Am335xUart),
        VMSTATE_UINT32(count, Am335xUart),
        VMSTATE_BOOL(overrun, Am335xUart),
        VMSTATE_BOOL(thr_empty, Am335xUart),
        VMSTATE_UINT32(ier, Am335xUart),
        VMSTATE_UINT32(fcr, Am335xUart),
        VMSTATE_UINT32(efr, Am335xUart),
        VMSTATE_UINT32(dll, Am335xUart),
        VMSTATE_UINT32(dlh, Am335xUart),
        VMSTATE_UINT32_ARRAY(regs, Am335xUart, AM335X_UART_SIZE / 4),
        VMSTATE_END_OF_LIST()
    }
};

static void uart_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = uart_realize;
    device_class_set_legacy_reset(dc, uart_reset);
    device_class_set_props(dc, uart_properties);
    dc->vmsd = &vmstate_uart;
}

static const TypeInfo uart_info = {
    .name = TYPE_AM335X_UART,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(Am335xUart),
    .class_init = uart_class_init,
};

static void uart_register_types(void)
{
    type_register_static(&uart_info);
}

type_init(uart_register_types)
