/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * What the alsa kind does when its sound cannot go on at once: it waits in a
 * Queue, and a CatchUp plays the outputs a little faster until none waits.
 *
 * A host that is busy for a moment lets the card run dry, and then all the
 * sound of that moment comes at once, more than the card has room for. Thrown
 * away it would be missing from the music, and kept it would leave the player
 * that much later for good.
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "../standin.h"
#include "alsa_queue.h"

/* One frame in 257 is made up for: 0.4 %, or 7 cents. */
#define CATCH_STEPS 256
#define CATCH_BEFORE (CATCH_TAPS / 2 - 1)
#define CATCH_AFTER (CATCH_TAPS / 2)
#define CATCH_ONE (1 << 30)

int standin_catching;

static size_t queue_limit(const Queue *q)
{
    return (size_t)q->rate * q->limit_ms / 1000 * q->frame;
}

void standin_queue_put(Queue *q, const void *frames, long n)
{
    size_t limit = queue_limit(q), bytes = n * q->frame, room;

    if (!q->buf && !(q->buf = malloc(2 * limit))) {
        q->lost += n;
        return;
    }
    room = q->have < limit ? (limit - q->have) / q->frame * q->frame : 0;
    if (bytes > room) {
        if (!q->lost) {
            standin_log("standin %s: %u ms of sound wait, the rest is lost (said once)\n", q->name, q->limit_ms);
        }
        q->lost += (bytes - room) / q->frame;
        bytes = room;
    }
    if (q->at + q->have + bytes > 2 * limit) {
        memmove(q->buf, q->buf + q->at, q->have);
        q->at = 0;
    }
    memcpy(q->buf + q->at + q->have, frames, bytes);
    q->have += bytes;
}

const uint8_t *standin_queue_head(const Queue *q)
{
    return q->buf + q->at;
}

void standin_queue_take(Queue *q, size_t bytes)
{
    q->at += bytes;
    q->have -= bytes;
    if (!q->have) {
        q->at = 0;
    }
}

void standin_queue_drop(Queue *q)
{
    q->have %= q->frame;
}

long standin_queue_frames(const Queue *q)
{
    return q->frame ? (long)(q->have / q->frame) : 0;
}

/* A windowed sinc for each 256th of a frame. At 0 it is the frame itself, so
 * the catching up begins and ends there without a step in the sound. */
static int32_t catch_int[CATCH_STEPS][CATCH_TAPS];
static float catch_float[CATCH_STEPS][CATCH_TAPS];

void standin_catch_init(void)
{
    for (int p = 0; p < CATCH_STEPS; p++) {
        double h[CATCH_TAPS], sum = 0;

        for (int k = 0; k < CATCH_TAPS; k++) {
            double t = k - CATCH_BEFORE - (double)p / CATCH_STEPS, w = cos(M_PI * t / CATCH_TAPS);

            h[k] = p ? sin(M_PI * t) / (M_PI * t) * w * w : k == CATCH_BEFORE;
            sum += h[k];
        }
        for (int k = 0; k < CATCH_TAPS; k++) {
            catch_float[p][k] = (float)(h[k] / sum);
            catch_int[p][k] = (int32_t)lrint(h[k] / sum * CATCH_ONE);
        }
    }
}

/* One sample, `step` 256ths of a frame past x[0], of every second one. */
static int32_t catch_sample(const int32_t *x, int is_float, int step)
{
    int64_t sum = 0;
    float f = 0, v;
    int32_t bits;

    if (!step) {
        return x[0];
    }
    x -= 2 * CATCH_BEFORE;
    if (is_float) {
        for (int k = 0; k < CATCH_TAPS; k++) {
            memcpy(&v, x + 2 * k, 4);
            f += v * catch_float[step][k];
        }
        memcpy(&bits, &f, 4);
        return bits;
    }
    for (int k = 0; k < CATCH_TAPS; k++) {
        sum += (int64_t)x[2 * k] * catch_int[step][k] >> 2;
    }
    sum >>= 28;
    return sum > INT32_MAX ? INT32_MAX : sum < INT32_MIN ? INT32_MIN : (int32_t)sum;
}

long standin_catch_up(CatchUp *c, int faster, int is_float, const int32_t *in, long n, int32_t *out)
{
    const size_t frame = 2 * sizeof(*in);
    long done = 0;
    int keep;

    if (!c->have) {
        /* Silence before the first frame. */
        c->at = c->have = CATCH_BEFORE;
    }
    memcpy(c->x + 2 * c->have, in, n * frame);
    c->have += n;
    while (c->at < c->have) {
        /* Faster is begun and left on a whole frame only. */
        if (!c->phase && !faster) {
            memcpy(out + 2 * done, c->x + 2 * c->at, frame);
        } else if (c->at + CATCH_AFTER < c->have) {
            for (int i = 0; i < 2; i++) {
                out[2 * done + i] = catch_sample(c->x + 2 * c->at + i, is_float, c->phase);
            }
            c->phase = (c->phase + 1) % CATCH_STEPS;
            c->at += !c->phase;
        } else {
            break;
        }
        done++;
        c->at++;
    }
    keep = c->at - CATCH_BEFORE;
    memmove(c->x, c->x + 2 * keep, (c->have - keep) * frame);
    c->have -= keep;
    c->at = CATCH_BEFORE;
    return done;
}
