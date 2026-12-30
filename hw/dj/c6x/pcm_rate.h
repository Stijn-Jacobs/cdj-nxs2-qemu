/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Sound at one sample rate turned into a higher one, by the exact ratio of the
 * two: 44100 to 96000 Hz is 320 samples out for 147 in. */
#ifndef PCM_RATE_H
#define PCM_RATE_H

#include <stdint.h>

#define PCM_RATE_TAPS   72      /* input samples each output sample is made of */

typedef struct {
    unsigned up, down;          /* the ratio, out : in, in lowest terms */
    unsigned lanes;
    unsigned phase;             /* of the next sample out, in 1/up of an input sample; up or more: it needs input first */
    unsigned at;                /* the newest frame of past */
    double *taps;               /* up rows of PCM_RATE_TAPS, newest sample first */
    double *past;               /* the last PCM_RATE_TAPS frames, twice over, so that a row of them is never split */
} pcm_rate;

/* -1 when `to` is not above `from`. */
int pcm_rate_init(pcm_rate *r, unsigned from, unsigned to, unsigned lanes);
void pcm_rate_free(pcm_rate *r);
/* Whether the next frame out needs one more frame in. */
int pcm_rate_due(const pcm_rate *r);
void pcm_rate_in(pcm_rate *r, const int32_t *frame);
void pcm_rate_out(pcm_rate *r, int32_t *frame);

#endif
