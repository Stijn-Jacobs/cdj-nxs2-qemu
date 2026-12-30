/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 66AK2G multichannel audio port (SPRUHY8I 11.9), registers and slots only,
 * in TDM mode on clocks from outside.
 *
 * Time comes in as nanoseconds; both directions keep the slot they last
 * looked at, and k2g_mcasp_step takes one of them a slot further, so that DMA
 * can serve each slot before the next. Words go out through a shift register
 * the pins can be read from. What comes in is handed over ahead of time with
 * k2g_mcasp_feed, slot after slot, in each a word for every receiving
 * serializer from the lowest up; a frame that is not there whole is silence.
 *
 * Not here: burst and DIT mode, the clock dividers and the clock check, the
 * format units (a word is taken as it goes out, first bit on top), the two
 * CPU interrupts.
 */
#ifndef K2G_MCASP_CORE_H
#define K2G_MCASP_CORE_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#define K2G_MCASP_SERS      16
#define K2G_MCASP_FIFO      64          /* words */
#define K2G_MCASP_FEED      16384       /* words, a power of two */

enum { K2G_MCASP_TX, K2G_MCASP_RX };

enum {
    MCASP_PDIN = 0x1c, MCASP_GBLCTL = 0x44, MCASP_RGBLCTL = 0x60,
    MCASP_AFSRCTL = 0x6c, MCASP_RTDM = 0x78, MCASP_RSTAT = 0x80,
    MCASP_RSLOT = 0x84, MCASP_XGBLCTL = 0xa0, MCASP_AFSXCTL = 0xac,
    MCASP_XTDM = 0xb8, MCASP_XSTAT = 0xc0, MCASP_XSLOT = 0xc4,
    MCASP_SRCTL = 0x180,
    MCASP_WFIFOCTL = 0x1400, MCASP_WFIFOSTS = 0x1404,
    MCASP_RFIFOCTL = 0x1408, MCASP_RFIFOSTS = 0x140c,
};

typedef struct K2gMcaspDir {
    uint64_t seen;              /* slots since time 0 */
    bool started;               /* a frame has begun since the reset */
    bool error;                 /* a word was not there in time, or lost */
    unsigned level;             /* words waiting */
    uint32_t word[K2G_MCASP_FIFO + K2G_MCASP_SERS];
} K2gMcaspDir;

typedef struct K2gMcaspCore {
    uint32_t hz;                /* frames a second from outside, 0: none */
    uint32_t regs[0x300 / 4], fifo[2];
    K2gMcaspDir dir[2];
    uint32_t shift[K2G_MCASP_SERS];
    uint32_t feed[K2G_MCASP_FEED], fed, eaten;  /* counts, they run on */
    bool feeding;               /* this frame is there */
} K2gMcaspCore;

static inline void k2g_mcasp_reset(K2gMcaspCore *s)
{
    uint32_t hz = s->hz;

    memset(s, 0, sizeof(*s));
    s->hz = hz;
}

/* 2 to 32, or 0 in the modes that are not here */
static inline unsigned k2g_mcasp_slots(const K2gMcaspCore *s, unsigned d)
{
    unsigned n = s->regs[(d ? MCASP_AFSRCTL : MCASP_AFSXCTL) / 4] >> 7 & 0x1ff;

    return n >= 2 && n <= 32 ? n : 0;
}

/* Serializers of a direction: SRMOD is 1 for transmit, 2 for receive */
static inline unsigned k2g_mcasp_sers(const K2gMcaspCore *s, unsigned d)
{
    unsigned n = 0;

    for (unsigned i = 0; i < K2G_MCASP_SERS; i++) {
        n += (s->regs[MCASP_SRCTL / 4 + i] & 3) == d + 1;
    }
    return n;
}

/* The buffers are out of reset; with the state machine too, slots run */
static inline bool k2g_mcasp_clear(const K2gMcaspCore *s, unsigned d)
{
    return s->regs[MCASP_GBLCTL / 4] >> (d ? 2 : 10) & 1;
}

static inline bool k2g_mcasp_runs(const K2gMcaspCore *s, unsigned d)
{
    return k2g_mcasp_clear(s, d) && k2g_mcasp_slots(s, d) &&
           s->regs[MCASP_GBLCTL / 4] >> (d ? 3 : 11) & 1;
}

static inline bool k2g_mcasp_fifo_on(const K2gMcaspCore *s, unsigned d)
{
    return s->fifo[d] >> 16 & 1;
}

/* Whether the DMA is to be asked: room for, or a stock of, one event's words */
static inline bool k2g_mcasp_asks(const K2gMcaspCore *s, unsigned d)
{
    bool fifo = k2g_mcasp_fifo_on(s, d);
    unsigned sers = k2g_mcasp_sers(s, d), n = sers;

    if (!sers || !k2g_mcasp_clear(s, d)) {
        return false;
    }
    if (fifo && s->fifo[d] >> 8 & 0xff) {
        n = s->fifo[d] >> 8 & 0xff;
    }
    if (d == K2G_MCASP_RX) {
        return s->dir[d].level >= n;
    }
    return s->dir[d].level + n <= (fifo ? K2G_MCASP_FIFO : sers);
}

static inline uint32_t k2g_mcasp_pop(K2gMcaspDir *q)
{
    uint32_t v = q->word[0];

    if (!q->level) {
        return 0;
    }
    q->level--;
    memmove(q->word, q->word + 1, q->level * sizeof(q->word[0]));
    return v;
}

static inline void k2g_mcasp_push(K2gMcaspDir *q, unsigned room, uint32_t v)
{
    if (q->level < room) {
        q->word[q->level++] = v;
    } else {
        q->error = true;
    }
}

static inline unsigned k2g_mcasp_feed_room(const K2gMcaspCore *s)
{
    return K2G_MCASP_FEED - (s->fed - s->eaten);
}

static inline void k2g_mcasp_feed(K2gMcaspCore *s, uint32_t v)
{
    if (k2g_mcasp_feed_room(s)) {
        s->feed[s->fed++ % K2G_MCASP_FEED] = v;
    }
}

static inline unsigned k2g_mcasp_room(const K2gMcaspCore *s, unsigned d)
{
    return k2g_mcasp_fifo_on(s, d) ? K2G_MCASP_FIFO : k2g_mcasp_sers(s, d);
}

/* The data port: every address is the next serializer's word */
static inline uint32_t k2g_mcasp_port_read(K2gMcaspCore *s)
{
    return k2g_mcasp_pop(&s->dir[K2G_MCASP_RX]);
}

static inline void k2g_mcasp_port_write(K2gMcaspCore *s, uint32_t v)
{
    if (k2g_mcasp_clear(s, K2G_MCASP_TX)) {
        k2g_mcasp_push(&s->dir[K2G_MCASP_TX],
                       k2g_mcasp_room(s, K2G_MCASP_TX), v);
    }
}

static inline uint64_t k2g_mcasp_slot_at(const K2gMcaspCore *s, unsigned d,
                                         uint64_t ns)
{
    return (unsigned __int128)ns * s->hz * k2g_mcasp_slots(s, d) / 1000000000;
}

/* One slot on, if now is past its start. False: nothing left to do. */
static inline bool k2g_mcasp_step(K2gMcaspCore *s, unsigned d, uint64_t now)
{
    K2gMcaspDir *q = &s->dir[d];
    unsigned slots = k2g_mcasp_slots(s, d), sers = k2g_mcasp_sers(s, d), slot;
    uint32_t active = s->regs[(d ? MCASP_RTDM : MCASP_XTDM) / 4];

    if (!s->hz || !k2g_mcasp_runs(s, d) ||
        q->seen >= k2g_mcasp_slot_at(s, d, now)) {
        return false;
    }
    slot = ++q->seen % slots;
    if (!q->started) {
        q->started = slot == 0;
        if (d == K2G_MCASP_RX || !q->started) {
            return true;                /* nothing received yet */
        }
    }
    if (d == K2G_MCASP_RX) {
        /* the slot before this one is complete */
        unsigned done = (slot + slots - 1) % slots;

        if (done == 0) {
            s->feeding = sers && s->fed - s->eaten >= sers * slots;
        }
        for (unsigned i = 0; i < sers; i++) {
            uint32_t v = s->feeding ? s->feed[s->eaten++ % K2G_MCASP_FEED] : 0;

            if (active >> done & 1) {
                k2g_mcasp_push(q, k2g_mcasp_room(s, d), v);
            }
        }
        return true;
    }
    memset(s->shift, 0, sizeof(s->shift));
    if (active >> slot & 1) {
        q->error |= q->level < sers;
        for (unsigned i = 0; i < K2G_MCASP_SERS; i++) {
            if ((s->regs[MCASP_SRCTL / 4 + i] & 3) == 1) {
                s->shift[i] = k2g_mcasp_pop(q);
            }
        }
    }
    return true;
}

/* The pins: both frame syncs, high for one half of the frame, which begins
 * with the edge AFSxCTL names, and the data that goes out. The other clocks
 * read 0. After k2g_mcasp_step has come up to now. */
static inline uint32_t k2g_mcasp_pins(const K2gMcaspCore *s, uint64_t now)
{
    uint32_t v = 0;

    if (!s->hz) {
        return 0;
    }
    for (unsigned d = 0; d < 2; d++) {
        uint32_t ctl = s->regs[(d ? MCASP_AFSRCTL : MCASP_AFSXCTL) / 4];
        bool second = (unsigned __int128)now * s->hz * 2 / 1000000000 & 1;

        v |= (uint32_t)(second == (ctl & 1)) << (d ? 31 : 28);
    }
    if (s->dir[K2G_MCASP_TX].started) {
        uint64_t bit = (unsigned __int128)now * s->hz *
                       k2g_mcasp_slots(s, K2G_MCASP_TX) * 32 / 1000000000;

        for (unsigned i = 0; i < K2G_MCASP_SERS; i++) {
            v |= (s->shift[i] >> (31 - bit % 32) & 1) << i;
        }
    }
    return v;
}

static inline uint32_t k2g_mcasp_read(const K2gMcaspCore *s, uint32_t off,
                                      uint64_t now)
{
    unsigned d = off < MCASP_XGBLCTL;
    const K2gMcaspDir *q = &s->dir[d];

    switch (off) {
    case 0x00: return 0x44300a02;
    case MCASP_PDIN: return k2g_mcasp_pins(s, now);
    case MCASP_GBLCTL: case MCASP_RGBLCTL: case MCASP_XGBLCTL:
        return s->regs[MCASP_GBLCTL / 4];
    case MCASP_XSTAT: case MCASP_RSTAT: {
        /* the buffer is empty, or a slot's words are in it */
        bool data = k2g_mcasp_clear(s, d) && k2g_mcasp_sers(s, d) &&
                    (d ? q->level > 0 : q->level < k2g_mcasp_sers(s, d));

        return q->error * 0x101u | (uint32_t)data << 5;
    }
    case MCASP_XSLOT: case MCASP_RSLOT:
        return q->started ? q->seen % k2g_mcasp_slots(s, d) : 0;
    case MCASP_WFIFOCTL: case MCASP_RFIFOCTL:
        return s->fifo[off == MCASP_RFIFOCTL];
    case MCASP_WFIFOSTS: case MCASP_RFIFOSTS:
        d = off == MCASP_RFIFOSTS;
        return k2g_mcasp_fifo_on(s, d) ? s->dir[d].level : 0;
    }
    return off < sizeof(s->regs) ? s->regs[off / 4] : 0;
}

static inline void k2g_mcasp_write(K2gMcaspCore *s, uint32_t off, uint32_t val,
                                   uint64_t now)
{
    uint32_t *gbl = &s->regs[MCASP_GBLCTL / 4];
    uint32_t mask = off == MCASP_RGBLCTL ? 0x1f :
                    off == MCASP_XGBLCTL ? 0x1f00 : 0x1f1f;

    switch (off) {
    case MCASP_GBLCTL: case MCASP_RGBLCTL: case MCASP_XGBLCTL:
        if (!s->hz) {
            return;                     /* no clock latches it */
        }
        for (unsigned d = 0; d < 2; d++) {
            bool ran = k2g_mcasp_runs(s, d);

            if (d) {
                *gbl = (*gbl & ~mask) | (val & mask);
            } else {
                *gbl = (*gbl & ~(mask & 0x1f00)) | (val & mask & 0x1f00);
            }
            if (!k2g_mcasp_clear(s, d)) {
                s->dir[d].level = 0;
            }
            if (!ran && k2g_mcasp_runs(s, d)) {
                s->dir[d].seen = k2g_mcasp_slot_at(s, d, now);
                s->dir[d].started = false;
                if (d) {
                    s->eaten = s->fed;  /* cut off anywhere in a frame */
                }
            }
        }
        return;
    case MCASP_XSTAT: case MCASP_RSTAT:
        if (val & 1) {
            s->dir[off == MCASP_RSTAT].error = false;
        }
        return;
    case MCASP_WFIFOCTL: case MCASP_RFIFOCTL: {
        unsigned d = off == MCASP_RFIFOCTL;

        if (!(val >> 16 & 1)) {
            s->dir[d].level = 0;        /* switching it off empties it */
        }
        s->fifo[d] = val & 0x1ffff;
        return;
    }
    case 0x00: case MCASP_PDIN: case MCASP_XSLOT: case MCASP_RSLOT:
        return;
    }
    if (off < sizeof(s->regs)) {
        s->regs[off / 4] = val;
    }
}

#endif
