/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The UHPI's address registers as a host drives them (soc_uhpi.c): one HPIA
 * for reads and writes until HPIC.DUALHPIA is set, then HPIAR and HPIAW each
 * on its own, as the C674x technical reference manual has it (SPRUH91,
 * 21.2.6.1). A host that writes a program and then reads it back to compare
 * sets both to the start and needs them apart.
 */
#include "../soc_uhpi.h"

#include <string.h>

enum { HPIC, HPIA, HPID_INC, HPID };
enum { DUAL = 1 << 9, SEL_READ = 1 << 11 };

static uint32_t mem[64], wrote[64];
static unsigned nwrote, nread, failed;
static uint32_t read_at[64];

static uint32_t on_read(void *opaque, uint32_t addr)
{
    read_at[nread++ % 64] = addr;
    return mem[addr / 4 % 64];
}

static void on_write(void *opaque, uint32_t addr, uint32_t val)
{
    wrote[nwrote++ % 64] = addr;
    mem[addr / 4 % 64] = val;
}

static void on_level(void *opaque, int level)
{
}

/* A 32-bit access with HWOB clear: the high half first. */
static void word(uhpi *h, unsigned hcntl, int read, uint32_t v)
{
    const uint8_t rec[8] = {
        read << 7 | hcntl << 5, v >> 16, v >> 24, 1,
        read << 7 | hcntl << 5 | 1 << 4, v, v >> 8, 2,
    };

    uhpi_feed(h, rec, sizeof(rec));
}

static void check(const char *what, uint32_t got, uint32_t want)
{
    if (got != want) {
        printf("FAIL %s: got %08x, want %08x\n", what, got, want);
        failed = 1;
    }
}

int main(void)
{
    static const uhpi_ops ops = { .read = on_read, .write = on_write,
                                  .dspint = on_level, .reset = on_level };
    uhpi *h = uhpi_new(&ops, NULL, -1, NULL);

    uhpi_feed(h, (const uint8_t *)"HPI1", 4);

    /* one HPIA: a write moves the address the next read uses */
    word(h, HPIC, 0, 0);
    word(h, HPIA, 0, 0x40);
    word(h, HPID_INC, 0, 0x11111111);
    word(h, HPID_INC, 1, 0);
    check("single: write", wrote[0], 0x40);
    check("single: read after it", read_at[0], 0x44);
    check("single: HPIAR", uhpi_dsp_read(h, UHPI_HPIAR), 0x48);
    check("single: HPIAW", uhpi_dsp_read(h, UHPI_HPIAW), 0x48);

    /* two: both at 0x80, two words written, then the same two read */
    word(h, HPIC, 0, (DUAL | SEL_READ) * 0x10001u);
    word(h, HPIA, 0, 0x80);
    word(h, HPIC, 0, DUAL * 0x10001u);
    word(h, HPIA, 0, 0x80);
    nread = nwrote = 0;
    word(h, HPID_INC, 0, 0x22222222);
    word(h, HPID_INC, 0, 0x33333333);
    word(h, HPID_INC, 1, 0);
    word(h, HPID_INC, 1, 0);
    check("dual: second write", wrote[1], 0x84);
    check("dual: first read", read_at[0], 0x80);
    check("dual: second read", read_at[1], 0x84);
    /* without autoincrement neither moves */
    word(h, HPID, 1, 0);
    word(h, HPID, 1, 0);
    check("dual: fixed read", read_at[3], 0x88);
    check("dual: HPIAR", uhpi_dsp_read(h, UHPI_HPIAR), 0x88);
    check("dual: HPIAW", uhpi_dsp_read(h, UHPI_HPIAW), 0x88);
    uhpi_close(h);
    if (!failed)
        printf("PASS: the UHPI's one address register and its two\n");
    return failed;
}
