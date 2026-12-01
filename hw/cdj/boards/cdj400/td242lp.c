/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Pioneer CDJ-400 CS3 TransDimension TD242LP (IC113 TDOTG242) USB OTG
 * controller at 0xD0000000.
 *
 * The ColdFire firmware accesses TD242LP 32-bit registers as two consecutive
 * big-endian 16-bit halfwords (low 16 bits at +off, high 16 bits at +off+2,
 * see td242lp_write32/read32 at 0x310ffd30/0x310ffd64), and polls byte
 * +0x00F9 bit 0 (host port 2 current-connect status) for the front USB-A port.
 * Interrupt output XUSBIRQ (active low) routes to MCF5249 GPIO1 (vec 0x61).
 */
#include "td242lp.h"
#include "mcf5249.h"
#include "qapi/error.h"
#include "hw/core/irq.h"
#include "hw/usb/usb.h"
#include "qemu/log.h"
#include "qemu/timer.h"

#define TD242LP_REG_WORDS 0x100
#define TD242LP_REG_CORE_STATUS 0x0004
#define TD242LP_REG_CORE_ENABLE 0x0008
#define TD242LP_REG_RESET 0x0010
#define TD242LP_REG_REVISION 0x003c
#define TD242LP_REG_HOST_CONTROL 0x0080
#define TD242LP_REG_HOST_STATUS 0x0088
#define TD242LP_REG_HOST_ENABLE 0x008c
#define TD242LP_REG_X_STATUS 0x0098
#define TD242LP_REG_Y_STATUS 0x009c
#define TD242LP_REG_XY_ENABLE 0x00a0
#define TD242LP_REG_X_FILL 0x00a8
#define TD242LP_REG_Y_FILL 0x00ac
#define TD242LP_REG_ETD_ENABLE 0x00c0
#define TD242LP_REG_ETD_DONE 0x00d0
#define TD242LP_REG_ETD_DONE_ENABLE 0x00d4
#define TD242LP_REG_FRAME_NUMBER 0x00e0
#define TD242LP_REG_HUB_DESCRIPTOR 0x00e8
#define TD242LP_REG_PORT_1 0x00f4
#define TD242LP_REG_PORT_2 0x00f8
#define TD242LP_DESC_BASE 0x0200
#define TD242LP_DESC_SIZE 0x0400
#define TD242LP_DATA_BASE 0x1000
#define TD242LP_DATA_SIZE 0x1000
#define TD242LP_ETD_COUNT 32
#define TD242LP_ETD_BYTES 16
#define TD242LP_HOST_IRQ 0x0001
#define TD242LP_IRQ_BUFFER 0x0001
#define TD242LP_IRQ_DONE 0x0002
#define TD242LP_IRQ_PORT 0x0040
#define TD242LP_PORT_CONNECTED 0x0001
#define TD242LP_PORT_ENABLED 0x0002
#define TD242LP_PORT_SUSPENDED 0x0004
#define TD242LP_PORT_RESET 0x0010
#define TD242LP_PORT_POWERED 0x0100
#define TD242LP_PORT_LOW_SPEED 0x0200
#define TD242LP_PORT_CONNECT_CHANGED (1u << 16)
#define TD242LP_PORT_RESET_CHANGED (1u << 20)
#define TD242LP_PORT_CHANGE_MASK 0x001f0000
#define TD242LP_ETD_BYTES_MASK 0x001fffff
#define TD242LP_HOST_POLL_NS 250000

struct CDJ400TD242LPState {
    SysBusDevice parent_obj;

    MemoryRegion iomem;
    DeviceState *soc;
    qemu_irq irq;
    USBBus bus;
    USBPort port;
    USBPacket packet;
    QEMUTimer *poll_timer;
    bool attached;
    bool pending;
    unsigned active_etd;
    unsigned packet_len;
    uint8_t packet_data[1024];
    uint32_t use_y;

    uint16_t regs[TD242LP_REG_WORDS];
    uint16_t desc[TD242LP_DESC_SIZE / 2];
    uint16_t data[TD242LP_DATA_SIZE / 2];
    uint64_t reads;
    uint64_t writes;
    uint64_t f8_reads;
    uint32_t unimp_logs;
    uint64_t host_packets;
    uint64_t host_completions;
    bool irq_asserted;
};

static void td242lp_update_irq(CDJ400TD242LPState *s, bool asserted)
{
    if (s->irq_asserted == asserted) {
        return;
    }
    s->irq_asserted = asserted;
    qemu_set_irq(s->irq, asserted ? 1 : 0);
    if (s->soc) {
        mcf5249_soc_set_gpio1(s->soc, !asserted);
    }
}

static uint32_t td242lp_get32(const uint16_t *words)
{
    return words[0] | (uint32_t)words[1] << 16;
}

static void td242lp_put32(uint16_t *words, uint32_t val)
{
    words[0] = val;
    words[1] = val >> 16;
}

static uint32_t td242lp_reg(const CDJ400TD242LPState *s, unsigned off)
{
    return td242lp_get32(&s->regs[off >> 1]);
}

static void td242lp_set(CDJ400TD242LPState *s, unsigned off, uint32_t val)
{
    td242lp_put32(&s->regs[off >> 1], val);
}

static void td242lp_host_irq(CDJ400TD242LPState *s)
{
    uint32_t ints = 0;
    uint32_t core_status = td242lp_reg(s, TD242LP_REG_CORE_STATUS);

    if (((td242lp_reg(s, TD242LP_REG_PORT_1) |
          td242lp_reg(s, TD242LP_REG_PORT_2)) & TD242LP_PORT_CHANGE_MASK)) {
        ints |= TD242LP_IRQ_PORT;
    }
    if (td242lp_reg(s, TD242LP_REG_ETD_DONE) &
        td242lp_reg(s, TD242LP_REG_ETD_DONE_ENABLE)) {
        ints |= TD242LP_IRQ_DONE;
    }
    if ((td242lp_reg(s, TD242LP_REG_X_STATUS) |
         td242lp_reg(s, TD242LP_REG_Y_STATUS)) &
        td242lp_reg(s, TD242LP_REG_XY_ENABLE)) {
        ints |= TD242LP_IRQ_BUFFER;
    }
    td242lp_set(s, TD242LP_REG_HOST_STATUS, ints);
    core_status &= ~TD242LP_HOST_IRQ;
    if (ints & td242lp_reg(s, TD242LP_REG_HOST_ENABLE)) {
        core_status |= TD242LP_HOST_IRQ;
    }
    td242lp_set(s, TD242LP_REG_CORE_STATUS, core_status);
    td242lp_update_irq(s, core_status & td242lp_reg(s, TD242LP_REG_CORE_ENABLE));
}

static void td242lp_cancel_packet(CDJ400TD242LPState *s)
{
    if (s->pending && usb_packet_is_inflight(&s->packet)) {
        usb_cancel_packet(&s->packet);
    }
    s->pending = false;
}

static void td242lp_update_port(CDJ400TD242LPState *s, uint32_t status)
{
    uint32_t old_status = td242lp_reg(s, TD242LP_REG_PORT_2);

    status &= ~(TD242LP_PORT_CONNECTED | TD242LP_PORT_LOW_SPEED);
    if (s->attached && (status & TD242LP_PORT_POWERED)) {
        status |= TD242LP_PORT_CONNECTED;
        if (s->port.dev->speed == USB_SPEED_LOW) {
            status |= TD242LP_PORT_LOW_SPEED;
        }
    } else {
        status &= ~(TD242LP_PORT_ENABLED | TD242LP_PORT_SUSPENDED);
    }
    if ((old_status ^ status) & TD242LP_PORT_CONNECTED) {
        status |= TD242LP_PORT_CONNECT_CHANGED;
    }
    td242lp_set(s, TD242LP_REG_PORT_2, status);
    td242lp_host_irq(s);
}

static void td242lp_port_write(CDJ400TD242LPState *s, unsigned off,
                               uint32_t cmd)
{
    uint32_t status = td242lp_reg(s, off);

    status &= ~(cmd & TD242LP_PORT_CHANGE_MASK);
    if (cmd & TD242LP_PORT_POWERED) {
        status |= TD242LP_PORT_POWERED;
    }
    if (cmd & TD242LP_PORT_LOW_SPEED) {
        status &= ~TD242LP_PORT_POWERED;
    }
    if (cmd & TD242LP_PORT_CONNECTED) {
        status &= ~TD242LP_PORT_ENABLED;
    }
    if (status & TD242LP_PORT_CONNECTED) {
        status |= cmd & (TD242LP_PORT_ENABLED | TD242LP_PORT_SUSPENDED);
    }
    if (cmd & 0x0008) {
        status &= ~TD242LP_PORT_SUSPENDED;
    }
    if (off == TD242LP_REG_PORT_2) {
        if (s->attached && (status & TD242LP_PORT_POWERED) &&
            (cmd & TD242LP_PORT_RESET)) {
            td242lp_cancel_packet(s);
            usb_device_reset(s->port.dev);
            status |= TD242LP_PORT_ENABLED | TD242LP_PORT_RESET_CHANGED;
        }
        td242lp_update_port(s, status);
    } else {
        td242lp_set(s, off, status);
        td242lp_host_irq(s);
    }
}

static uint16_t *td242lp_etd(CDJ400TD242LPState *s, unsigned index)
{
    return &s->desc[index * TD242LP_ETD_BYTES / 2];
}

/* Data RAM is little-endian within each controller halfword. */
static void td242lp_packet_buffer(CDJ400TD242LPState *s, unsigned off,
                                  unsigned len, bool to_ram)
{
    for (unsigned i = 0; i < len; i++, off++) {
        uint16_t *word = &s->data[off >> 1];
        unsigned shift = (off & 1) * 8;

        if (to_ram) {
            *word = (*word & ~(0xff << shift)) | (s->packet_data[i] << shift);
        } else {
            s->packet_data[i] = *word >> shift;
        }
    }
}

static int td242lp_packet_code(int status)
{
    switch (status) {
    case USB_RET_SUCCESS:
        return 0;
    case USB_RET_STALL:
        return 4;
    case USB_RET_BABBLE:
        return 8;
    default:
        return 5; /* Device not responding */
    }
}

static void td242lp_complete_etd(CDJ400TD242LPState *s, unsigned index, int cc)
{
    uint32_t bit = 1u << index;
    uint16_t *desc = td242lp_etd(s, index);
    uint32_t flags = td242lp_get32(desc + 4);

    td242lp_put32(desc + 4, (flags & 0x0fffffff) | (uint32_t)cc << 28);
    td242lp_set(s, TD242LP_REG_ETD_ENABLE,
                td242lp_reg(s, TD242LP_REG_ETD_ENABLE) & ~bit);
    td242lp_set(s, TD242LP_REG_ETD_DONE,
                td242lp_reg(s, TD242LP_REG_ETD_DONE) | bit);
    s->host_completions++;
    td242lp_host_irq(s);
}

static unsigned td242lp_buffer_offset(uint16_t *desc, bool y)
{
    return desc[y ? 3 : 2] & (TD242LP_DATA_SIZE - 1);
}

static void td242lp_complete_packet(CDJ400TD242LPState *s)
{
    USBPacket *p = &s->packet;
    unsigned index = s->active_etd;
    uint32_t bit = 1u << index;
    bool y = s->use_y & bit;
    unsigned fill = y ? TD242LP_REG_Y_FILL : TD242LP_REG_X_FILL;
    unsigned irq = y ? TD242LP_REG_Y_STATUS : TD242LP_REG_X_STATUS;
    uint16_t *desc = td242lp_etd(s, index);
    uint32_t count = td242lp_get32(desc + 6);
    unsigned length = MIN(p->actual_length, s->packet_len);
    unsigned remain = count & TD242LP_ETD_BYTES_MASK;

    s->pending = false;
    if (p->status == USB_RET_NAK) {
        return;
    }
    if (p->status != USB_RET_SUCCESS) {
        td242lp_complete_etd(s, index, td242lp_packet_code(p->status));
        return;
    }
    if (p->pid == USB_TOKEN_IN) {
        td242lp_packet_buffer(s, td242lp_buffer_offset(desc, y), length, true);
        td242lp_set(s, fill, td242lp_reg(s, fill) | bit);
    } else {
        td242lp_set(s, fill, td242lp_reg(s, fill) & ~bit);
    }
    if (s->packet_len) {
        td242lp_set(s, irq, td242lp_reg(s, irq) | bit);
    }
    remain -= length;
    td242lp_put32(desc + 6, (count & ~TD242LP_ETD_BYTES_MASK) | remain);
    desc[1] ^= 0x1000; /* Carry data toggle into the next transfer. */
    s->use_y ^= bit;
    if (!remain || length < s->packet_len) {
        td242lp_complete_etd(s, index, 0);
    } else {
        td242lp_host_irq(s);
    }
}

static void td242lp_poll(void *opaque)
{
    CDJ400TD242LPState *s = opaque;
    uint32_t enabled = td242lp_reg(s, TD242LP_REG_ETD_ENABLE);

    if (s->pending || (td242lp_reg(s, TD242LP_REG_HOST_CONTROL) & 0x0c) != 8) {
        goto out;
    }
    while (enabled) {
        unsigned index = ctz32(enabled);
        uint32_t bit = 1u << index;
        bool y = s->use_y & bit;
        uint16_t *desc = td242lp_etd(s, index);
        unsigned dir = (desc[0] >> 11) & 3;
        unsigned epnum = (desc[0] >> 7) & 0x0f;
        unsigned off = td242lp_buffer_offset(desc, y);
        unsigned size = (td242lp_get32(desc + 6) >> 21) & 0x7ff;
        unsigned len;

        if (!size) {
            size = 64;
        }
        len = MIN(td242lp_get32(desc + 6) & TD242LP_ETD_BYTES_MASK, size);
        unsigned fill = y ? TD242LP_REG_Y_FILL : TD242LP_REG_X_FILL;
        USBDevice *dev;
        USBEndpoint *ep;
        int pid;

        enabled &= ~bit;
        if (!dir || dir == 3) {
            dir = desc[5] & 3;
        }
        if (dir == 3 || (desc[0] & 0xc000) == 0x4000 ||
            off + len > TD242LP_DATA_SIZE) {
            td242lp_complete_etd(s, index, 5);
            continue;
        }
        pid = dir == 2 ? USB_TOKEN_IN : dir == 1 ? USB_TOKEN_OUT : USB_TOKEN_SETUP;
        if (len && !!(td242lp_reg(s, fill) & bit) == (pid == USB_TOKEN_IN)) {
            continue;
        }
        dev = usb_find_device(&s->port, desc[0] & 0x7f);
        if (!dev || !(td242lp_reg(s, TD242LP_REG_PORT_2) & TD242LP_PORT_ENABLED)) {
            td242lp_complete_etd(s, index, 5);
            continue;
        }
        if (pid != USB_TOKEN_IN) {
            td242lp_packet_buffer(s, off, len, false);
        }
        ep = usb_ep_get(dev, pid, epnum);
        s->active_etd = index;
        s->packet_len = len;
        usb_packet_setup(&s->packet, pid, ep, 0, index, false, false);
        usb_packet_addbuf(&s->packet, s->packet_data, len);
        usb_handle_packet(dev, &s->packet);
        s->host_packets++;
        if (s->packet.status == USB_RET_ASYNC) {
            s->pending = true;
            usb_device_flush_ep_queue(dev, ep);
            break;
        }
        td242lp_complete_packet(s);
    }
out:
    timer_mod_ns(s->poll_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) +
                 TD242LP_HOST_POLL_NS);
}

static void td242lp_attach(USBPort *port)
{
    CDJ400TD242LPState *s = port->opaque;

    s->attached = true;
    td242lp_update_port(s, td242lp_reg(s, TD242LP_REG_PORT_2));
}

static void td242lp_detach(USBPort *port)
{
    CDJ400TD242LPState *s = port->opaque;

    td242lp_cancel_packet(s);
    s->attached = false;
    td242lp_update_port(s, td242lp_reg(s, TD242LP_REG_PORT_2));
}

static void td242lp_child_detach(USBPort *port, USBDevice *dev)
{
    CDJ400TD242LPState *s = port->opaque;

    if (s->pending && s->packet.ep->dev == dev) {
        td242lp_cancel_packet(s);
    }
}

static void td242lp_usb_complete(USBPort *port, USBPacket *p)
{
    CDJ400TD242LPState *s = port->opaque;

    if (p->status == USB_RET_REMOVE_FROM_QUEUE) {
        td242lp_cancel_packet(s);
    } else {
        td242lp_complete_packet(s);
    }
}

static USBPortOps td242lp_port_ops = {
    .attach = td242lp_attach,
    .detach = td242lp_detach,
    .child_detach = td242lp_child_detach,
    .complete = td242lp_usb_complete,
};

static USBBusOps td242lp_bus_ops;

static void td242lp_log_unimp(CDJ400TD242LPState *s, bool is_write, hwaddr off,
                              uint64_t val, unsigned size)
{
    if (s->unimp_logs >= 64) {
        return;
    }
    s->unimp_logs++;
    if (is_write) {
        qemu_log_mask(LOG_UNIMP,
                      "cdj400.td242lp: write +0x%04" HWADDR_PRIx
                      " size=%u val=0x%" PRIx64 "\n",
                      off, size, val);
    } else {
        qemu_log_mask(LOG_UNIMP,
                      "cdj400.td242lp: read  +0x%04" HWADDR_PRIx " size=%u\n",
                      off, size);
    }
}

static uint16_t *td242lp_words(CDJ400TD242LPState *s, hwaddr off,
                               unsigned size)
{
    if (off + size <= TD242LP_REG_WORDS * 2) {
        return &s->regs[off >> 1];
    }
    if (off >= TD242LP_DESC_BASE &&
        off + size <= TD242LP_DESC_BASE + TD242LP_DESC_SIZE) {
        return &s->desc[(off - TD242LP_DESC_BASE) >> 1];
    }
    if (off >= TD242LP_DATA_BASE &&
        off + size <= TD242LP_DATA_BASE + TD242LP_DATA_SIZE) {
        return &s->data[(off - TD242LP_DATA_BASE) >> 1];
    }
    return NULL;
}

static uint64_t td242lp_read(void *opaque, hwaddr off, unsigned size)
{
    CDJ400TD242LPState *s = opaque;
    uint16_t *words = td242lp_words(s, off, size);
    uint16_t w;

    s->reads++;
    if (off == TD242LP_REG_PORT_2 || off == TD242LP_REG_PORT_2 + 1) {
        s->f8_reads++;
    } else if (!words) {
        td242lp_log_unimp(s, false, off, 0, size);
    }

    if (!words) {
        return 0;
    }

    w = words[0];
    if ((off & ~1) == TD242LP_REG_FRAME_NUMBER &&
        (td242lp_reg(s, TD242LP_REG_HOST_CONTROL) & 0x0c) == 8) {
        w = qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL);
    }
    switch (size) {
    case 1:
        return (off & 1) ? (w & 0xff) : ((w >> 8) & 0xff);
    case 2:
        return w;
    case 4:
        return ((uint32_t)w << 16) | words[1];
    default:
        return 0;
    }
}

static void td242lp_write_word(CDJ400TD242LPState *s, hwaddr off,
                               uint16_t *word, uint16_t val, uint16_t mask)
{
    uint32_t shift = (off & 2) * 8;
    unsigned reg = off & ~3;
    uint32_t cmd = (uint32_t)(val & mask) << shift;
    uint32_t old;

    if (off >= TD242LP_DESC_BASE) {
        *word = (*word & ~mask) | (val & mask);
        return;
    }
    old = td242lp_reg(s, reg);
    switch (reg) {
    case TD242LP_REG_REVISION:
        return;
    case TD242LP_REG_RESET:
        if (cmd & 0x07) {
            td242lp_cancel_packet(s);
            memset(&s->regs[TD242LP_REG_HOST_CONTROL >> 1], 0,
                   (TD242LP_REG_PORT_2 + 4 - TD242LP_REG_HOST_CONTROL));
            td242lp_set(s, TD242LP_REG_HUB_DESCRIPTOR, 2);
            s->use_y = 0;
            td242lp_host_irq(s);
        }
        return;
    case TD242LP_REG_PORT_1:
    case TD242LP_REG_PORT_2:
        td242lp_port_write(s, reg, cmd);
        return;
    case TD242LP_REG_CORE_STATUS:
    case TD242LP_REG_HOST_STATUS:
    case TD242LP_REG_X_STATUS:
    case TD242LP_REG_Y_STATUS:
    case TD242LP_REG_ETD_DONE:
    case 0x002c: /* HNP interrupt status */
        td242lp_set(s, reg, old & ~cmd);
        break;
    case TD242LP_REG_X_FILL:
    case TD242LP_REG_Y_FILL:
        td242lp_set(s, reg, old ^ cmd);
        break;
    case TD242LP_REG_ETD_ENABLE:
        /* Firmware stops a live ETD by writing the same enable bit again. */
        if (s->pending && (old & cmd & (1u << s->active_etd))) {
            td242lp_cancel_packet(s);
        }
        s->use_y &= ~(cmd & ~old);
        td242lp_set(s, reg, old ^ cmd);
        break;
    case TD242LP_REG_HUB_DESCRIPTOR:
        mask &= ~(shift == 0 ? 0x00ff : 0);
        *word = (*word & ~mask) | (val & mask);
        break;
    default:
        *word = (*word & ~mask) | (val & mask);
        break;
    }
    td242lp_host_irq(s);
}

static void td242lp_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    CDJ400TD242LPState *s = opaque;
    uint16_t *words = td242lp_words(s, off, size);

    s->writes++;
    if (!words) {
        td242lp_log_unimp(s, true, off, val, size);
    }

    if (!words) {
        return;
    }

    switch (size) {
    case 1:
        if (off & 1) {
            td242lp_write_word(s, off & ~1, words, val, 0x00ff);
        } else {
            td242lp_write_word(s, off, words, val << 8, 0xff00);
        }
        break;
    case 2:
        td242lp_write_word(s, off, words, val, 0xffff);
        break;
    case 4:
        td242lp_write_word(s, off, words, val >> 16, 0xffff);
        td242lp_write_word(s, off + 2, words + 1, val, 0xffff);
        break;
    default:
        break;
    }
}

static const MemoryRegionOps td242lp_ops = {
    .read = td242lp_read,
    .write = td242lp_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
};

static void cdj400_td242lp_reset(DeviceState *dev)
{
    CDJ400TD242LPState *s = CDJ400_TD242LP(dev);

    td242lp_cancel_packet(s);
    memset(s->regs, 0, sizeof(s->regs));
    memset(s->desc, 0, sizeof(s->desc));
    memset(s->data, 0, sizeof(s->data));
    s->regs[TD242LP_REG_REVISION >> 1] = 1;
    td242lp_set(s, TD242LP_REG_HUB_DESCRIPTOR, 2);
    s->use_y = 0;
    s->reads = 0;
    s->writes = 0;
    s->f8_reads = 0;
    s->unimp_logs = 0;
    s->host_packets = 0;
    s->host_completions = 0;
    td242lp_update_irq(s, false);
    timer_mod_ns(s->poll_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) +
                 TD242LP_HOST_POLL_NS);
}

static void cdj400_td242lp_realize(DeviceState *dev, Error **errp)
{
    CDJ400TD242LPState *s = CDJ400_TD242LP(dev);

    memory_region_init_io(&s->iomem, OBJECT(s), &td242lp_ops, s,
                          "cdj400.td242lp", CDJ400_TD242LP_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
    qdev_init_gpio_out(dev, &s->irq, 1);
    usb_bus_new(&s->bus, sizeof(s->bus), &td242lp_bus_ops, dev);
    usb_register_port(&s->bus, &s->port, s, 0, &td242lp_port_ops,
                      USB_SPEED_MASK_FULL | USB_SPEED_MASK_LOW);
    usb_packet_init(&s->packet);
    s->poll_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, td242lp_poll, s);
}

static void cdj400_td242lp_unrealize(DeviceState *dev)
{
    CDJ400TD242LPState *s = CDJ400_TD242LP(dev);

    timer_free(s->poll_timer);
    td242lp_cancel_packet(s);
    usb_packet_cleanup(&s->packet);
    usb_unregister_port(&s->bus, &s->port);
    usb_bus_release(&s->bus);
}

static void cdj400_td242lp_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = cdj400_td242lp_realize;
    dc->unrealize = cdj400_td242lp_unrealize;
    device_class_set_legacy_reset(dc, cdj400_td242lp_reset);
}

static const TypeInfo cdj400_td242lp_info = {
    .name = TYPE_CDJ400_TD242LP,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(CDJ400TD242LPState),
    .class_init = cdj400_td242lp_class_init,
};

static void cdj400_td242lp_register_types(void)
{
    type_register_static(&cdj400_td242lp_info);
}

type_init(cdj400_td242lp_register_types)

DeviceState *cdj400_td242lp_init(MemoryRegion *sysmem, DeviceState *mcf5249_soc)
{
    DeviceState *dev = qdev_new(TYPE_CDJ400_TD242LP);
    CDJ400TD242LPState *s = CDJ400_TD242LP(dev);
    SysBusDevice *sbd = SYS_BUS_DEVICE(dev);

    s->soc = mcf5249_soc;
    sysbus_realize_and_unref(sbd, &error_fatal);
    memory_region_add_subregion(sysmem, CDJ400_TD242LP_BASE,
                                sysbus_mmio_get_region(sbd, 0));
    return dev;
}

void cdj400_td242lp_dump_stats(DeviceState *dev)
{
    CDJ400TD242LPState *s = CDJ400_TD242LP(dev);
    fprintf(stderr,
            "cdj400.td242lp: reads=%" PRIu64 " writes=%" PRIu64
            " f8_reads=%" PRIu64 " host_packets=%" PRIu64
            " host_completions=%" PRIu64 " port2=0x%08" PRIx32
            " unimp_logs=%u\n",
            s->reads, s->writes, s->f8_reads, s->host_packets,
            s->host_completions, td242lp_reg(s, TD242LP_REG_PORT_2),
            s->unimp_logs);
}
