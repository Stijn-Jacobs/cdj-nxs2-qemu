/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Checks of the 78K0R/KG3 model. The expected values are the hardware
 * manual's (U17894EJ9V0UD); the section or table is named at each group.
 */
#include "k0r_kx3.h"
#include "usb_standin.h"
#include "../common/fpga_window.h"
#include "../common/serial_flash.h"
#include <stdlib.h>
#include <string.h>

#define FX 20000000u

static unsigned checks, failed;

static void check(const char *what, uint64_t got, uint64_t want)
{
    checks++;
    if (got != want) {
        failed++;
        printf("%s: got %llx, want %llx\n", what, (unsigned long long)got,
               (unsigned long long)want);
    }
}

/* What the outside of the chip saw and answers. */
static struct {
    uint8_t  pins, latch, mode, sent[16], answer;
    unsigned nsent, notes, ext_size;
    uint32_t ext_addr, ext_val;
    unsigned volts, input;
} out;

static uint8_t port_in(void *o, unsigned port)
{
    return out.pins;
}

static void port_out(void *o, unsigned port, uint8_t latch, uint8_t mode)
{
    out.latch = latch;
    out.mode = mode;
}

static uint32_t ext_read(void *o, uint32_t addr, unsigned size)
{
    out.ext_addr = addr;
    out.ext_size = size;
    return 0x1234;
}

static void ext_write(void *o, uint32_t addr, uint32_t val, unsigned size)
{
    out.ext_addr = addr;
    out.ext_val = val;
    out.ext_size = size;
}

static uint8_t serial_out(void *o, unsigned ch, uint8_t val)
{
    out.sent[out.nsent++ % 16] = val;
    return out.answer;
}

static unsigned analog(void *o, unsigned input)
{
    out.input = input;
    return out.volts;
}

static void on_note(void *o, uint32_t addr, uint32_t val, int is_write)
{
    out.notes++;
}

static uint8_t flash[0x60000];
static k0r_kx3 *k;
static k0r_core *c;

/* The program at 0x100 is one endless loop; each vector n leads to a handler
 * that increments the byte at FE20 + n and returns. */
static void start(void)
{
    static const k0r_kx3_cfg base = {
        .flash = flash, .flash_len = sizeof(flash), .flash_size = sizeof(flash),
        .ram_size = 0x6000, .fx = FX, .port_in = port_in, .port_out = port_out,
        .ext_read = ext_read, .ext_write = ext_write, .serial = serial_out, .analog = analog,
        .note = on_note,
    };

    memset(flash, 0, sizeof(flash));
    flash[1] = 0x01;
    flash[0x100] = 0xEF;                    /* BR $0x100        */
    flash[0x101] = 0xFE;
    for (unsigned n = 0; n < 41; n++) {
        uint8_t *h = flash + 0x200 + 8 * n;

        flash[4 + 2 * n] = 8 * n;
        flash[5 + 2 * n] = 0x02 + (8 * n >> 8);
        h[0] = 0xA0;                        /* INC !0xFE20 + n  */
        h[1] = 0x20 + n;
        h[2] = 0xFE;
        h[3] = 0x61;                        /* RETI             */
        h[4] = 0xFC;
    }
    flash[0x05432] = 0x11;
    flash[0x15432] = 0x22;
    memset(&out, 0, sizeof(out));
    if (k) {
        k0r_kx3_free(k);
    }
    k = k0r_kx3_new(&base);
    c = k0r_kx3_core(k);
    k0r_set_reg(c, K0R_SP, 0xFE00);
}

static uint32_t rd(uint32_t addr, unsigned size)
{
    return k0r_read(c, addr, size);
}

static void wr(uint32_t addr, uint32_t val, unsigned size)
{
    k0r_write(c, addr, val, size);
}

static void run(uint64_t clocks)
{
    k0r_kx3_run(k, k0r_clocks(c) + clocks);
}

static unsigned taken(unsigned n)
{
    return rd(0xFFE20 + n, 1);
}

static void enable_irq(void)
{
    k0r_set_reg(c, K0R_PSW, k0r_get_reg(c, K0R_PSW) | K0R_IE);
}

/* Section 3.1.2: 05432H and, with MAA set, 15432H show at F5432H. */
static void test_mirror(void)
{
    start();
    check("mirror, MAA 0", rd(0xF5432, 1), 0x11);
    wr(0xFFFFE, 1, 1);
    check("mirror, MAA 1", rd(0xF5432, 1), 0x22);
    wr(0xF9F00, 0x5A, 1);
    check("RAM starts at F9F00", rd(0xF9F00, 1), 0x5A);
}

/* Section 15.3, the example's factors. */
static void test_multiplier(void)
{
    start();
    wr(0xFFFF0, 0x1234, 2);
    wr(0xFFFF2, 0x5678, 2);
    check("MULOH", rd(0xFFFF4, 2), 0x1234 * 0x5678 >> 16);
    check("MULOL", rd(0xFFFF6, 2), 0x1234 * 0x5678 & 0xFFFF);
}

static void run_us(unsigned us)
{
    run((uint64_t)k0r_kx3_fclk(k) * us / 1000000);
}

/* Figures 6-4 to 6-6: reset values, the stabilisation times at 20 MHz. */
static void test_clock(void)
{
    start();
    check("CSC after reset", rd(0xFFFA1, 1), 0xC0);
    check("OSTS after reset", rd(0xFFFA3, 1), 0x07);
    check("CKC after reset", rd(0xFFFA4, 1), 0x09);
    check("fCLK after reset", k0r_kx3_fclk(k), 4000000);
    run_us(100);
    check("OSTC, X1 stopped", rd(0xFFFA2, 1), 0);
    wr(0xFFFA0, 0x41, 1);
    wr(0xFFFA1, 0x40, 1);
    run_us(12);
    check("OSTC before 12.8 us", rd(0xFFFA2, 1), 0);
    run_us(2);
    check("OSTC behind 12.8 us", rd(0xFFFA2, 1), 0x80);
    run_us(13090);
    check("OSTC before 13.11 ms", rd(0xFFFA2, 1), 0xFE);
    run_us(10);
    check("OSTC behind 13.11 ms", rd(0xFFFA2, 1), 0xFF);
    wr(0xFFFA0, 0x00, 1);
    check("CMC takes one write", rd(0xFFFA0, 1), 0x41);
    wr(0xFFFA4, 0x18, 1);
    check("CKC on X1: MCS follows", rd(0xFFFA4, 1), 0x38);
    check("fCLK on X1", k0r_kx3_fclk(k), FX);
    wr(0xFFFA1, 0xC0, 1);
    check("MSTOP clears OSTC", rd(0xFFFA2, 1), 0);
}

/* Sections 4.4.1, 4.4.2 and tables of 4.2: latch behind outputs, pins behind
 * inputs. */
static void test_ports(void)
{
    start();
    out.pins = 0xA5;
    wr(0xFFF20, 0xF0, 1);
    wr(0xFFF00, 0x3C, 1);
    check("half in, half out", rd(0xFFF00, 1), 0xAC);
    check("port_out latch", out.latch, 0x3C);
    check("port_out mode", out.mode, 0xF0);
    wr(0xFFF2C, 0x00, 1);
    wr(0xFFF0C, 0x00, 1);
    check("P121-P124 stay inputs", rd(0xFFF0C, 1), 0xA5 & 0x1E);
}

/* Chapter 7: without PER0 no write; the period is (TDR + 1) count clocks. */
static void test_timer(void)
{
    unsigned n;

    start();
    wr(0xF01B6, 0x0060, 2);
    check("TPS0 without its clock", rd(0xF01B6, 2), 0);
    check("which is noted", out.notes, 1);
    wr(0xF00F0, 0x01, 1);
    wr(0xF01B6, 0x0060, 2);
    wr(0xF0192, 0x0000, 2);             /* channel 1 on fCLK     */
    wr(0xFFF1A, 999, 2);
    wr(0xF0194, 0x8001, 2);             /* channel 2 on fCLK/64  */
    wr(0xFFF64, 99, 2);
    wr(0xFFFE6, 0x9F, 1);               /* unmask INTTM01, 02    */
    enable_irq();
    check("TCR after reset", rd(0xF0182, 2), 0xFFFF);
    wr(0xF01B2, 0x0006, 2);
    check("TE", rd(0xF01B0, 2), 0x0006);
    check("TS reads 0", rd(0xF01B2, 2), 0);
    run(500);
    check("MD0 = 1: a request at the start", taken(22), 1);
    check("none without", taken(21), 0);
    n = rd(0xF0182, 2);
    check("TCR counts down", n > 480 && n < 520, 1);
    run(64000 - 500 + 100);
    check("64000 clocks at 1000", taken(21), 64);
    check("64000 clocks at 6400", taken(22), 1 + 10);
    wr(0xF01B4, 0x0002, 2);
    n = rd(0xF0182, 2);
    run(5000);
    check("stopped", taken(21), 64);
    check("TCR keeps its value", rd(0xF0182, 2), n);
}

/* Table 17-1 (order and vectors), section 17.4.1. */
static void test_interrupts(void)
{
    start();
    wr(0xFFFE0, 0x0804, 2);             /* INTP0 and INTDMA0 */
    run(100);
    check("masked", taken(2) | taken(11), 0);
    wr(0xFFFE4, 0xF7FB, 2);
    run(100);
    check("IE = 0", taken(2) | taken(11), 0);
    enable_irq();
    run(100);
    check("INTP0", taken(2), 1);
    check("INTDMA0", taken(11), 1);
    check("both flags cleared", rd(0xFFFE0, 2), 0);

    start();
    flash[0] = 0;
    wr(0xFFFE4, 0xF7FB, 2);
    wr(0xFFFED, 0xF7, 1);               /* INTDMA0 to level 1 */
    wr(0xFFFE0, 0x0804, 2);
    enable_irq();
    k0r_step(c, 2, NULL);               /* one held back, then the handler */
    check("the higher level first", taken(11), 1);
    check("the other waits", taken(2), 0);

    start();
    k0r_kx3_intp(k, 7, 0);
    check("no edge enabled", rd(0xFFFD0, 1), 0);
    k0r_kx3_intp(k, 7, 1);
    wr(0xFFF39, 0x80, 1);
    k0r_kx3_intp(k, 7, 0);
    check("INTP7 falls: IF2L.4", rd(0xFFFD0, 1), 0x10);
    k0r_kx3_intp(k, 11, 0);
    wr(0xFFF3A, 0x08, 1);
    k0r_kx3_intp(k, 11, 1);
    check("INTP11 rises: IF2H.0", rd(0xFFFD1, 1), 0x01);
}

/* Chapter 13: CSI10, 8 bits at fCLK/8, transmission and reception. */
static void test_csi(void)
{
    start();
    out.answer = 0xC3;
    wr(0xF00F0, 0x04, 1);
    check("SMR after reset", rd(0xF0114, 2), 0x0020);
    check("SCR after reset", rd(0xF011C, 2), 0x0087);
    check("SO after reset", rd(0xF0128, 2), 0x0F0F);
    wr(0xF0114, 0x0020, 2);
    wr(0xF011C, 0xC007, 2);
    wr(0xFFF44, 0x0600, 2);
    wr(0xF0122, 0x0004, 2);
    check("SE", rd(0xF0120, 2), 0x0004);
    wr(0xFFF44, 0x9E, 1);
    check("TSF while it shifts", rd(0xF0104, 2) & 0x40, 0x40);
    run(56);
    check("not out before 64 clocks", out.nsent, 0);
    run(16);
    check("out behind them", out.nsent, 1);
    check("what went out", out.sent[0], 0x9E);
    check("transfer end: IF1L.0", rd(0xFFFE2, 1), 0x01);
    check("TSF off, BFF on", rd(0xF0104, 2) & 0x60, 0x20);
    check("what came in", rd(0xFFF44, 1), 0xC3);
    check("reading clears BFF", rd(0xF0104, 2) & 0x60, 0);
    wr(0xFFF44, 1, 1);
    wr(0xFFF44, 2, 1);
    check("no overrun with one waiting", rd(0xF0104, 2) & 1, 0);
    wr(0xFFF44, 3, 1);
    check("overrun with two", rd(0xF0104, 2) & 1, 1);
    wr(0xF010C, 1, 2);
    check("SIR clears it", rd(0xF0104, 2) & 1, 0);
    wr(0xF0124, 0x0004, 2);
    run(200);
    check("stopped", out.nsent, 1);
    wr(0xFFF44, 0x55, 1);
    check("a byte to SDR while stopped", rd(0xFFF44, 2), 0);
}

/* Tables 11-3 and 11-2, figures 11-6 and 11-7. */
static void test_ad(void)
{
    start();
    out.volts = 0x2A5;
    wr(0xFFF30, 0x81, 1);
    check("no A/D without its clock", rd(0xFFF30, 1), 0);
    wr(0xF00F0, 0x20, 1);
    wr(0xFFF31, 0x0B, 1);
    wr(0xFFF30, 0x81, 1);
    run(200);
    check("264 clocks at FR = 0", rd(0xFFFE3, 1) & 1, 0);
    run(80);
    check("INTAD is IF1H.0", rd(0xFFFE3, 1) & 1, 1);
    check("ADCR has the result on top", rd(0xFFF1E, 2), 0xA940);
    check("ADCRH", rd(0xFFF1F, 1), 0xA9);
    check("the input of ADS", out.input, 11);
    wr(0xFFFE3, 0, 1);
    run(264);
    check("and again by itself", rd(0xFFFE3, 1) & 1, 1);
    wr(0xFFF30, 0x01, 1);
    wr(0xFFFE3, 0, 1);
    run(600);
    check("ADCS = 0 stops it", rd(0xFFFE3, 1) & 1, 0);
}

/* Both channels on CSI01 as in 16.5.1 and 16.5.2, the first byte by STG. */
static void test_dma(void)
{
    start();
    out.answer = 0xC3;
    wr(0xF00F0, 0x04, 1);
    wr(0xF0112, 0x0020, 2);
    wr(0xF011A, 0xC007, 2);
    wr(0xFFF12, 0x0600, 2);
    wr(0xF0122, 0x0002, 2);
    for (unsigned i = 0; i < 5; i++) {
        wr(0xFB000 + i, 0x11 * (i + 1), 1);
    }
    for (unsigned n = 0; n < 2; n++) {
        wr(0xFFFBC + n, 0x80, 1);
        wr(0xFFFB0 + n, 0x12, 1);
        wr(0xFFFB2 + 2 * n, n ? 0xB000 : 0xB100, 2);
        wr(0xFFFB6 + 2 * n, 4, 2);
        wr(0xFFFBA + n, n ? 0x47 : 0x07, 1);
        wr(0xFFFBC + n, 0x81, 1);
    }
    run(300);
    check("DMA waits for its start", out.nsent, 0);
    wr(0xFFFBB, 0xC7, 1);
    check("STG reads as 0", rd(0xFFFBB, 1), 0x47);
    run(100);
    check("a count goes down as it runs", rd(0xFFFB6, 2), 3);
    run(400);
    check("four bytes and no more", out.nsent, 4);
    check("in order", out.sent[0] << 8 | out.sent[3], 0x1144);
    check("what came in", rd(0xFB100, 2), 0xC3C3);
    check("the last one", rd(0xFB103, 1), 0xC3);
    check("none behind it", rd(0xFB104, 1), 0);
    check("DST clears at the end", rd(0xFFFBC, 1) << 8 | rd(0xFFFBD, 1), 0x8080);
    check("DRA behind the last", rd(0xFFFB2, 2), 0xB104);
    check("INTDMA0 and 1 are IF0H.3 and 4", rd(0xFFFE1, 1) & 0x18, 0x18);

    wr(0xFFFBD, 0x81, 1);
    wr(0xFFFB8, 1, 2);
    wr(0xFFFBB, 0xD0, 1);
    run(200);
    check("DWAIT holds it", out.nsent, 4);
    wr(0xFFFBB, 0x40, 1);
    run(200);
    check("and lets it go", out.nsent, 5);
}

/* The records the DJM-850's sub program sends and takes; see fpga_window.h. */
static void test_fpga_serial(void)
{
    static const uint8_t in[] = { 0xAE, 0x12, 0x55, 0x00, 0, 0, 0x2C, 0, 0 };
    uint8_t back[sizeof(in)];
    fpga_window *w = calloc(1, sizeof(*w));
    fpga_serial s = { 0 };

    w->word[0xF80 / 2] = 0x34AA;
    w->word[0xFAC / 2] = 0x0102;
    fpga_serial_byte(&s, w, 0x99);          /* half a record */
    fpga_serial_select(&s);
    for (unsigned i = 0; i < sizeof(in); i++) {
        back[i] = fpga_serial_byte(&s, w, in[i]);
    }
    check("bit 7 writes the register", w->word[0xFAE / 2], 0x1255);
    check("a read gives 0, then high and low", back[3] << 16 | back[4] << 8 | back[5], 0x34AA);
    check("the next record", back[6] << 16 | back[7] << 8 | back[8], 0x0102);
    check("a read changes nothing", w->word[0xF80 / 2], 0x34AA);
    free(w);
}

/* One command with its bytes; the last answer. */
static uint8_t flash_command(serial_flash *f, const uint8_t *in, unsigned len)
{
    uint8_t last = 0;

    serial_flash_select(f, 1);
    while (len--) {
        last = serial_flash_byte(f, *in++);
    }
    serial_flash_select(f, 0);
    return last;
}

#define FLASH(f, ...) flash_command(f, (const uint8_t[]){ __VA_ARGS__ }, \
                                    sizeof((const uint8_t[]){ __VA_ARGS__ }))

static void test_serial_flash(void)
{
    static uint8_t image[0x40000];
    serial_flash f = { .image = image, .size = sizeof(image) };

    memset(image, 0x5A, sizeof(image));
    image[0x20103] = 0x77;
    check("read, on from its address", FLASH(&f, 3, 2, 1, 2, 0, 0), 0x77);
    FLASH(&f, 0xD8, 2, 0, 0);
    check("no erase without 06", image[0x20103], 0x77);
    FLASH(&f, 6);
    check("write enable in the status", FLASH(&f, 5, 0), 2);
    FLASH(&f, 0xD8, 2, 0x12, 0x34);
    check("a sector is 64 KB", image[0x20000] << 16 | image[0x2FFFF] << 8 | image[0x1FFFF],
          0xFFFF5A);
    check("and 06 holds for one", FLASH(&f, 5, 0), 0);
    FLASH(&f, 6);
    FLASH(&f, 2, 2, 0, 0xFF, 0xF0, 0x3C);
    check("a program stays in its page", image[0x200FF] << 16 | image[0x20000] << 8 |
          image[0x20100], 0xF03CFF);
    FLASH(&f, 6);
    FLASH(&f, 2, 2, 0, 0xFF, 0x1F);
    check("and only clears bits", image[0x200FF], 0x10);
    FLASH(&f, 6);
    FLASH(&f, 0x20, 1, 0, 0);
    check("a small erase is 4 KB", image[0x10FFF] << 8 | image[0x11000], 0xFF5A);
}

/* Its bytes to the main chip until it has none, as one number. */
static uint64_t usb_says(usb_standin *u, int p15)
{
    uint64_t all = 0;
    int val;

    while ((val = usb_standin_next(u, p15)) >= 0) {
        all = all << 8 | val;
    }
    return all;
}

/* The exchange of the DJM-850's main program at 0x56337. */
static void test_usb_standin(void)
{
    static const uint8_t ask[] = { 0xF4, 3, 3, 6, 0xF5 }, version[] = { 0xF4, 3, 6, 9, 0xF5 };
    static const uint8_t other[] = { 0xF4, 4, 0x15, 1, 0x1A, 0xF5 }, bad[] = { 0xF4, 3, 3, 7, 0xF5 };
    usb_standin u = { .on = 1, .version = 0x1000 };
    uint8_t block[16] = { 1, 0x50, 0, 0xAD, 0, 0, 0, 0, 3 };

#define SAY(m) for (unsigned i = 0; i < sizeof(m); i++) usb_standin_byte(&u, (m)[i])
    SAY(ask);
    check("silent before its boot stream", usb_says(&u, 1), 0);
    for (unsigned i = 0; i < 19; i++) {
        usb_standin_boot(&u, i < 16 ? block[i] : 0);
    }
    check("a block that is not the last", u.booted, 0);
    block[1] = 0x81;                            /* the last, and it only fills */
    for (unsigned i = 0; i < 16; i++) {
        usb_standin_boot(&u, block[i]);
    }
    check("the last one", u.booted, 1);
    check("P1.6 low before a question, P1.7 low", usb_standin_pins(&u, 0xFF), 0x3F);
    SAY(ask);
    check("takes it", usb_says(&u, 0), 0x71);
    check("P1.6 high with an answer", usb_standin_pins(&u, 0xFF), 0x7F);
    check("the answer once P1.5 is high", usb_says(&u, 1), 0xF4031619F5);
    usb_standin_byte(&u, 0x75);
    check("again if refused", usb_says(&u, 1), 0xF4031619F5);
    usb_standin_byte(&u, 0x71);
    check("P1.6 low when it is taken", usb_standin_pins(&u, 0xFF), 0x3F);
    SAY(version);
    check("the version", usb_says(&u, 1), 0x71F4051710002CF5);
    usb_standin_byte(&u, 0x71);
    SAY(other);
    check("anything else is only taken", usb_says(&u, 1), 0x71);
    SAY(bad);
    check("a wrong sum is refused", usb_says(&u, 1), 0x75);
    usb_standin_reset(&u);
    SAY(ask);
    check("silent again after its reset", usb_says(&u, 1), 0);
#undef SAY
}

/* UART2 behind the start code's settings: 10 bits, SPS1 = 0x65, SDR = 0x08xx on
 * CK11: 2^6 * 2 * 5 clocks a bit. Buffer-empty request with MD0. */
static void test_uart(void)
{
    start();
    wr(0xF00F0, 0x08, 1);
    wr(0xF0166, 0x0065, 2);
    wr(0xF0150, 0x8023, 2);
    wr(0xF0158, 0x8097, 2);
    wr(0xFFF48, 0x0800, 2);
    wr(0xF0162, 0x0001, 2);
    wr(0xFFF48, 0x41, 1);
    check("buffer empty at once: IF1H.4", rd(0xFFFE3, 1), 0x10);
    run(6400 - 16);
    check("not out before 10 bits", out.nsent, 0);
    run(32);
    check("out behind them", out.nsent, 1);

    check("RXD2 not listening", k0r_kx3_serial_in(k, 5, 0x77), (uint64_t)-1);
    wr(0xF0152, 0x0122, 2);
    wr(0xF015A, 0x4497, 2);
    wr(0xF0162, 0x0002, 2);
    k0r_kx3_serial_in(k, 5, 0x77);
    check("INTSR2: IF1H.5", rd(0xFFFE3, 1), 0x30);
    check("the byte", rd(0xFFF4A, 1), 0x77);
}

/* Chapter 5: EXEN, the 64 KB window behind 384 KB of flash. */
static void test_external(void)
{
    uint64_t before;

    start();
    check("bus off", rd(0x60CC2, 2), 0xFFFF);
    wr(0xFFFFF, 0xB6, 1);
    check("MEM needs EXBEN", rd(0xFFFFF, 1), 0);
    wr(0xF00F1, 0x01, 1);
    wr(0xFFFFF, 0xB6, 1);
    before = k0r_clocks(c);
    check("read", rd(0x60CC2, 2), 0x1234);
    check("at least 9 waits at fCLK/4", k0r_clocks(c) - before, 9);
    check("address", out.ext_addr, 0x60CC2);
    wr(0x60F80, 0xAA, 2);
    check("write", out.ext_val, 0xAA);
    out.ext_addr = 0;
    rd(0x70000, 2);
    check("behind the window", out.ext_addr, 0);
}

/* Section 9.3: any other value than AC in WDTE resets. */
static void test_reset(void)
{
    start();
    wr(0xFFFAB, 0xAC, 1);
    run(10);
    check("AC", k0r_kx3_self_resets(k), 0);
    wr(0xFFF38, 0xFF, 1);
    wr(0xFFFAB, 0xFF, 1);
    run(10);
    check("FF", k0r_kx3_self_resets(k), 1);
    check("registers are back", rd(0xFFF38, 1), 0);
    check("RESF says so", rd(0xFFFA8, 1), 0x10);
}

int main(void)
{
    test_mirror();
    test_multiplier();
    test_clock();
    test_ports();
    test_timer();
    test_interrupts();
    test_csi();
    test_ad();
    test_dma();
    test_fpga_serial();
    test_serial_flash();
    test_usb_standin();
    test_uart();
    test_external();
    test_reset();
    k0r_kx3_free(k);
    printf("kx3_test: %u checks, %u failed\n", checks, failed);
    return failed != 0;
}
