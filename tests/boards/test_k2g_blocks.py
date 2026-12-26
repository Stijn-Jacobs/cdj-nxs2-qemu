# SPDX-License-Identifier: GPL-2.0-or-later
"""The 66AK2G's blocks (hw/dj/k2g/k2g_*_core.h), compiled on their own and driven through their registers. The offsets,
reset values and behaviour are those of TI's reference manual SPRUHY8I, the chapter named at each test."""
import os
import shutil
import subprocess

import pytest

K2G = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "hw", "dj", "k2g")
CC = next((shutil.which(c) for c in ("cc", "gcc", "clang") if shutil.which(c)), None)
HEAD = r"""
#include <stdio.h>
#include "%s"
static int bad;
#define IS(a, b) do { \
        unsigned long long a_ = (a), b_ = (b); \
        if (a_ != b_) { \
            printf("line %%d: %%s is 0x%%llx, not 0x%%llx\n", __LINE__, #a, a_, b_); \
            bad = 1; \
        } \
    } while (0)
#line 1
"""


def run(tmp_path, header, code):
    if CC is None:
        pytest.skip("no C compiler")
    c = tmp_path / "block.c"
    c.write_text(HEAD % header + code)
    checked = [] if os.name == "nt" else ["-fsanitize=undefined"]       # MinGW has no libubsan
    subprocess.run([CC, "-std=gnu11", "-Wall", "-Werror", *checked, "-I", K2G, "-o",
                    str(tmp_path / "block"), str(c)], check=True)
    r = subprocess.run([str(tmp_path / "block")], capture_output=True, text=True, timeout=20)
    assert r.returncode == 0 and not r.stdout and not r.stderr, r.stdout + r.stderr


def test_psc_moves_a_module_when_its_domain_is_told_to_go(tmp_path):
    """5.2.2.6: next states wait in MDCTL and PDCTL for PTCMD; the DSP is module 18 in domain 8, USB 25 in 14."""
    run(tmp_path, "k2g_psc_core.h", r"""
int main(void)
{
    K2gPscCore s;

    k2g_psc_reset(&s);
    IS(k2g_psc_read(&s, 0x000), 0x44827a00);
    IS(k2g_psc_read(&s, 0x800 + 4 * 18) & 0x3f, 3);
    IS(k2g_psc_read(&s, 0x800 + 4 * 25) & 0x3f, 0);
    IS(k2g_psc_read(&s, 0x200 + 4 * 14) & 1, 0);
    IS(k2g_psc_runs(&s, 18), 1);

    k2g_psc_write(&s, 0x300 + 4 * 14, 1);
    k2g_psc_write(&s, 0xa00 + 4 * 25, 0x103);
    IS(k2g_psc_read(&s, 0x800 + 4 * 25) & 0x3f, 0);
    k2g_psc_write(&s, 0x120, 1u << 13);             /* another domain */
    IS(k2g_psc_read(&s, 0x800 + 4 * 25) & 0x3f, 0);
    k2g_psc_write(&s, 0x120, 1u << 14);
    IS(k2g_psc_read(&s, 0x128), 0);
    IS(k2g_psc_read(&s, 0x200 + 4 * 14) & 1, 1);
    IS(k2g_psc_read(&s, 0x800 + 4 * 25), 0x1f03);

    k2g_psc_write(&s, 0xa00 + 4 * 18, 0x003);       /* local reset, at once */
    IS(k2g_psc_read(&s, 0x800 + 4 * 18) & 0x100, 0);
    IS(k2g_psc_runs(&s, 18), 0);
    k2g_psc_write(&s, 0xa00 + 4 * 18, 0x103);
    IS(k2g_psc_runs(&s, 18), 1);
    return bad;
}
""")


def test_bootcfg_identifies_the_chip_and_passes_interrupts_between_cores(tmp_path):
    """5.1.4: the registers' reset values, and IPCGR and IPCAR (generation and acknowledge)."""
    run(tmp_path, "k2g_bootcfg_core.h", r"""
int main(void)
{
    static K2gBootcfgCore s = { .speed_mhz = 1000 };

    k2g_bootcfg_reset(&s);
    IS(k2g_bootcfg_read(&s, 0x000), 0x4e842901);
    IS(k2g_bootcfg_read(&s, 0x018), 0x8bb0602f);
    IS(k2g_bootcfg_read(&s, 0x040), 0x20b00000);
    IS(k2g_bootcfg_read(&s, 0x350), 0x05000000);
    IS(k2g_bootcfg_read(&s, 0x360), 0x098804c0);
    IS(k2g_bootcfg_read(&s, 0x394), 0x40);
    IS(k2g_bootcfg_read(&s, 0xc90) >> 16 & 0x800, 0);
    IS(k2g_bootcfg_read(&s, 0xc90) >> 19 & 1, 1);
    k2g_bootcfg_write(&s, 0x018, 0);
    IS(k2g_bootcfg_read(&s, 0x018), 0x8bb0602f);
    k2g_bootcfg_write(&s, 0x360, 0x1234);
    IS(k2g_bootcfg_read(&s, 0x360), 0x1234);

    IS(k2g_bootcfg_write(&s, 0x260, 0x31), 8);      /* to the ARM */
    IS(k2g_bootcfg_read(&s, 0x260), 0x30);          /* IPCG reads 0 */
    IS(k2g_bootcfg_read(&s, 0x2a0), 0x30);
    IS(k2g_bootcfg_write(&s, 0x240, 0x40), -1);     /* a source, no pulse */
    IS(k2g_bootcfg_write(&s, 0x2a0, 0x10), -1);
    IS(k2g_bootcfg_read(&s, 0x260), 0x20);
    return bad;
}
""")


def test_gpio_drives_reads_and_latches_edges_by_bank(tmp_path):
    """11.7.6: direction 1 is input; SET and CLR act on the latch and read it back; an edge interrupts its bank."""
    run(tmp_path, "k2g_gpio_core.h", r"""
int main(void)
{
    K2gGpioCore s = {0};

    k2g_gpio_reset(&s);
    IS(k2g_gpio_read(&s, 0x10), 0xffffffff);
    IS(k2g_gpio_drive(&s, 16, 1), 0);
    IS(k2g_gpio_read(&s, 0x20), 0x10000);

    k2g_gpio_write(&s, 0x10, ~(1u << 13));
    k2g_gpio_write(&s, 0x18, 1u << 13);
    IS(k2g_gpio_read(&s, 0x14), 1u << 13);
    IS(k2g_gpio_read(&s, 0x20), 0x12000);
    k2g_gpio_write(&s, 0x1c, 1u << 13);
    IS(k2g_gpio_read(&s, 0x18), 0);
    IS(k2g_gpio_read(&s, 0x20), 0x10000);

    k2g_gpio_write(&s, 0x24, 1u << 15);             /* rising only */
    IS(k2g_gpio_drive(&s, 15, 1), 0);               /* its bank is off */
    IS(k2g_gpio_read(&s, 0x34), 1u << 15);
    k2g_gpio_write(&s, 0x34, 1u << 15);
    IS(k2g_gpio_read(&s, 0x34), 0);
    k2g_gpio_write(&s, 0x08, 1);
    IS(k2g_gpio_drive(&s, 15, 0), 0);
    IS(k2g_gpio_drive(&s, 15, 1), 1);
    IS(k2g_gpio_drive(&s, 15, 1), 0);

    k2g_gpio_write(&s, 0x08, 0x1ff);                /* bank 8: GPIO 128 on */
    k2g_gpio_write(&s, 0xcc, 2);
    IS(k2g_gpio_drive(&s, 129, 1), 0);
    IS(k2g_gpio_drive(&s, 129, 0), 0x100);
    IS(k2g_gpio_read(&s, 0xd4), 2);
    k2g_gpio_reset(&s);
    IS(k2g_gpio_read(&s, 0x20), 0x18000);           /* the board still drives */
    return bad;
}
""")


def test_timer_counts_in_each_of_its_modes(tmp_path):
    """11.17: 64-bit, two 32-bit, and chained; a period of n interrupts after n clocks and then every n + 1."""
    run(tmp_path, "k2g_timer_core.h", r"""
int main(void)
{
    K2gTimerCore s;

    k2g_timer_reset(&s, 100);
    IS(k2g_timer_read(&s, 0x00), 0x4472020c);
    k2g_timer_write(&s, 0x18, 0xffffffff);          /* 64-bit, free running */
    k2g_timer_write(&s, 0x1c, 0xffffffff);
    k2g_timer_write(&s, 0x20, 0x80);
    IS(k2g_timer_sync(&s, 200), 0);                 /* still in reset */
    IS(k2g_timer_read(&s, 0x10), 0);
    k2g_timer_write(&s, 0x24, 3);
    IS(k2g_timer_sync(&s, 200 + 0x100000005ull), 0);
    IS(k2g_timer_read(&s, 0x10), 5);
    IS(k2g_timer_read(&s, 0x14), 1);

    k2g_timer_reset(&s, 0);                         /* two of 32 bits */
    k2g_timer_write(&s, 0x24, 0x0317);              /* the high one by 4 */
    k2g_timer_write(&s, 0x18, 9);
    k2g_timer_write(&s, 0x1c, 2);
    k2g_timer_write(&s, 0x44, 1);                   /* only the low one's */
    k2g_timer_write(&s, 0x20, 0x00800080);
    IS(k2g_timer_next(&s), 9);
    IS(k2g_timer_sync(&s, 8), 0);
    IS(k2g_timer_read(&s, 0x14), 2);
    IS(k2g_timer_sync(&s, 9), 1);
    IS(k2g_timer_read(&s, 0x44), 0x20003);
    k2g_timer_write(&s, 0x44, 0x3);
    IS(k2g_timer_read(&s, 0x44), 0x20001);
    IS(k2g_timer_next(&s), 10);
    IS(k2g_timer_sync(&s, 10), 0);
    IS(k2g_timer_read(&s, 0x10), 0);
    IS(k2g_timer_sync(&s, 1000019), 1);             /* a long gap: one */
    IS(k2g_timer_read(&s, 0x10), 9);

    k2g_timer_reset(&s, 0);                         /* once */
    k2g_timer_write(&s, 0x24, 5);
    k2g_timer_write(&s, 0x18, 9);
    k2g_timer_write(&s, 0x20, 0x40);
    IS(k2g_timer_sync(&s, 50), 1);
    IS(k2g_timer_read(&s, 0x10), 9);
    IS(k2g_timer_next(&s), K2G_TIMER_NEVER);
    IS(k2g_timer_sync(&s, 90), 0);

    k2g_timer_reset(&s, 0);                         /* behind a prescaler */
    k2g_timer_write(&s, 0x24, 0xf);
    k2g_timer_write(&s, 0x18, 3);
    k2g_timer_write(&s, 0x1c, 99);
    k2g_timer_write(&s, 0x20, 0x80);
    IS(k2g_timer_next(&s), 300);
    IS(k2g_timer_sync(&s, 299), 0);
    IS(k2g_timer_read(&s, 0x10), 2);
    IS(k2g_timer_read(&s, 0x14), 99);
    IS(k2g_timer_sync(&s, 300), 1);

    k2g_timer_reset(&s, 0);                         /* the reload register */
    k2g_timer_write(&s, 0x24, 5);
    k2g_timer_write(&s, 0x18, 9);
    k2g_timer_write(&s, 0x34, 19);
    k2g_timer_write(&s, 0x20, 0xc0);
    IS(k2g_timer_sync(&s, 9), 1);
    IS(k2g_timer_next(&s), 20);
    IS(k2g_timer_sync(&s, 28), 0);
    IS(k2g_timer_sync(&s, 29), 1);
    return bad;
}
""")


def test_spi_exchanges_words_and_asks_for_dma(tmp_path):
    """11.16.6: two received words are kept, the third overruns; the DMA requests need ENABLE and DMAREQEN."""
    run(tmp_path, "k2g_spi_core.h", r"""
static uint32_t last, bits_seen, cs_seen;
static uint32_t slave(void *o, uint32_t word, unsigned bits)
{
    last = word;
    bits_seen = bits;
    cs_seen = ((K2gSpiCore *)o)->cs;
    return word + 1;
}
int main(void)
{
    K2gSpiCore s = {0};

    k2g_spi_reset(&s);
    s.xfer = slave;
    s.opaque = &s;
    IS(k2g_spi_read(&s, 0x40), 0x80000000);
    IS(k2g_spi_read(&s, 0x4c), 1);
    IS(k2g_spi_read(&s, 0x1fc), 0x4a050300);
    k2g_spi_write(&s, 0x00, 1);
    k2g_spi_write(&s, 0x54, 8);                     /* format 1: 8 bits */
    k2g_spi_write(&s, 0x4c, 3);
    k2g_spi_write(&s, 0x3c, 0x01020055);
    IS(last, 0);                                    /* not enabled */
    k2g_spi_write(&s, 0x04, 0x01000003);
    k2g_spi_write(&s, 0x3c, 0x01020155);
    IS(last, 0x55);
    IS(bits_seen, 8);
    IS(cs_seen, 2);
    IS(s.cs, 3);
    IS(s.rx_req | s.tx_req, 0);
    IS(k2g_spi_read(&s, 0x10), 0x300);
    k2g_spi_write(&s, 0x3c, 0x11020066);            /* CSHOLD */
    IS(s.cs, 2);
    IS(k2g_spi_read(&s, 0x10) & 0x40, 0);
    k2g_spi_write(&s, 0x3c, 0x01020077);
    IS(k2g_spi_read(&s, 0x10) & 0x40, 0x40);
    IS(k2g_spi_read(&s, 0x44) & 0xffff, 0x56);
    IS(k2g_spi_read(&s, 0x40) & 0xffff, 0x56);
    IS(k2g_spi_read(&s, 0x40) & 0xffff, 0x78);
    IS(k2g_spi_read(&s, 0x40) >> 31, 1);
    IS(k2g_spi_read(&s, 0x10) & 0x100, 0);

    k2g_spi_write(&s, 0x10, 0x40);
    k2g_spi_write(&s, 0x08, 0x10100);
    IS(s.tx_req, 1);
    IS(s.rx_req, 0);
    IS(k2g_spi_line(&s, 0), 0);
    k2g_spi_write(&s, 0x3c, 0x01020001);
    IS(s.rx_req, 1);
    IS(k2g_spi_line(&s, 0), 1);
    IS(k2g_spi_line(&s, 1), 0);
    IS(k2g_spi_read(&s, 0x60), 0x12 << 1);
    IS(k2g_spi_line(&s, 0), 0);
    k2g_spi_write(&s, 0x04, 0x00000003);
    IS(k2g_spi_read(&s, 0x10), 0);

    /* a byte from the DMA goes with the control bits written before it */
    k2g_spi_write(&s, 0x04, 0x01000003);
    k2g_spi_write(&s, 0x3c, 0x01020001);
    last = cs_seen = bits_seen = 0;
    k2g_spi_write_part(&s, 0x3c, 0x9a, 1);
    IS(last, 0x9a);
    IS(cs_seen, 2);
    IS(bits_seen, 8);
    k2g_spi_write_part(&s, 0x3e, 0x0101, 2);        /* control alone */
    IS(last, 0x9a);
    IS(k2g_spi_read(&s, 0x3c), 0x0101009a);
    k2g_spi_write_part(&s, 0x40, 0, 1);
    IS(k2g_spi_read(&s, 0x10) & 0x100, 0x100);
    return bad;
}
""")


def test_i2c_transfers_and_reports_a_missing_slave(tmp_path):
    """11.8.6: with STP clear the end of the count sets ARDY, with STP it stops the bus; no answer sets NACK."""
    run(tmp_path, "k2g_i2c_core.h", r"""
static uint8_t mem[4] = { 0x10, 0x20, 0x30, 0x40 };
static unsigned at, stops, wrote;
static bool start(void *o, uint8_t a, bool rd) { wrote = 0; return a == 0x2d; }
static bool put(void *o, uint8_t b) { if (wrote++) mem[at++ & 3] = b; else at = b; return true; }
static uint8_t get(void *o) { return mem[at++ & 3]; }
static void stop(void *o) { stops++; }
int main(void)
{
    K2gI2cCore s = { .bus = { start, put, get, stop, NULL } };

    k2g_i2c_reset(&s);
    IS(k2g_i2c_read(&s, 0x34), 0x4415);
    IS(k2g_i2c_read(&s, 0x08), 0x410);
    k2g_i2c_write(&s, 0x1c, 0x2d);
    k2g_i2c_write(&s, 0x14, 2);
    k2g_i2c_write(&s, 0x24, 0x2620);                /* STT MST TRX IRS */
    IS(k2g_i2c_read(&s, 0x24), 0x620);
    IS(k2g_i2c_read(&s, 0x08), 0x1410);
    k2g_i2c_write(&s, 0x20, 1);
    IS(k2g_i2c_read(&s, 0x08) & 0x14, 0x10);
    k2g_i2c_write(&s, 0x20, 0x99);
    IS(k2g_i2c_read(&s, 0x08) & 0x14, 0x14);
    IS(mem[1], 0x99);
    k2g_i2c_write(&s, 0x24, 0xe20);                 /* STP */
    IS(k2g_i2c_read(&s, 0x08) & 0x1020, 0x20);
    IS(k2g_i2c_read(&s, 0x24), 0x220);
    IS(stops, 1);

    at = 1;
    k2g_i2c_write(&s, 0x08, 0x20);
    k2g_i2c_write(&s, 0x24, 0x2c20);                /* two bytes and a STOP */
    IS(k2g_i2c_read(&s, 0x08) & 0x28, 0x08);
    IS(k2g_i2c_read(&s, 0x18), 0x99);
    IS(k2g_i2c_read(&s, 0x18), 0x30);
    IS(k2g_i2c_read(&s, 0x08) & 0x102c, 0x20);
    IS(at, 3);

    k2g_i2c_write(&s, 0x08, 0x20);
    k2g_i2c_write(&s, 0x1c, 0x50);                  /* nobody there */
    k2g_i2c_write(&s, 0x04, 2);
    k2g_i2c_write(&s, 0x24, 0x2620);
    IS(k2g_i2c_irq(&s), 1);
    IS(k2g_i2c_read(&s, 0x28), 2);
    IS(k2g_i2c_irq(&s), 0);
    k2g_i2c_write(&s, 0x24, 0xe20);
    IS(k2g_i2c_read(&s, 0x08) & 0x1020, 0x20);
    return bad;
}
""")


def test_qspi_runs_commands_and_both_indirect_transfers(tmp_path):
    """11.15.6, against a flash that takes bytes: the opcodes and dummy clocks come from the registers, a write goes out
    page by page with its write enables, and a command in the middle of a read does not lose its place."""
    run(tmp_path, "k2g_qspi_core.h", r"""
static uint8_t f[0x1000], cmd[8];
static unsigned n, at, wel, programs;
static bool on;
static void sel(void *o, bool v)
{
    if (!v && n && (cmd[0] == 0x32 || cmd[0] == 0x02)) { wel = 0; programs++; }
    on = v;
    n = 0;
}
static uint8_t x(void *o, uint8_t b)
{
    unsigned i = n++;
    if (!on) { bad = 1; return 0; }
    if (i < 8) { cmd[i] = b; }
    if (i == 0) { if (b == 6) wel = 1; return 0; }
    if (cmd[0] == 0x9f) { return (uint8_t[]){ 0xef, 0x40, 0x17 }[(i - 1) % 3]; }
    if (cmd[0] == 5) { return wel << 1; }
    if (i == 3) { at = cmd[1] << 16 | cmd[2] << 8 | b; return 0; }
    if (cmd[0] == 0x32 && i > 3 && wel) {           /* wraps in its page */
        f[at] = b;
        at = (at & ~0xffu) | ((at + 1) & 0xff);
    }
    if (cmd[0] == 0x6b && i > 4) { return f[at++]; }
    return 0;
}
int main(void)
{
    static K2gQspiCore s = { .xfer = x, .select = sel };

    for (unsigned i = 0; i < sizeof(f); i++) { f[i] = i * 7; }
    k2g_qspi_reset(&s);
    IS(k2g_qspi_read(&s, 0x00), 0x80780081);
    IS(k2g_qspi_read(&s, 0x14), 0x101002);
    IS(k2g_qspi_read(&s, 0xfc), 0x1010309);
    k2g_qspi_write(&s, 0x90, 0x9fa00001);           /* read id, 3 bytes */
    IS(k2g_qspi_read(&s, 0x90) & 3, 0);
    IS(k2g_qspi_read(&s, 0xa0), 0x1740ef);

    k2g_qspi_write(&s, 0x04, 0x0802006b);
    k2g_qspi_write(&s, 0x08, 0x00020032);
    k2g_qspi_write(&s, 0x44, 4);
    k2g_qspi_write(&s, 0x68, 0x103);
    k2g_qspi_write(&s, 0x6c, 10);
    k2g_qspi_write(&s, 0x60, 1);
    IS(k2g_qspi_read(&s, 0x60), 4);
    IS(k2g_qspi_read(&s, 0x2c), 3);
    IS(k2g_qspi_data_read(&s, 0, 4), f[0x103] | f[0x104] << 8 | f[0x105] << 16 | (uint32_t)f[0x106] << 24);
    k2g_qspi_write(&s, 0x90, 0x05800001);           /* in the middle of it */
    IS(k2g_qspi_data_read(&s, 4, 4) & 0xff, f[0x107]);
    IS(k2g_qspi_irq(&s), 0);
    IS(k2g_qspi_data_read(&s, 0, 4), f[0x10b] | f[0x10c] << 8);
    IS(k2g_qspi_read(&s, 0x60), 0x60);
    IS(k2g_qspi_irq(&s), 1);
    k2g_qspi_write(&s, 0x60, 0x20);
    IS(k2g_qspi_read(&s, 0x60), 0);
    k2g_qspi_write(&s, 0x40, 4);
    IS(k2g_qspi_irq(&s), 0);
    IS(k2g_qspi_data_read(&s, 0x203, 1), f[0x203]);     /* direct */

    k2g_qspi_write(&s, 0x1c, 0x24000000);           /* a bus address */
    k2g_qspi_write(&s, 0x78, 0x1fe);
    k2g_qspi_write(&s, 0x7c, 8);
    k2g_qspi_write(&s, 0x70, 1);
    k2g_qspi_data_write(&s, 0, 0x04030201, 4);
    IS(programs, 1);
    IS(k2g_qspi_read(&s, 0x70), 4);
    k2g_qspi_data_write(&s, 0, 0x08070605, 4);
    IS(programs, 2);
    IS(k2g_qspi_read(&s, 0x70), 0x60);
    for (unsigned i = 0; i < 8; i++) { IS(f[0x1fe + i], i + 1); }
    IS(f[0x100], (uint8_t)(0x100 * 7));
    return bad;
}
""")


def test_a_panel_frame_carries_its_sum_and_only_a_right_one_is_shown(tmp_path):
    """No manual: the frame as the DJM-V5's program 1.13 checks it (0x80 bytes, 0x1234 at 0x7c). One bad byte in
    either direction, or a frame that was cut short, must not pass for a right one."""
    run(tmp_path, "k2g_panel_core.h", r"""
int main(void)
{
    static K2gPanelCore s, peer;
    unsigned i;

    s.len = peer.len = 0x80;
    s.mark = peer.mark = 0x7c;
    s.pos = s.len;
    IS(k2g_panel_byte(&s, 0xff), 0);            /* nobody asked for a frame */
    s.state[0] = 1;
    peer.state[5] = 0x44;
    k2g_panel_begin(&peer);
    k2g_panel_begin(&s);
    IS(s.out[0x7c] | s.out[0x7d] << 8, 0x1234);
    IS(s.out[0x7e] | s.out[0x7f] << 8, 0xffff - 1 - 0x34 - 0x12);
    for (i = 0; i < 0x80; i++) {
        IS(k2g_panel_byte(&s, peer.out[i]), s.out[i]);
    }
    IS(s.good, 1);
    IS(s.shown[5], 0x44);
    IS(k2g_panel_byte(&s, 0), 0);

    k2g_panel_begin(&s);
    for (i = 0; i < 0x80; i++) {
        k2g_panel_byte(&s, i == 5 ? 0x45 : peer.out[i]);
    }
    IS(s.good, 1);
    IS(s.bad, 1);
    IS(s.shown[5], 0x44);

    k2g_panel_begin(&s);
    k2g_panel_byte(&s, 0);
    k2g_panel_begin(&s);
    IS(s.cut, 1);
    return bad;
}
""")
