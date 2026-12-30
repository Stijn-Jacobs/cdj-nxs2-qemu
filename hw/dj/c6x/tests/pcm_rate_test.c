/* SPDX-License-Identifier: GPL-2.0-or-later */
/* pcm_rate.c from 44.1 to 96 kHz: tones keep their level, what the conversion
 * adds is far below them, and the count of frames in is exact after an hour. */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

#include "../pcm_rate.h"

#define FROM    44100
#define TO      96000
#define LANES   8
#define N       96000           /* one second out: whole periods of every whole frequency */

static double out[N];
static int bad;

static double level(double f)
{
    double re = 0, im = 0;

    for (int n = 0; n < N; n++) {
        re += out[n] * cos(2 * M_PI * f * n / TO);
        im += out[n] * sin(2 * M_PI * f * n / TO);
    }
    return 20 * log10(2 * hypot(re, im) / N + 1e-12);
}

static void check(int ok, const char *what, double f, double got)
{
    printf("%s %s %.0f Hz: %.3f\n", ok ? "PASS" : "FAIL", what, f, got);
    bad |= !ok;
}

/* One tone at half scale on the last lane; the others must stay silent. */
static void tone(double f, double loss)
{
    pcm_rate r;
    int32_t frame[LANES] = { 0 }, silent = 0;
    double sum = 0, rest, worst = -999;
    long in = 0;

    if (pcm_rate_init(&r, FROM, TO, LANES))
        exit(2);
    for (int n = -4800; n < N; n++) {
        if (pcm_rate_due(&r)) {
            for (int c = 0; c < LANES; c++)
                frame[c] = 0;
            frame[LANES - 1] = lrint(0.5 * 2147483648.0 * sin(2 * M_PI * f * in++ / FROM));
            pcm_rate_in(&r, frame);
        }
        pcm_rate_out(&r, frame);
        for (int c = 0; c < LANES - 1; c++)
            silent |= frame[c];
        if (n >= 0)
            out[n] = frame[LANES - 1] / 1073741824.0;
    }
    pcm_rate_free(&r);
    check(fabs(level(f)) < loss, "level in dB of", f, level(f));
    /* the images that a 96 kHz signal can hold */
    for (int k = 1; k < 3; k++)
        for (int s = -1; s < 2; s += 2)
            if (k * FROM + s * f < TO / 2)
                worst = fmax(worst, level(k * FROM + s * f));
    check(worst < -100, "loudest image in dB of", f, worst);
    for (int n = 0; n < N; n++)
        sum += out[n] * out[n];
    rest = sum * 2 / N - pow(10, level(f) / 10);
    check(rest < 1e-10, "everything but the tone in dB, of", f, 10 * log10(fmax(rest, 1e-20)));
    check(!silent, "the other lanes silent beside", f, 0);
}

int main(void)
{
    pcm_rate r;
    int32_t frame[LANES] = { 1 << 30 };
    unsigned long in = 0;
    double t;

    tone(1000, 0.01);
    tone(15000, 0.01);
    tone(19000, 0.1);
    if (!pcm_rate_init(&r, TO, FROM, 2) || !pcm_rate_init(&r, TO, TO, 2))
        check(0, "refuses to go down from", TO, 0);
    if (pcm_rate_init(&r, FROM, TO, LANES))
        return 2;
    for (unsigned long n = 0; n < 3600ul * TO; n++) {
        if (pcm_rate_due(&r)) {
            r.phase -= r.up;    /* only the count, no samples */
            in++;
        }
        r.phase += r.down;
    }
    check(in == 3600ul * FROM, "an hour's frames in at", FROM, in);
    t = clock();
    for (int n = 0; n < 10 * TO; n++) {
        if (pcm_rate_due(&r))
            pcm_rate_in(&r, frame);
        pcm_rate_out(&r, frame);
        frame[0] = n;
    }
    printf("%.4f of a core for %d lanes\n", (clock() - t) / CLOCKS_PER_SEC / 10, LANES);
    pcm_rate_free(&r);
    return bad;
}
