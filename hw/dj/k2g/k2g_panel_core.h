/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The front panel of a 66AK2G mixer as the main chip sees it: an SPI slave
 * that raises a pin when it wants an exchange. One frame then goes each way.
 * The last halfword of a frame is the inverted 16-bit sum of the bytes before
 * it, little endian, or of the halfwords before it with the carries added
 * back in (the DJM-A9's second panel); some models also want 0x1234 at a fixed
 * place. What is in the frame besides differs per model and is the caller's.
 */
#ifndef K2G_PANEL_CORE_H
#define K2G_PANEL_CORE_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define K2G_PANEL_MAX       512
#define K2G_PANEL_MARK      0x1234

typedef struct K2gPanelCore {
    unsigned len;                       /* bytes in a frame, checksum included */
    bool words;                         /* sent and summed by halfwords */
    unsigned mark;                      /* where 0x1234 goes, 0 for nowhere */
    unsigned mark_in;                   /* where the main chip's frame has it,
                                         * 0 for the same place */
    uint8_t state[K2G_PANEL_MAX];       /* what the panel has to report */
    uint16_t answer[16];                /* what the panel adds to its first
                                         * halfword once the main chip has set
                                         * the bit of that number in its own */

    uint8_t out[K2G_PANEL_MAX], in[K2G_PANEL_MAX];
    uint8_t shown[K2G_PANEL_MAX];       /* the last good frame that came in */
    unsigned pos;
    uint32_t good, bad, cut;            /* frames in: right, wrong, not whole */
} K2gPanelCore;

static inline uint16_t k2g_panel_sum(const uint8_t *frame, unsigned len,
                                     bool words)
{
    uint32_t sum = 0;

    for (unsigned i = 0; i < len - 2; i++) {
        sum += frame[i] << (words && i % 2 ? 8 : 0);
    }
    while (words && sum >> 16) {
        sum = (sum & 0xffff) + (sum >> 16);
    }
    return ~sum;
}

/* A frame of the main chip's */
static inline bool k2g_panel_right(const K2gPanelCore *s, const uint8_t *f)
{
    unsigned mark = s->mark_in ? s->mark_in : s->mark;

    if (mark && (f[mark] | f[mark + 1] << 8) != K2G_PANEL_MARK) {
        return false;
    }
    return (f[s->len - 2] | f[s->len - 1] << 8) ==
           k2g_panel_sum(f, s->len, s->words);
}

/* The request goes up: a new frame, whatever became of the last. */
static inline void k2g_panel_begin(K2gPanelCore *s)
{
    uint16_t sum;

    if (s->pos && s->pos < s->len) {
        s->cut++;
    }
    s->pos = 0;
    memcpy(s->out, s->state, s->len);
    for (unsigned bit = 0; bit < 16; bit++) {
        if (s->shown[bit / 8] >> bit % 8 & 1) {
            s->out[0] |= s->answer[bit] & 0xff;
            s->out[1] |= s->answer[bit] >> 8;
        }
    }
    if (s->mark) {
        s->out[s->mark] = K2G_PANEL_MARK & 0xff;
        s->out[s->mark + 1] = K2G_PANEL_MARK >> 8;
    }
    sum = k2g_panel_sum(s->out, s->len, s->words);
    s->out[s->len - 2] = sum & 0xff;
    s->out[s->len - 1] = sum >> 8;
}

/* One byte each way. After the frame, and before the first, the line is low. */
static inline uint8_t k2g_panel_byte(K2gPanelCore *s, uint8_t in)
{
    uint8_t out;

    if (s->pos >= s->len) {
        return 0;
    }
    out = s->out[s->pos];
    s->in[s->pos++] = in;
    if (s->pos == s->len) {
        if (k2g_panel_right(s, s->in)) {
            memcpy(s->shown, s->in, s->len);
            s->good++;
        } else {
            s->bad++;
        }
    }
    return out;
}

#endif
