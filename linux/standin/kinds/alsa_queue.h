/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef STANDIN_ALSA_QUEUE_H
#define STANDIN_ALSA_QUEUE_H

#include <stddef.h>
#include <stdint.h>

/* Sound that the far end did not take yet. */
typedef struct {
    const char *name;           /* for the log */
    unsigned limit_ms;          /* the most that waits */
    size_t frame;               /* bytes of one */
    unsigned rate;
    uint8_t *buf;
    size_t at, have;            /* the bytes that wait are buf[at, at + have) */
    unsigned long lost;         /* frames that found no room */
} Queue;

void standin_queue_put(Queue *q, const void *frames, long n);
const uint8_t *standin_queue_head(const Queue *q);
void standin_queue_take(Queue *q, size_t bytes);
/* Lets go of all but the rest of a frame that is partly gone. */
void standin_queue_drop(Queue *q);
long standin_queue_frames(const Queue *q);

#define CATCH_BLOCK 1024
#define CATCH_TAPS 16
/* Room for what a block comes out as: a few frames held back come with it. */
#define CATCH_OUT (CATCH_BLOCK + CATCH_TAPS)

typedef struct {
    int32_t x[2 * (CATCH_BLOCK + 2 * CATCH_TAPS)];
    int at, have, phase;
} CatchUp;

/* Whether sound waits for the master's card: every output then plays its next
 * block faster. The player's audio thread sets and reads it. */
extern int standin_catching;

/* Before the first block that is played faster. */
void standin_catch_init(void);

/* A stereo block of at most CATCH_BLOCK frames through it, faster or as it is;
 * the frames that came out. */
long standin_catch_up(CatchUp *c, int faster, int is_float, const int32_t *in, long n, int32_t *out);

#endif
