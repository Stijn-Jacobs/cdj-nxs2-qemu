/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * A STAND-IN for the DJM-850's USB chip, a Blackfin: not a model of it, and
 * nothing of its program runs. It says what the main 78K0R's program waits for
 * at its start, no more, so that the start can be followed beyond that chip.
 * What a mixer does with it is done "with a stand-in for the USB chip".
 *
 * Read in the main program: P1.7 low lets the next byte of the boot stream
 * go; then messages on UART3, F4 length command ... sum F5, each taken with 71
 * or refused with 75. Before a question P1.6 is low; it goes high for the
 * answer, P1.5 follows, and after the main chip's 71 both go low again
 * (0x56337, 0x56614). Two questions have an answer: 03 gets 16, 06 gets 17 with
 * the chip's version. Every other message is only taken, and counted.
 *
 * Inferred: the version is the one the update names, and the answer waits for
 * P1.5.
 */
#ifndef USB_STANDIN_H
#define USB_STANDIN_H

#include <stdint.h>
#include <string.h>

typedef struct usb_standin {
    int      on;
    uint16_t version;
    /* the boot stream: blocks of a 16-byte head, then its bytes unless it
     * only fills; the last one is marked */
    uint8_t  head[16];
    unsigned head_len, booted;
    uint32_t skip;
    /* the talk after it */
    uint8_t  in[128], out[16];
    unsigned in_len, out_len, out_at;
    int      ack;               /* 71 or 75 to send, 0 for none */
    int      ready;             /* P1.6: an answer waits, or is not taken yet */
    unsigned questions, taken, refused;
    uint8_t  last;              /* the last command without an answer */
} usb_standin;

/* P1.1 low: the chip is in reset. */
static inline void usb_standin_reset(usb_standin *u)
{
    *u = (usb_standin){ .on = u->on, .version = u->version };
}

/* A byte of the boot stream. */
static inline void usb_standin_boot(usb_standin *u, uint8_t val)
{
    uint32_t len;

    if (u->booted) {
        return;
    }
    if (u->skip) {
        u->skip--;
    } else {
        u->head[u->head_len++] = val;
        if (u->head_len < 16) {
            return;
        }
        u->head_len = 0;
        len = u->head[8] | u->head[9] << 8 | u->head[10] << 16 | (uint32_t)u->head[11] << 24;
        u->skip = u->head[1] & 0x01 ? 0 : len;
    }
    u->booted = !u->skip && !u->head_len && u->head[1] & 0x80;
}

static inline uint8_t usb_standin_sum(const uint8_t *msg)
{
    uint8_t sum = 0;

    for (unsigned i = 1; i < msg[1]; i++) {
        sum += msg[i];
    }
    return sum & 0x7F;
}

static inline void usb_standin_answer(usb_standin *u, uint8_t cmd, const uint8_t *data,
                                      unsigned len)
{
    u->out[0] = 0xF4;
    u->out[1] = 3 + len;
    u->out[2] = cmd;
    memcpy(u->out + 3, data, len);
    u->out[3 + len] = usb_standin_sum(u->out);
    u->out[4 + len] = 0xF5;
    u->out_len = 5 + len;
    u->out_at = 0;
    u->ready = 1;
    u->questions++;
}

/* A byte from the main chip's UART3. */
static inline void usb_standin_byte(usb_standin *u, uint8_t val)
{
    const uint8_t version[2] = { u->version >> 8, u->version & 0xFF };

    if (!u->booted) {
        return;
    }
    if (u->in_len == 0) {
        if (val == 0xF4) {
            u->in[u->in_len++] = val;
        } else if (val == 0x71 && u->ready && u->out_at == u->out_len) {
            u->ready = 0;
        } else if (val == 0x75 && u->ready) {
            u->out_at = 0;      /* once more */
        }
        return;
    }
    u->in[u->in_len++] = val;
    if (u->in_len < 5 || u->in_len < u->in[1] + 2u) {
        return;
    }
    u->in_len = 0;
    if (u->in[1] < 3 || val != 0xF5 || u->in[u->in[1]] != usb_standin_sum(u->in)) {
        u->ack = 0x75;
        u->refused++;
        return;
    }
    u->ack = 0x71;
    if (u->in[1] == 3 && u->in[2] == 0x03) {
        usb_standin_answer(u, 0x16, NULL, 0);
    } else if (u->in[1] == 3 && u->in[2] == 0x06) {
        usb_standin_answer(u, 0x17, version, 2);
    } else {
        u->taken++;
        u->last = u->in[2];
    }
}

/* The next byte for the main chip, -1 for none; p15 is the level of P1.5. */
static inline int usb_standin_next(usb_standin *u, int p15)
{
    int val = u->ack;

    if (val) {
        u->ack = 0;
        return val;
    }
    return u->ready && p15 && u->out_at < u->out_len ? u->out[u->out_at++] : -1;
}

/* What it makes of the pins of P1: P1.7 low, P1.6 its own. */
static inline uint8_t usb_standin_pins(const usb_standin *u, uint8_t pins)
{
    return (pins & 0x3F) | (u->ready && !u->ack ? 0x40 : 0);
}

#endif
