/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * A serial NOR flash on an RSPI, with the command set the XDJ-XZ mixer's
 * flash task uses (0x1C019BBC JEDEC ID, 0x1C019BEE fast read, 0x1C019C1C
 * sector erase, 0x1C019C9C page program, 0x1C019B9E status):
 *
 *   0x9F read ID     0x05 read status   0x06/0x04 write enable/disable
 *   0x03 read        0x0B fast read (one dummy byte after the address)
 *   0x02 page program (within the 256-byte page)
 *   0x20/0x52/0xD8 erase 4/32/64 KB    0x60/0xC7 chip erase
 *
 * Programs and erases finish at once, so BUSY never reads set. They change
 * the buffer the board gave, which is the board's copy of the image.
 */
#include "sh7269.h"

typedef struct {
    uint8_t *data;
    uint32_t size;
    uint8_t jedec[3];
    uint8_t cmd;
    unsigned pos;                   /* bytes of the command seen so far */
    uint32_t addr;
    uint8_t status;                 /* bit 1 WEL */
} SpiFlash;

#define FLASH_WEL   0x02

static void flash_erase(SpiFlash *f, uint32_t size)
{
    uint32_t a = f->addr & ~(size - 1) & (f->size - 1);

    if (f->status & FLASH_WEL) {
        memset(f->data + a, 0xff, MIN(size, f->size - a));
    }
    f->status &= ~FLASH_WEL;
}

static void flash_select(void *opaque, bool on)
{
    SpiFlash *f = opaque;

    if (!on) {
        switch (f->cmd) {
        case 0x20: flash_erase(f, 4 * KiB); break;
        case 0x52: flash_erase(f, 32 * KiB); break;
        case 0xD8: flash_erase(f, 64 * KiB); break;
        case 0x60:
        case 0xC7: f->addr = 0; flash_erase(f, f->size); break;
        case 0x02: f->status &= ~FLASH_WEL; break;
        }
    }
    f->pos = 0;
    f->cmd = 0;
}

static uint8_t flash_xfer(void *opaque, uint8_t mosi)
{
    SpiFlash *f = opaque;
    unsigned pos = f->pos++;

    if (pos == 0) {
        f->cmd = mosi;
        f->addr = 0;
        switch (mosi) {
        case 0x06: f->status |= FLASH_WEL; break;
        case 0x04: f->status &= ~FLASH_WEL; break;
        }
        return 0xff;
    }
    switch (f->cmd) {
    case 0x9F:
        return pos <= 3 ? f->jedec[pos - 1] : 0;
    case 0x05:
        return f->status;
    case 0x03:
    case 0x0B:
    case 0x02:
    case 0x20:
    case 0x52:
    case 0xD8:
        if (pos <= 3) {
            f->addr = f->addr << 8 | mosi;
            return 0xff;
        }
        if (f->cmd == 0x0B && pos == 4) {
            return 0xff;                /* the dummy byte */
        }
        if (f->cmd == 0x02) {
            uint32_t a = (f->addr & ~0xffu) | ((f->addr + pos - 4) & 0xff);

            if (f->status & FLASH_WEL) {
                f->data[a & (f->size - 1)] &= mosi;
            }
            return 0xff;
        }
        if (f->cmd == 0x03 || f->cmd == 0x0B) {
            return f->data[f->addr++ & (f->size - 1)];
        }
        return 0xff;
    default:
        return 0xff;
    }
}

void sh7269_spiflash_attach(Sh7269Rspi *rspi, uint8_t *data, uint32_t size,
                            const uint8_t jedec[3])
{
    SpiFlash *f = g_new0(SpiFlash, 1);
    Sh7269SpiSlave slave = { flash_select, flash_xfer, f };

    f->data = data;
    f->size = size;
    memcpy(f->jedec, jedec, 3);
    sh7269_rspi_attach(rspi, &slave);
}
