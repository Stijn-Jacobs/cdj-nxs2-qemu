/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * A mixer's panel MCU and fader board on chardevs (see cdj_panel_chr.h).
 */
#include "qemu/osdep.h"
#include "qemu/timer.h"
#include "qapi/error.h"
#include "chardev/char.h"
#include "cdj_panel_chr.h"

/* A frame with no byte for this long is one the master gave up. */
#define SPI_GAP_MS      1
/* How long the fader board holds its line low. */
#define LINE_LOW_MS     1

struct PanelSpi {
    CharFrontend chr;
    unsigned len, pos;
    int64_t last_ms;                    /* of the last byte clocked */
    bool fresh;                         /* next holds a frame not yet sent */
    unsigned nin;
    uint8_t held[PANEL_FRAME_MAX], next[PANEL_FRAME_MAX];
    uint8_t in[PANEL_FRAME_MAX];        /* the chardev's frame so far */
    uint8_t heard[PANEL_FRAME_MAX];     /* the master's frame so far */
};

static void spi_frame_start(PanelSpi *p)
{
    p->pos = 0;
    if (p->fresh) {
        memcpy(p->held, p->next, p->len);
        p->fresh = false;
    }
}

uint8_t panel_spi_xfer(PanelSpi *p, uint8_t byte)
{
    uint8_t answer;

    if (!p->pos) {
        spi_frame_start(p);
    }
    p->last_ms = qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL);
    p->heard[p->pos] = byte;
    answer = p->held[p->pos++];
    if (p->pos == p->len) {
        p->pos = 0;
        qemu_chr_fe_write_all(&p->chr, p->heard, p->len);
    }
    return answer;
}

static int frame_can_receive(void *opaque)
{
    return PANEL_FRAME_MAX;
}

static void spi_receive(void *opaque, const uint8_t *buf, int size)
{
    PanelSpi *p = opaque;

    for (int i = 0; i < size; i++) {
        p->in[p->nin++] = buf[i];
        if (p->nin == p->len) {
            memcpy(p->next, p->in, p->len);
            p->fresh = true;
            p->nin = 0;
        }
    }
}

static void spi_event(void *opaque, QEMUChrEvent event)
{
    PanelSpi *p = opaque;

    if (event == CHR_EVENT_OPENED) {
        p->nin = 0;
    }
}

PanelSpi *panel_spi_new(Chardev *chr, unsigned len)
{
    PanelSpi *p = g_new0(PanelSpi, 1);

    assert(len <= PANEL_FRAME_MAX);
    p->len = len;
    qemu_chr_fe_init(&p->chr, chr, &error_fatal);
    qemu_chr_fe_set_handlers(&p->chr, frame_can_receive, spi_receive,
                             spi_event, NULL, p, NULL, true);
    return p;
}

typedef struct PanelLine {
    CharFrontend chr;
    qemu_irq line;
    PanelSpi *spi;
} PanelLine;

static void line_receive(void *opaque, const uint8_t *buf, int size)
{
    PanelLine *l = opaque;
    PanelSpi *p = l->spi;

    for (int i = 0; i < size; i++) {
        if (buf[i] != '0' && buf[i] != '1') {
            continue;
        }
        if (p && p->pos &&
            qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) - p->last_ms > SPI_GAP_MS) {
            p->pos = 0;
        }
        qemu_set_irq(l->line, buf[i] == '1');
    }
}

void panel_line_new(Chardev *chr, qemu_irq line, PanelSpi *spi)
{
    PanelLine *l = g_new0(PanelLine, 1);

    l->line = line;
    l->spi = spi;
    qemu_set_irq(line, 1);
    qemu_chr_fe_init(&l->chr, chr, &error_fatal);
    qemu_chr_fe_set_handlers(&l->chr, frame_can_receive, line_receive, NULL,
                             NULL, l, NULL, true);
}

typedef struct PanelUart {
    CharFrontend chr;
    Chardev *uart;                      /* what the UART model reads */
    unsigned len, nin;
    uint8_t in[PANEL_FRAME_MAX];
    qemu_irq line;
    QEMUTimer *release;
    bool (*listening)(void *opaque);
    void *opaque;
} PanelUart;

static void uart_release(void *opaque)
{
    PanelUart *u = opaque;

    qemu_set_irq(u->line, 1);
}

static void uart_frame(PanelUart *u)
{
    if (!u->listening(u->opaque)) {
        return;
    }
    for (unsigned i = 0; i < u->len; i++) {
        if (!qemu_chr_be_can_write(u->uart)) {
            break;      /* overrun: the checksum tells the CPU */
        }
        qemu_chr_be_write(u->uart, &u->in[i], 1);
    }
    qemu_set_irq(u->line, 0);
    timer_mod(u->release, qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) + LINE_LOW_MS);
}

static void uart_receive(void *opaque, const uint8_t *buf, int size)
{
    PanelUart *u = opaque;

    for (int i = 0; i < size; i++) {
        u->in[u->nin++] = buf[i];
        if (u->nin == u->len) {
            u->nin = 0;
            /* a second frame in one go: the CPU has not seen the first */
            if (size - i <= u->len) {
                uart_frame(u);
            }
        }
    }
}

static void uart_event(void *opaque, QEMUChrEvent event)
{
    PanelUart *u = opaque;

    if (event == CHR_EVENT_OPENED) {
        u->nin = 0;
    }
}

Chardev *panel_uart_new(Chardev *chr, unsigned len, qemu_irq line,
                        bool (*listening)(void *opaque), void *opaque)
{
    PanelUart *u = g_new0(PanelUart, 1);

    assert(len <= PANEL_FRAME_MAX);
    u->len = len;
    u->line = line;
    u->listening = listening;
    u->opaque = opaque;
    u->release = timer_new_ms(QEMU_CLOCK_VIRTUAL, uart_release, u);
    u->uart = qemu_chardev_new(NULL, TYPE_CHARDEV_NULL, NULL, NULL,
                               &error_fatal);
    qemu_set_irq(line, 1);
    qemu_chr_fe_init(&u->chr, chr, &error_fatal);
    qemu_chr_fe_set_handlers(&u->chr, frame_can_receive, uart_receive,
                             uart_event, NULL, u, NULL, true);
    return u->uart;
}
