/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * i.MX RT10xx FlexSPI registers with the IP command path onto a serial NOR
 * flash, whose array is the XIP window's RAM: a command's LUT sequence is
 * read for its opcode, and the usual NOR command set acts on that RAM (reads,
 * page program as an AND, 4 KB/32 KB/64 KB and chip erase, status, ID).
 * Changes stay in memory: the user's image file is never written.
 *
 * The IP FIFOs are modelled as the SDK drives them: TFDR is filled one
 * watermark at a time and pushed by writing IPTXWE, RFDR is read one
 * watermark at a time and popped by writing IPRXWA.
 */
#include "qemu/osdep.h"
#include "qemu/log.h"
#include "qemu/units.h"
#include "imxrt.h"

enum {
    MCR0 = 0x000, INTR = 0x014, LUTKEY = 0x018, LUTCR = 0x01C,
    IPCR0 = 0x0A0, IPCR1 = 0x0A4, IPCMD = 0x0B0, IPRXFCR = 0x0B8,
    IPTXFCR = 0x0BC, STS0 = 0x0E0, IPRXFSTS = 0x0F0, IPTXFSTS = 0x0F4,
    RFDR = 0x100, TFDR = 0x180, LUT = 0x200,
};

#define INTR_IPCMDDONE (1u << 0)
#define INTR_IPRXWA    (1u << 5)
#define INTR_IPTXWE    (1u << 6)
#define MCR0_SWRESET   (1u << 0)
#define OP_CMD_SDR     0x01
#define OP_CMD_DDR     0x21

typedef struct ImxrtFlexspi {
    MemoryRegion mr;
    MemoryRegion *xip;
    uint8_t *flash;
    uint32_t size;
    uint32_t regs[0x400 / 4];
    uint32_t intr;
    uint8_t cmd;                /* the NOR opcode of the running command */
    uint32_t addr, len;
    uint8_t *rx;                /* read data, and how far it has been read */
    uint32_t rx_len, rx_pos;
    uint8_t *tx;                /* program data collected so far */
    uint32_t tx_len;
    bool programming;
    uint8_t status;
} ImxrtFlexspi;

static uint32_t watermark(ImxrtFlexspi *f, hwaddr fcr)
{
    return ((f->regs[fcr / 4] >> 2 & 0x3F) + 1) * 8;
}

static void flash_changed(ImxrtFlexspi *f, uint32_t at, uint32_t n)
{
    memory_region_set_dirty(f->xip, at, n);
}

static void erase(ImxrtFlexspi *f, uint32_t unit)
{
    uint32_t at = f->addr & ~(unit - 1);

    if (at < f->size) {
        memset(f->flash + at, 0xFF, MIN(unit, f->size - at));
        flash_changed(f, at, MIN(unit, f->size - at));
    }
}

static void program(ImxrtFlexspi *f)
{
    for (uint32_t i = 0; i < f->tx_len && f->addr + i < f->size; i++)
        f->flash[f->addr + i] &= f->tx[i];
    flash_changed(f, f->addr, MIN(f->tx_len, f->size - MIN(f->addr, f->size)));
    f->programming = false;
    f->intr |= INTR_IPCMDDONE;
}

static void start_command(ImxrtFlexspi *f)
{
    uint32_t ipcr1 = f->regs[IPCR1 / 4];
    unsigned seq = ipcr1 >> 16 & 0xF;
    uint32_t insn = f->regs[(LUT + seq * 16) / 4];

    f->addr = f->regs[IPCR0 / 4] % f->size;
    f->len = ipcr1 & 0xFFFF;
    f->programming = false;
    f->cmd = (insn >> 10 & 0x3F) == OP_CMD_SDR ||
             (insn >> 10 & 0x3F) == OP_CMD_DDR ? insn & 0xFF : 0;
    g_free(f->rx);
    f->rx = g_malloc0(MAX(f->len, 8) + 128);
    f->rx_len = f->len;
    f->rx_pos = 0;
    f->tx_len = 0;
    g_free(f->tx);
    f->tx = g_malloc(MAX(f->len, 1) + 128);

    switch (f->cmd) {
    case 0x03: case 0x0B: case 0x0C: case 0x13: case 0x3B: case 0x3C:
    case 0x6B: case 0x6C: case 0xBB: case 0xBC: case 0xEB: case 0xEC:
    case 0xED: case 0xEE:
        for (uint32_t i = 0; i < f->len; i++)
            f->rx[i] = f->flash[(f->addr + i) % f->size];
        break;
    case 0x05: case 0x35: case 0x15: case 0x70:
        /* Never busy; WEL as the last WREN or WRDI left it. */
        memset(f->rx, f->status, f->len);
        break;
    case 0x9F:
        f->rx[0] = 0xEF;                    /* a Winbond W25Q128 */
        f->rx[1] = 0x40;
        f->rx[2] = 0x18;
        break;
    case 0x06: f->status |= 2; break;
    case 0x04: f->status &= ~2; break;
    case 0x20: case 0x21: erase(f, 4 * KiB); break;
    case 0x52: case 0x5C: erase(f, 32 * KiB); break;
    case 0xD8: case 0xDC: erase(f, 64 * KiB); break;
    case 0x60: case 0xC7: erase(f, f->size); break;
    case 0x02: case 0x12: case 0x32: case 0x34: case 0x38: case 0x3E:
        if (f->len) {
            f->programming = true;          /* done when the data is in */
            return;
        }
        break;
    case 0:
        qemu_log_mask(LOG_UNIMP, "imxrt.flexspi: LUT sequence %u starts "
                      "without a command\n", seq);
        break;
    }
    f->intr |= INTR_IPCMDDONE;
}

static uint64_t flexspi_read(void *opaque, hwaddr off, unsigned size)
{
    ImxrtFlexspi *f = opaque;
    uint32_t left = f->rx_len - MIN(f->rx_pos, f->rx_len);

    if (off >= RFDR && off < TFDR) {
        uint32_t v;

        memcpy(&v, f->rx + MIN(f->rx_pos + (off - RFDR), f->rx_len), 4);
        return le32_to_cpu(v);
    }
    switch (off) {
    case MCR0:
        return f->regs[off / 4] & ~MCR0_SWRESET;
    case INTR:
        return f->intr | INTR_IPTXWE | (left ? INTR_IPRXWA : 0);
    case STS0:
        return 3;                           /* SEQIDLE, ARBIDLE */
    case IPRXFSTS:
        return DIV_ROUND_UP(MIN(left, 128), 8);
    case IPTXFSTS:
        return 0;
    }
    return f->regs[off / 4];
}

static void flexspi_write(void *opaque, hwaddr off, uint64_t val,
                          unsigned size)
{
    ImxrtFlexspi *f = opaque;

    if (off >= TFDR && off < LUT) {
        uint32_t at = f->tx_len + (off - TFDR);

        if (f->programming && at + 4 <= f->len + 128) {
            uint32_t v = cpu_to_le32(val);

            memcpy(f->tx + at, &v, 4);
        }
        return;
    }
    if (off >= LUT && off < LUT + 0x100) {
        f->regs[off / 4] = val;
        return;
    }
    switch (off) {
    case INTR:
        f->intr &= ~(val & ~(INTR_IPTXWE | INTR_IPRXWA));
        if ((val & INTR_IPTXWE) && f->programming) {
            f->tx_len += watermark(f, IPTXFCR);
            if (f->tx_len >= f->len) {
                f->tx_len = f->len;
                program(f);
            }
        }
        if (val & INTR_IPRXWA)
            f->rx_pos += watermark(f, IPRXFCR);
        return;
    case IPCMD:
        if (val & 1)
            start_command(f);
        return;
    case IPRXFCR:
        if (val & 1)
            f->rx_pos = f->rx_len;
        f->regs[off / 4] = val & ~1u;
        return;
    case IPTXFCR:
        f->regs[off / 4] = val & ~1u;
        return;
    }
    f->regs[off / 4] = val;
}

static const MemoryRegionOps flexspi_ops = {
    .read = flexspi_read,
    .write = flexspi_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid.min_access_size = 4,
    .valid.max_access_size = 4,
};

void imxrt_flexspi_new(MemoryRegion *parent, hwaddr base, MemoryRegion *xip)
{
    ImxrtFlexspi *f = g_new0(ImxrtFlexspi, 1);

    f->xip = xip;
    f->flash = memory_region_get_ram_ptr(xip);
    f->size = memory_region_size(xip);
    memory_region_init_io(&f->mr, NULL, &flexspi_ops, f, "imxrt.flexspi",
                          0x400);
    memory_region_add_subregion(parent, base, &f->mr);
}
