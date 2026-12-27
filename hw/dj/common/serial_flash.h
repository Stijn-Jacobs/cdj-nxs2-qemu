/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * A serial NOR flash, a byte at a time: the commands the DJM-850's main program
 * uses on its two (read 03, status 05, write enable 06, page program 02, erase
 * 20 and D8). Programming and erasing take no time; the image in memory
 * changes, never the file it came from.
 */
#ifndef DJ_SERIAL_FLASH_H
#define DJ_SERIAL_FLASH_H

#include <stdint.h>
#include <string.h>

typedef struct serial_flash {
    uint8_t *image;
    uint32_t size;              /* a power of two */
    unsigned count;             /* bytes since it was selected */
    uint8_t  cmd;
    int      writable;
    uint32_t at;
} serial_flash;

static inline void serial_flash_erase(serial_flash *f, uint32_t len)
{
    memset(f->image + (f->at & (f->size - 1) & ~(len - 1)), 0xFF, len);
}

/* The select goes low (1) or high (0). An erase begins as it goes high. */
static inline void serial_flash_select(serial_flash *f, int on)
{
    if (!on && f->writable && f->count >= 4) {
        if (f->cmd == 0x20 || f->cmd == 0xD8) {
            serial_flash_erase(f, f->cmd == 0x20 ? 0x1000 : 0x10000);
        }
        f->writable = f->cmd != 0x02 && f->cmd != 0x20 && f->cmd != 0xD8;
    }
    f->count = 0;
}

/* One byte each way while it is selected. */
static inline uint8_t serial_flash_byte(serial_flash *f, uint8_t in)
{
    unsigned n = f->count++;
    uint8_t out = 0xFF;

    if (n == 0) {
        f->cmd = in;
        f->at = 0;
        if (in == 0x06 || in == 0x04) {
            f->writable = in == 0x06;
        }
        return out;
    }
    if (f->cmd == 0x05) {
        return f->writable ? 0x02 : 0x00;
    }
    if (n < 4) {
        f->at = f->at << 8 | in;
        return out;
    }
    if (f->cmd == 0x03) {
        out = f->image[f->at++ & (f->size - 1)];
    } else if (f->cmd == 0x02 && f->writable) {
        f->image[f->at & (f->size - 1)] &= in;
        f->at = (f->at & ~0xFFu) | ((f->at + 1) & 0xFF);    /* stays in its page */
    }
    return out;
}

#endif
