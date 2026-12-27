# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJM-900NXS2's fader frames on the main's UART (am335x_uart.c and cdj_panel_chr.c, built on their own), read as the
main's program reads them: 13 bytes for an edge of the board's line, without a look at how many are there, and the FIFO
cleared after a frame with a bad checksum. What passes the checksum must be a frame that was sent, however late it is."""
import os
import re
import shutil
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
DJ = os.path.join(os.path.dirname(os.path.dirname(HERE)), "hw", "dj")
MODELS = ("am335x/am335x_uart", "common/cdj_panel_chr")
CC = next((shutil.which(c) for c in ("cc", "gcc", "clang") if shutil.which(c)), None)
SHIM = r"""
#ifndef SHIM_H
#define SHIM_H
#include "qemu_min.h"
#define g_new0(T, n) ((T *)calloc(n, sizeof(T)))
#define QEMU_CLOCK_VIRTUAL 0
#define TYPE_CHARDEV_NULL "null"
#define VMSTATE_UINT8_ARRAY(...) { 0 }
#define VMSTATE_BOOL(...) { 0 }
#define DEFINE_PROP_CHR(...) { 0 }
typedef int QEMUChrEvent;
enum { CHR_EVENT_OPENED };
typedef struct Chardev {
    void (*receive)(void *, const uint8_t *, int);
    void *opaque;
} Chardev;
typedef struct CharFrontend { Chardev *chr; } CharFrontend;
extern int error_fatal;
int64_t qemu_clock_get_ms(int clock);
QEMUTimer *timer_new_ms(int clock, void (*fn)(void *), void *opaque);
void timer_mod(QEMUTimer *t, int64_t when);
Chardev *qemu_chardev_new(const char *id, const char *type, void *backend, void *context, int *errp);
void qemu_chr_fe_init(CharFrontend *fe, Chardev *chr, int *errp);
void qemu_chr_fe_set_handlers(CharFrontend *fe, int (*can)(void *), void (*rx)(void *, const uint8_t *, int),
                              void (*event)(void *, QEMUChrEvent), void *change, void *opaque, void *context, bool open);
int qemu_chr_fe_write_all(CharFrontend *fe, const uint8_t *buf, int len);
void qemu_chr_fe_accept_input(CharFrontend *fe);
int qemu_chr_be_can_write(Chardev *s);
void qemu_chr_be_write(Chardev *s, const uint8_t *buf, int len);
#endif
"""
MAIN = r"""
#include "am335x_uart.h"
#include "cdj_panel_chr.h"
#define FRAME   13
int error_fatal;
static const TypeInfo *type;
static DeviceState *uart;
static int falls;
void type_register_static(const TypeInfo *info) { type = info; }
int64_t qemu_clock_get_ms(int clock) { return 0; }
QEMUTimer *timer_new_ms(int clock, void (*fn)(void *), void *opaque) { return NULL; }
void timer_mod(QEMUTimer *t, int64_t when) { }
Chardev *qemu_chardev_new(const char *id, const char *t, void *b, void *c, int *e) { return calloc(1, sizeof(Chardev)); }
void qemu_chr_fe_init(CharFrontend *fe, Chardev *chr, int *errp) { fe->chr = chr; }
void qemu_chr_fe_set_handlers(CharFrontend *fe, int (*can)(void *), void (*rx)(void *, const uint8_t *, int),
                              void (*event)(void *, QEMUChrEvent), void *change, void *opaque, void *context, bool open)
{
    fe->chr->receive = rx;
    fe->chr->opaque = opaque;
}
int qemu_chr_fe_write_all(CharFrontend *fe, const uint8_t *buf, int len) { return len; }
void qemu_chr_fe_accept_input(CharFrontend *fe) { }
int qemu_chr_be_can_write(Chardev *s) { return AM335X_UART(uart)->fcr & 1 ? 64 - AM335X_UART(uart)->count : 1; }
void qemu_chr_be_write(Chardev *s, const uint8_t *buf, int len) { s->receive(s->opaque, buf, len); }
static void line(void *opaque, int n, int level) { falls += !level; }
static bool listening(void *opaque) { return true; }
static unsigned rd(unsigned at) { return uart->mmio->ops->read(uart->mmio->opaque, at, 2); }
static void wr(unsigned at, unsigned v) { uart->mmio->ops->write(uart->mmio->opaque, at, v, 2); }

static void cpu_reads(void)
{
    int sum = 0;

    for (int i = 0; i < FRAME; i++) {
        int byte = rd(0);

        sum += byte;
        printf("%02x", byte);
    }
    sum = (sum & 0xff) + (sum >> 8);
    sum = (sum & 0xff) + (sum >> 8);
    puts(sum == 0xff ? " good" : " bad");
    if (sum != 0xff) {
        wr(8, rd(8) | 2);
    }
}

/* argv[1]: a letter for each thing that happens, s a frame sent, r a read, e the overrun bit asked for */
int main(int argc, char **argv)
{
    /* each with one crossfader reading more than the one before, and the checksum to it */
    uint8_t frame[FRAME] = { 0xff, 3, 0xff, 3, 0xff, 3, 0xff, 3, 0, 2, 0, 0, 0xf1 };
    Chardev board = { 0 };
    DeviceClass dc = { 0 };

    uart = calloc(1, type->instance_size);
    AM335X_UART(uart)->chr.chr = panel_uart_new(&board, FRAME, qemu_allocate_irq(line, NULL, 0), listening, NULL);
    type->class_init((ObjectClass *)&dc, NULL);
    dc.realize(uart, NULL);
    dc.reset(uart);
    /* the main's set-up, as far as the FIFO: cleared and on, and what it reads back written again */
    wr(0xc, 0x80);
    wr(8, 7);
    wr(8, rd(8));
    wr(0xc, 0xbf);
    wr(8, rd(8) | 0x10);
    wr(0, 2);
    wr(4, 0);
    wr(0xc, 0xb);
    for (const char *p = argv[1]; *p; p++) {
        if (*p == 's') {
            board.receive(board.opaque, frame, FRAME);
            frame[8]++;
            frame[12]--;
        } else if (*p == 'r') {
            cpu_reads();
        } else {
            printf("overrun %d\n", rd(0x14) >> 1 & 1);
        }
    }
    printf("falls %d\n", falls);
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory):
    if CC is None:
        pytest.skip("no C compiler")
    tmp = tmp_path_factory.mktemp("uart")
    names = set()
    for m in MODELS:
        for ext in (".c", ".h"):
            with open(os.path.join(DJ, m + ext), encoding="utf-8") as f:
                names |= set(re.findall(r'#include "([a-z]+/[^"]+)"', f.read()))
    for name in names:
        path = tmp / "inc" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#include "shim.h"\n')
    (tmp / "inc" / "shim.h").write_text(SHIM)
    (tmp / "main.c").write_text(MAIN)
    subprocess.run([CC, "-w", "-I", str(tmp / "inc"), "-I", os.path.join(HERE, "fixtures"), "-I", os.path.join(DJ, "am335x"),
                    "-I", os.path.join(DJ, "common"), "-o",
                    str(tmp / "uart"), str(tmp / "main.c")] + [os.path.join(DJ, m + ".c") for m in MODELS], check=True)
    return tmp / "uart"


def run(exe, script):
    return subprocess.run([str(exe), script], check=True, capture_output=True, text=True, timeout=60).stdout.splitlines()


def sent(n):
    return "ff03ff03ff03ff03%02x020000%02x good" % (n, 0xF1 - n)


def test_a_main_that_keeps_up_reads_every_frame(exe):
    assert run(exe, "srsrsr") == [sent(0), sent(1), sent(2), "falls 3"]


def test_a_late_main_finds_up_to_four_frames_whole_and_in_order(exe):
    assert run(exe, "ssrr") == [sent(0), sent(1), "falls 2"]
    assert run(exe, "sssserrrre") == ["overrun 0"] + [sent(k) for k in range(4)] + ["overrun 0", "falls 4"]


def test_a_fifth_frame_overruns_and_the_main_recovers(exe):
    out = run(exe, "sssssee" + "rrrrr" + "sr")
    assert out[:2] == ["overrun 1", "overrun 0"]        # the read clears it
    assert out[2:6] == [sent(k) for k in range(4)]
    assert out[6].endswith("bad")
    assert out[7:] == [sent(5), "falls 6"]
