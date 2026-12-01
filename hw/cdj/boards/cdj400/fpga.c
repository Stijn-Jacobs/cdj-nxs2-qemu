/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Pioneer CDJ-400 CS1 Xilinx XC3S50 FPGA (IC106) at 0xC0000000.
 *
 * Bridges the Panel MCU (IC1100 PEG482A8) SPI link:
 *   +0x0000  Panel FIFO control: 0x0004 resets RX FIFO, 0x0002 resets TX FIFO
 *   +0x0008  Panel TX FIFO (16-bit writes, 57 words = 114 bytes per frame)
 *   +0x000A  Panel RX FIFO (16-bit reads, 10 words at boot / 12 words runtime)
 *   +0x001C  Free-running / counter register
 *   +0x001E  FPGA version register (0x0100 = v1.00)
 */
#include "fpga.h"
#include "qapi/error.h"
#include "qemu/log.h"
#include "qemu/timer.h"

#define FPGA_RX_WORDS   12
#define FPGA_TX_WORDS   57

struct CDJ400FPGAState {
    SysBusDevice parent_obj;
    MemoryRegion iomem;

    uint16_t ctrl;
    uint16_t rx_buf[FPGA_RX_WORDS];
    unsigned rx_idx;
    uint64_t rx_frames;

    uint16_t tx_buf[64];
    uint16_t last_tx[FPGA_TX_WORDS];
    unsigned tx_idx;
    uint64_t tx_frames;

    uint16_t regs[32];
    uint16_t tick_counter;
    uint32_t unimp_logs;
};

static uint8_t panel_checksum(const uint8_t *buf, int len)
{
    uint16_t sum = 0;
    for (int i = 0; i < len; i++) {
        sum += buf[i];
        if (sum & 0xff00) {
            sum = (sum & 0xff) + 1;
        }
    }
    return sum & 0xff;
}

static void fpga_build_rx_packet(CDJ400FPGAState *s)
{
    uint8_t pkt[FPGA_RX_WORDS * 2] = { 0 };

    /* Display MCU version v1.00 */
    pkt[0] = 0x01;
    pkt[1] = 0x00;

    /* Boot handshake fields checked in panel_init_5520 */
    pkt[14] = 0x04;
    pkt[15] = 0x00; /* word[7] = 0x0400 (CDJ-400) */
    pkt[16] = 0x00;
    pkt[17] = 0x08; /* word[8] = 0x0008 */
    pkt[18] = 0x20;
    pkt[19] = panel_checksum(pkt, 19);

    /* Runtime RX trailer checked in panel_rx_4a000 */
    pkt[20] = 0xf1;
    pkt[21] = 0x64;
    pkt[22] = 0x76;
    pkt[23] = 0x00;

    for (int i = 0; i < FPGA_RX_WORDS; i++) {
        s->rx_buf[i] = ((uint16_t)pkt[i * 2] << 8) | pkt[i * 2 + 1];
    }
    s->rx_idx = 0;
    s->rx_frames++;
}

static void fpga_log_tx_frame(CDJ400FPGAState *s)
{
    char ascii[128];
    int n = 0;
    uint8_t bytes[FPGA_TX_WORDS * 2];

    for (int i = 0; i < FPGA_TX_WORDS; i++) {
        bytes[i * 2] = (s->tx_buf[i] >> 8) & 0xff;
        bytes[i * 2 + 1] = s->tx_buf[i] & 0xff;
    }

    for (int i = 0; i < (int)sizeof(bytes) && n < (int)sizeof(ascii) - 1; i++) {
        uint8_t c = bytes[i];
        ascii[n++] = (c >= 0x20 && c < 0x7f) ? (char)c : '.';
    }
    ascii[n] = '\0';

    fprintf(stderr, "cdj400.fpga: tx_frame #%" PRIu64 " ascii=\"%s\"\n",
            s->tx_frames, ascii);
    fprintf(stderr, "  hex:");
    for (int i = 0; i < (int)sizeof(bytes); i++) {
        fprintf(stderr, " %02x", bytes[i]);
    }
    fprintf(stderr, "\n");
}

static uint64_t cdj400_fpga_read(void *opaque, hwaddr off, unsigned size)
{
    CDJ400FPGAState *s = opaque;

    switch (off) {
    case 0x0000:
        return s->ctrl;
    case 0x000a:
        if (s->rx_idx < FPGA_RX_WORDS) {
            return s->rx_buf[s->rx_idx++];
        }
        return 0;
    case 0x001c:
        return s->tick_counter++;
    case 0x001e:
        return 0x0100; /* FPGA v1.00 */
    default:
        if (s->unimp_logs < 64) {
            s->unimp_logs++;
            qemu_log_mask(LOG_UNIMP,
                          "cdj400.fpga: read  +0x%04" HWADDR_PRIx " size=%u\n",
                          off, size);
        }
        if (off < 0x40) {
            return s->regs[off >> 1];
        }
        return 0;
    }
}

static void cdj400_fpga_write(void *opaque, hwaddr off, uint64_t val,
                              unsigned size)
{
    CDJ400FPGAState *s = opaque;

    switch (off) {
    case 0x0000:
        s->ctrl = val & 0xffff;
        if (val & 0x0004) {
            fpga_build_rx_packet(s);
        }
        if (val & 0x0002) {
            s->tx_idx = 0;
        }
        break;
    case 0x0008:
        if (s->tx_idx < ARRAY_SIZE(s->tx_buf)) {
            s->tx_buf[s->tx_idx++] = val & 0xffff;
            if (s->tx_idx == FPGA_TX_WORDS) {
                s->tx_frames++;
                if (s->tx_frames == 1 ||
                    memcmp(s->last_tx, s->tx_buf, sizeof(s->last_tx)) != 0) {
                    memcpy(s->last_tx, s->tx_buf, sizeof(s->last_tx));
                    fpga_log_tx_frame(s);
                }
            }
        }
        break;
    default:
        if (off < 0x40) {
            s->regs[off >> 1] = val & 0xffff;
        }
        if (s->unimp_logs < 64) {
            s->unimp_logs++;
            qemu_log_mask(LOG_UNIMP,
                          "cdj400.fpga: write +0x%04" HWADDR_PRIx
                          " size=%u val=0x%" PRIx64 "\n",
                          off, size, val);
        }
        break;
    }
}

static const MemoryRegionOps cdj400_fpga_ops = {
    .read = cdj400_fpga_read,
    .write = cdj400_fpga_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid.min_access_size = 1,
    .valid.max_access_size = 4,
};

static void cdj400_fpga_reset(DeviceState *dev)
{
    CDJ400FPGAState *s = CDJ400_FPGA(dev);

    s->ctrl = 0;
    s->rx_idx = 0;
    s->rx_frames = 0;
    s->tx_idx = 0;
    s->tx_frames = 0;
    s->tick_counter = 0;
    s->unimp_logs = 0;
    memset(s->rx_buf, 0, sizeof(s->rx_buf));
    memset(s->tx_buf, 0, sizeof(s->tx_buf));
    memset(s->last_tx, 0, sizeof(s->last_tx));
    memset(s->regs, 0, sizeof(s->regs));
}

static void cdj400_fpga_realize(DeviceState *dev, Error **errp)
{
    CDJ400FPGAState *s = CDJ400_FPGA(dev);

    memory_region_init_io(&s->iomem, OBJECT(s), &cdj400_fpga_ops, s,
                          "cdj400.fpga", CDJ400_FPGA_SIZE);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->iomem);
}

static void cdj400_fpga_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);

    dc->realize = cdj400_fpga_realize;
    device_class_set_legacy_reset(dc, cdj400_fpga_reset);
}

static const TypeInfo cdj400_fpga_info = {
    .name = TYPE_CDJ400_FPGA,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(CDJ400FPGAState),
    .class_init = cdj400_fpga_class_init,
};

static void cdj400_fpga_register_types(void)
{
    type_register_static(&cdj400_fpga_info);
}

type_init(cdj400_fpga_register_types)

DeviceState *cdj400_fpga_init(MemoryRegion *sysmem)
{
    DeviceState *dev = qdev_new(TYPE_CDJ400_FPGA);
    SysBusDevice *s = SYS_BUS_DEVICE(dev);

    sysbus_realize_and_unref(s, &error_fatal);
    memory_region_add_subregion(sysmem, CDJ400_FPGA_BASE,
                                sysbus_mmio_get_region(s, 0));
    return dev;
}

void cdj400_fpga_exit_report(DeviceState *dev)
{
    CDJ400FPGAState *s = CDJ400_FPGA(dev);
    fprintf(stderr,
            "cdj400.fpga: rx_frames=%" PRIu64 " tx_frames=%" PRIu64
            " unimp_logs=%u\n",
            s->rx_frames, s->tx_frames, s->unimp_logs);
}
