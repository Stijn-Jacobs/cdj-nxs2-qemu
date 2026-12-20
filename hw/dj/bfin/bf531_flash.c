/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "bf531_priv.h"
#include <stdlib.h>
#include <string.h>

/* ---- the flash ---------------------------------------------------------- */

/*
 * 2 MiB, x16, AMD/JEDEC command set (CFI cmdset 0x0002), top boot: 31
 * sectors of 64 KiB, then 8 of 8 KiB (see FL_BOOT). Written from the
 * command-set description, not from any other simulator. The ID pair is
 * FL_ID_MAN/FL_ID_DEV below; drivers that care read the CFI table instead.
 *
 * Reads: in read-array mode the core reads the flash array directly (a ROM
 * bank); in every other mode (autoselect, CFI query, a program or erase in
 * flight) the bank is unmapped and every read, data or instruction, goes
 * through the bus to fl_read16.
 */
enum { FL_ARRAY, FL_AUTO, FL_CFI, FL_BUSY };
enum { FLOP_PROGRAM, FLOP_SECTOR, FLOP_CHIP };
#define FL_SECTOR     0x10000u
#define FL_ID_MAN   0x0089   /* as the CFI model the stock GUI is known to update against reports */
#define FL_ID_DEV   0x00AD


void fl_sync(bf531 *s)
{
    bool want = s->fl_mode == FL_ARRAY;

    if (want && !s->fl_mapped) {
        bfin_map_rom(s->core, ASYNC_BASE, FLASH_SIZE, s->flash);
    } else if (!want && s->fl_mapped) {
        bfin_unmap_rom(s->core, ASYNC_BASE);
    }
    s->fl_mapped = want;
}

static uint16_t fl_cfi(unsigned w)
{
    static const uint8_t t[0x50] = {
        [0x10] = 'Q', 'R', 'Y', 0x02, 0x00, 0x40, 0x00, 0x00, 0x00,
        [0x1B] = 0x27, 0x36, 0x00, 0x00, 0x04, 0x00, 0x0A, 0x0F, 0x05, 0x00,
                 0x04, 0x04,
        [0x27] = 0x15, 0x01, 0x00, 0x00, 0x00, 0x02,   /* 2^21, x16, 2 regions */
        [0x2D] = 0x1E, 0x00, 0x00, 0x01,               /* 31 x 64 KiB */
                 0x07, 0x00, 0x20, 0x00,               /* then 8 x 8 KiB (top boot) */
        [0x40] = 'P', 'R', 'I', '1', '3',
        [0x4F] = 0x03,                                 /* top boot */
    };

    return w < sizeof(t) ? t[w] : 0;
}

static void fl_finish(bf531 *s)
{
    s->fl_mode = FL_ARRAY;
    fl_sync(s);
}

/* RY/BY#: busy ends by the modelled time when nothing polls the status bits. */
uint32_t fl_ready(bf531 *s)
{
    if (s->fl_mode == FL_BUSY && bfin_cycles(s->core) >= s->fl_until) {
        fl_finish(s);
    }
    return s->fl_mode != FL_BUSY;
}

/* CDJ_BF531_FLASH_LOG=1: every command write and how each operation ended. */
static int fl_log = -1;

static bool fl_logging(void)
{
    if (fl_log < 0) {
        fl_log = getenv("CDJ_BF531_FLASH_LOG") != NULL;
    }
    return fl_log;
}

static uint16_t fl_read16(bf531 *s, uint32_t addr)
{
    uint32_t off = (addr - ASYNC_BASE) & ~1u;
    unsigned w = (off >> 1) & 0xFF;
    uint16_t v;

    if (s->fl_mode == FL_BUSY) {
        s->fl_reads++;
        /* Busy ends by status reads or by model time, whichever comes
         * first, so polling that never advances the core clock still ends. */
        if (s->fl_reads > s->fl_op * 32u + 4 ||
            bfin_cycles(s->core) >= s->fl_until) {
            if (fl_logging()) {
                flog(s, "flash op %d done after %u status reads, pc 0x%08x",
                     s->fl_op, s->fl_reads, bfin_get_pc(s->core));
            }
            fl_finish(s);
        } else {
            s->fl_toggle ^= 0x40;
            v = s->fl_toggle;
            if (s->fl_op == FLOP_PROGRAM) {
                v |= ~s->fl_data & 0x80;                /* DQ7 is data# */
            } else {
                v |= 0x08 | (s->fl_toggle >> 4 & 0x04); /* DQ3, DQ2 toggles */
            }
            return v;
        }
    }
    switch (s->fl_mode) {
    case FL_AUTO:
        return w == 0 ? FL_ID_MAN : w == 1 ? FL_ID_DEV : 0;
    case FL_CFI:
        return fl_cfi(w) ;
    default:
        memcpy(&v, s->flash + off, 2);
        return v;
    }
}

uint32_t fl_read(bf531 *s, uint32_t addr, unsigned size)
{
    uint32_t v;

    if (size == 4) {
        v = fl_read16(s, addr);
        return v | (uint32_t)fl_read16(s, addr + 2) << 16;
    }
    v = fl_read16(s, addr);
    return size == 1 ? (v >> (8 * (addr & 1))) & 0xFF : v;
}

static void fl_busy(bf531 *s, int op, uint16_t data)
{
    static const uint64_t cycles[] = { 2000, 400000, 8000000 };

    s->fl_mode = FL_BUSY;
    s->fl_op = op;
    s->fl_data = data;
    s->fl_reads = 0;
    s->fl_toggle = 0;
    s->fl_until = bfin_cycles(s->core) + cycles[op];
    fl_sync(s);
}

/* Top-boot geometry: 31 x 64 KiB, then 8 x 8 KiB boot sectors from 0x1F0000.
 * The GUI keeps its journal in the 8 KiB sector at 0x1FC000 and erases the
 * one at 0x1FA000 on its own; a uniform 64 KiB top sector wiped them all. */
#define FL_BOOT       0x1F0000u
#define FL_BOOT_SEC   0x2000u

static void fl_erase(bf531 *s, uint32_t off)
{
    uint32_t len = off >= FL_BOOT ? FL_BOOT_SEC : FL_SECTOR;

    off &= ~(len - 1);
    memset(s->flash + off, 0xFF, len);
    flog(s, "flash erase 0x%08x +0x%x", ASYNC_BASE + off, len);
    s->fl_sectors++;
}

static void fl_write16(bf531 *s, uint32_t addr, uint16_t val)
{
    uint32_t off = (addr - ASYNC_BASE) & ~1u;
    unsigned w = (off >> 1) & 0x7FF, v = val & 0xFF;

    if (fl_logging()) {
        flog(s, "flash w 0x%08x = 0x%04x (cycle %u, mode %d, pc 0x%08x)",
             addr, val, s->fl_cyc, s->fl_mode, bfin_get_pc(s->core));
    }

    if (s->fl_mode == FL_BUSY) {
        fl_read16(s, addr);     /* busy ends by time as well as reads */
        if (s->fl_mode == FL_BUSY) {
            return;             /* writes during a program or erase are ignored */
        }
    }
    if (s->fl_cyc == 6) {       /* the program cycle: the AND of old and new */
        uint16_t old;

        memcpy(&old, s->flash + off, 2);
        old &= val;
        memcpy(s->flash + off, &old, 2);
        s->fl_words++;
        s->fl_cyc = 0;
        fl_busy(s, FLOP_PROGRAM, old);
        return;
    }
    if (v == 0xF0) {
        s->fl_cyc = 0;
        fl_finish(s);
        return;
    }
    if (v == 0x98 && w == 0x55 && s->fl_cyc == 0) {
        s->fl_mode = FL_CFI;
        fl_sync(s);
        return;
    }
    switch (s->fl_cyc) {
    case 0: case 3:
        s->fl_cyc = w == 0x555 && v == 0xAA ? s->fl_cyc + 1 : 0;
        break;
    case 1: case 4:
        s->fl_cyc = w == 0x2AA && v == 0x55 ? s->fl_cyc + 1 : 0;
        break;
    case 2:
        s->fl_cyc = 0;
        if (w == 0x555 && v == 0x90) {
            s->fl_mode = FL_AUTO;
            fl_sync(s);
        } else if (w == 0x555 && v == 0xA0) {
            s->fl_cyc = 6;
        } else if (w == 0x555 && v == 0x80) {
            s->fl_cyc = 3;
        }
        break;
    case 5:
        s->fl_cyc = 0;
        if (v == 0x30) {
            fl_erase(s, off);
            fl_busy(s, FLOP_SECTOR, 0);
        } else if (w == 0x555 && v == 0x10) {
            for (uint32_t o = 0; o < FLASH_SIZE;
                 o += o >= FL_BOOT ? FL_BOOT_SEC : FL_SECTOR) {
                fl_erase(s, o);
            }
            fl_busy(s, FLOP_CHIP, 0);
        }
        break;
    default:
        s->fl_cyc = 0;
    }
}

void fl_write(bf531 *s, uint32_t addr, uint32_t val, unsigned size)
{
    if (size == 4) {
        fl_write16(s, addr, val);
        fl_write16(s, addr + 2, val >> 16);
    } else if (size == 2) {
        fl_write16(s, addr, val);
    } else {
        flog(s, "flash byte write 0x%08x = 0x%x ignored (x16 part)", addr, val);
    }
}

int bf531_flash_load(bf531 *s, const uint8_t *img, size_t len)
{
    if (len != FLASH_SIZE) {
        return -1;
    }
    memcpy(s->flash, img, len);
    return 0;
}

int bf531_flash_save(const bf531 *s, const char *path)
{
    FILE *f = fopen(path, "wb");
    int ok = f && fwrite(s->flash, 1, FLASH_SIZE, f) == FLASH_SIZE;

    if (f && fclose(f)) {
        ok = 0;
    }
    return ok ? 0 : -1;
}

void bf531_flash_report(bf531 *s)
{
    flog(s, "flash %u words programmed, %u sectors erased", s->fl_words, s->fl_sectors);
}
