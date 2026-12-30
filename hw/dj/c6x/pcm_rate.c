/* SPDX-License-Identifier: GPL-2.0-or-later */
/* A polyphase low pass (pcm_rate.h): the input with up - 1 zeros after every
 * sample, through one windowed sinc, of which only each down-th sample is
 * worked out. The phase is a whole number, so the ratio never drifts. */
#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "pcm_rate.h"

/* The Kaiser window's shape for a stop band 100 dB down. With 72 taps at
 * 44.1 kHz the step from pass to stop is then 4 kHz wide, 20 to 24 kHz. */
#define KAISER_BETA     10.06

static double bessel_i0(double x)
{
    double sum = 1, term = 1;

    for (int k = 1; term > sum * 1e-17; k++) {
        term *= x / (2 * k) * (x / (2 * k));
        sum += term;
    }
    return sum;
}

int pcm_rate_init(pcm_rate *r, unsigned from, unsigned to, unsigned lanes)
{
    unsigned a = to, b = from;

    if (!from || to <= from || !lanes)
        return -1;
    while (b) {
        unsigned t = a % b;

        a = b;
        b = t;
    }
    *r = (pcm_rate){ .up = to / a, .down = from / a, .lanes = lanes };
    r->phase = r->up;
    r->taps = malloc(sizeof(double) * r->up * PCM_RATE_TAPS);
    r->past = calloc(2 * PCM_RATE_TAPS * lanes, sizeof(double));
    if (!r->taps || !r->past) {
        pcm_rate_free(r);
        return -1;
    }
    for (unsigned p = 0; p < r->up; p++) {
        double *row = r->taps + p * PCM_RATE_TAPS, sum = 0;

        for (unsigned k = 0; k < PCM_RATE_TAPS; k++) {
            /* from the middle of the filter, in input samples */
            double t = k + (double)p / r->up - PCM_RATE_TAPS / 2.0;
            double x = 2 * t / PCM_RATE_TAPS;

            row[k] = (t ? sin(M_PI * t) / (M_PI * t) : 1) * bessel_i0(KAISER_BETA * sqrt(fmax(0, 1 - x * x)));
            sum += row[k];
        }
        /* each phase alike at 0 Hz, or a steady input would ripple */
        for (unsigned k = 0; k < PCM_RATE_TAPS; k++)
            row[k] /= sum;
    }
    return 0;
}

void pcm_rate_free(pcm_rate *r)
{
    free(r->taps);
    free(r->past);
    r->taps = r->past = NULL;
}

int pcm_rate_due(const pcm_rate *r)
{
    return r->phase >= r->up;
}

void pcm_rate_in(pcm_rate *r, const int32_t *frame)
{
    r->at = (r->at ? r->at : PCM_RATE_TAPS) - 1;
    for (unsigned c = 0; c < r->lanes; c++)
        r->past[r->at * r->lanes + c] = r->past[(r->at + PCM_RATE_TAPS) * r->lanes + c] = frame[c];
    r->phase -= r->up;
}

void pcm_rate_out(pcm_rate *r, int32_t *frame)
{
    const double *row = r->taps + r->phase * PCM_RATE_TAPS, *past = r->past + r->at * r->lanes;
    double sum[r->lanes];

    memset(sum, 0, sizeof(sum));
    for (unsigned k = 0; k < PCM_RATE_TAPS; k++, past += r->lanes)
        for (unsigned c = 0; c < r->lanes; c++)
            sum[c] += row[k] * past[c];
    /* the curve between two full-scale samples can pass full scale */
    for (unsigned c = 0; c < r->lanes; c++)
        frame[c] = lrint(fmin(fmax(sum[c], INT32_MIN), INT32_MAX));
    r->phase += r->down;
}
