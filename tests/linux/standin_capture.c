/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * What the player reads from its sound card, for tests/linux/test_standin_capture.py:
 *
 *   standin_capture <format> <channels> <row args...> -- <step>...
 *
 * by steps: "p<n>:<v>" the mixer's DSP sends back n frames of v (left) and -v,
 * "r<n>" the player reads n frames, "o<n>" it reads them from a playback PCM,
 * "s<n>" from a second capture PCM. A read prints a line, equal frames together:
 * <frames>*<left>/<right>. The card itself gives 7.
 */
#include "../../linux/standin/kinds/alsa_capture.c"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>

static StandinRow row;
static int format;
static unsigned channels;
static char first, second, playback;

const StandinRow *standin_row(const char *kind)
{
    return &row;
}

int standin_arg(const StandinRow *r, const char *key, char *buf, size_t len)
{
    const char *p = strstr(r->args, key);

    if (!p || p[strlen(key)] != '=') {
        return 0;
    }
    p += strlen(key) + 1;
    snprintf(buf, len, "%.*s", (int)strcspn(p, " "), p);
    return 1;
}

void standin_log(const char *fmt, ...)
{
}

int standin_pcm_layout(void *pcm, unsigned *n)
{
    *n = channels;
    return format;
}

int snd_pcm_stream(void *pcm)
{
    return pcm != &playback;
}

const char *snd_pcm_name(void *pcm)
{
    return "null";
}

static void player_reads(void *pcm, long n)
{
    static uint8_t block[1 << 18];
    int bytes = format == FORMAT_S16_LE ? 2 : 4;
    int32_t v[2] = { 0, 0 }, last[2] = { 0, 0 };
    long same = 0;

    if (snd_pcm_readi(pcm, block, n) != n) {
        exit(1);
    }
    for (long i = 0; i < n; i++, same++) {
        for (int side = 0; side < 2; side++) {
            const uint8_t *p = block + (i * channels + side) * bytes;

            v[side] = bytes == 2 ? *(const int16_t *)p : *(const int32_t *)p;
        }
        if (same && memcmp(v, last, sizeof(v))) {
            printf("%ld*%d/%d ", same, last[0], last[1]);
            same = 0;
        }
        memcpy(last, v, sizeof(v));
    }
    printf("%ld*%d/%d\n", same, last[0], last[1]);
}

int main(int argc, char **argv)
{
    int i = 3;

    format = atoi(argv[1]);
    channels = atoi(argv[2]);
    for (; strcmp(argv[i], "--"); i++) {
        snprintf(row.args + strlen(row.args), sizeof(row.args) - strlen(row.args), "%s ", argv[i]);
    }
    while (++i < argc) {
        long n = atol(argv[i] + 1);

        if (argv[i][0] == 'p') {
            int32_t v = atoi(strchr(argv[i], ':') + 1), frame[2] = { v, -v };

            for (; n > 0; n--) {
                standin_capture_put((const uint8_t *)frame, sizeof(frame), 1);
            }
        } else {
            player_reads(argv[i][0] == 'r' ? &first : argv[i][0] == 's' ? &second : &playback, n);
        }
    }
    return 0;
}
