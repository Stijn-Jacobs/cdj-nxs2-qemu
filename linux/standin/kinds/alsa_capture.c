/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * What the player reads from its sound card. Arg of the alsa row:
 *
 *   capture=dsp   the first capture PCM named pcm= that the player reads gets a
 *                 stereo pair of the mixer's DSP program (alsa.c's dsp=), which
 *                 comes last in the frames it sends back: a player whose mixer is
 *                 on that DSP records the mix from there. Without the program, or
 *                 before it answers, the capture is silent, as the null PCM is
 *
 * The player reads a block, then writes one, on the same thread, and the DSP
 * sends a frame back for each it gets. So what waits here and what is on its way
 * there and back add up to the same number of frames, CAPTURE_LEAD: that is how
 * far the captured sound is behind the decks. A block the DSP is too late for is
 * silent, and when it has caught up what is over the lead is dropped, so that the
 * capture does not stay later than that.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <string.h>

#include "alsa_capture.h"
#include "alsa_side.h"

#define CAPTURE_LEAD 2048       /* frames, 46 ms */
#define CAPTURE_RING 4096       /* a power of two */
#define CAPTURE_REPORT 441000   /* frames, 10 s */

#define PCM_STREAM_CAPTURE 1
#define FORMAT_S16_LE 2
#define FORMAT_S24_LE 6
#define FORMAT_S32_LE 10

static int32_t capture_ring[CAPTURE_RING][2];
static unsigned capture_in, capture_out;        /* frames ever put in and taken out */
static int begun;
static unsigned long silent, dropped;

static struct {
    void *pcm;
    int format;
    unsigned channels;
} captured;

int standin_capture_dsp(const StandinRow *row)
{
    char arg[8];

    return row && standin_arg(row, "capture", arg, sizeof(arg)) && !strcmp(arg, "dsp");
}

static void capture_frame(int32_t left, int32_t right)
{
    capture_ring[capture_in % CAPTURE_RING][0] = left;
    capture_ring[capture_in++ % CAPTURE_RING][1] = right;
    if (capture_in - capture_out > CAPTURE_LEAD) {
        capture_out++;
        dropped++;
    }
}

void standin_capture_put(const uint8_t *frames, size_t stride, long n)
{
    int32_t pair[2];

    while (!begun && capture_in < CAPTURE_LEAD) {
        capture_frame(0, 0);
    }
    begun = 1;
    for (; n > 0; n--, frames += stride) {
        memcpy(pair, frames, sizeof(pair));
        capture_frame(pair[0], pair[1]);
    }
}

static int is_captured(void *pcm)
{
    static int (*stream)(void *);
    static const char *(*name)(void *);
    const StandinRow *row;
    char want[64];

    if (captured.pcm) {
        return captured.pcm == pcm;
    }
    row = standin_row("alsa");
    if (!standin_capture_dsp(row)) {
        return 0;
    }
    if (!stream) {
        stream = dlsym(RTLD_DEFAULT, "snd_pcm_stream");
        name = dlsym(RTLD_DEFAULT, "snd_pcm_name");
    }
    if (stream(pcm) != PCM_STREAM_CAPTURE || !standin_arg(row, "pcm", want, sizeof(want)) || strcmp(name(pcm), want)) {
        return 0;
    }
    captured.pcm = pcm;
    captured.format = standin_pcm_layout(pcm, &captured.channels);
    standin_log("standin capture: %u channels of format %d from the mixer's DSP\n", captured.channels, captured.format);
    return 1;
}

static void capture_fill(void *buf, long frames)
{
    static long reported;
    unsigned bytes = captured.format == FORMAT_S16_LE ? 2 : 4;
    int shift = captured.format == FORMAT_S16_LE ? 16 : captured.format == FORMAT_S24_LE ? 8 : 0;

    if (captured.channels < 2 || (shift == 0 && captured.format != FORMAT_S32_LE)) {
        return;
    }
    for (long i = 0; i < frames; i++) {
        int have = capture_out != capture_in;

        for (unsigned side = 0; side < 2; side++) {
            int32_t v = have ? capture_ring[capture_out % CAPTURE_RING][side] >> shift : 0;

            memcpy((uint8_t *)buf + (i * captured.channels + side) * bytes, &v, bytes);
        }
        capture_out += have;
        silent += begun && !have;
    }
    reported += frames;
    if (reported >= CAPTURE_REPORT) {
        standin_log("standin capture: %u frames wait, %lu were silent, %lu dropped\n", capture_in - capture_out, silent, dropped);
        reported = 0;
    }
}

long snd_pcm_readi(void *pcm, void *buf, unsigned long size)
{
    static long (*real)(void *, void *, unsigned long);
    long ret;

    if (!real) {
        real = dlsym(RTLD_NEXT, "snd_pcm_readi");
    }
    ret = real(pcm, buf, size);
    if (ret > 0 && is_captured(pcm)) {
        capture_fill(buf, ret);
    }
    return ret;
}
