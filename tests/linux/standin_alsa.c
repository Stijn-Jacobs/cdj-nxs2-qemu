/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The alsa kind's tap on the host, for tests/linux/test_standin_alsa.py:
 *
 *   standin_alsa <format> <channels of output 0> <of output 1> <row args...>
 *
 * format is 2 (S16_LE), 6 (S24_LE), 10 (S32_LE) or 14 (FLOAT_LE). Each line
 * of stdin is the output it is written to, then one frame of its samples, as
 * integers or for 14 as floats. A frame of output 0 prints its two tap
 * samples the same way; a frame of a later output is held for the next one.
 * A line "f <unit> <byte> <value>" sets a byte of that unit's sub-MCU frame
 * instead, opening its link; no link is open at the start.
 *
 *   standin_alsa card <blocks>
 *
 * writes a block to a sound card every 20 ms and prints what the card did
 * with each: a it took the block, r it refused it. A letter of <blocks> per
 * block: a takes it, r refuses it, x has run out before it, s stops the card
 * with a full buffer, which then refuses every block until it is restarted.
 */
#include "../../linux/standin/kinds/alsa.c"

#include <stdarg.h>
#include <stdio.h>

StandinRow standin_rows[STANDIN_MAX_ROWS];
int standin_nrows;

void standin_log(const char *fmt, ...)
{
    va_list ap;

    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
}

void standin_panel_post(const char *line)
{
    fputs(line, stdout);
}

static int frames[8][STANDIN_FRAME_MAX];

int standin_frame_byte(unsigned unit, unsigned at)
{
    return frames[unit][0] < 0 ? -1 : frames[unit][at];
}

const StandinRow *standin_row(const char *kind)
{
    return NULL;
}

int standin_arg(const StandinRow *row, const char *key, char *buf, size_t len)
{
    size_t klen = strlen(key);

    for (const char *p = row->args; *p; ) {
        size_t n = strcspn(p, " ");

        if (n > klen && !strncmp(p, key, klen) && p[klen] == '=') {
            snprintf(buf, len, "%.*s", (int)(n - klen - 1), p + klen + 1);
            return 1;
        }
        p += n;
        p += strspn(p, " ");
    }
    return 0;
}

unsigned long standin_arg_ul(const StandinRow *row, const char *key, unsigned long dflt)
{
    char v[32];

    return standin_arg(row, key, v, sizeof(v)) ? strtoul(v, NULL, 0) : dflt;
}

static void put(uint8_t *p, const char *word)
{
    float f;
    long long v;

    if (tap_format == FORMAT_FLOAT_LE) {
        f = strtof(word, NULL);
        memcpy(p, &f, sizeof(f));
        return;
    }
    v = strtoll(word, NULL, 0);
    for (unsigned b = 0; b < tap_bytes; b++, v >>= 8) {
        p[b] = (uint8_t)v;
    }
}

static void print(const uint8_t *p)
{
    float f;
    int64_t v = 0;

    if (tap_format == FORMAT_FLOAT_LE) {
        memcpy(&f, p, sizeof(f));
        printf("%g", f);
        return;
    }
    for (unsigned i = tap_bytes; i--;) {
        v = v << 8 | p[i];
    }
    printf("%lld", (long long)((int64_t)((uint64_t)v << (64 - 8 * tap_bytes)) >> (64 - 8 * tap_bytes)));
}

static char card;
static int card_stopped, card_dropped;

static long card_writei(void *pcm, const void *buf, unsigned long frames)
{
    if (card == 'x') {
        card = 'a';
        return -EPIPE;
    }
    card_stopped |= card == 's';
    return card_stopped || card == 'r' ? -EAGAIN : (long)frames;
}

int snd_pcm_recover(void *pcm, int err, int silent)
{
    return 0;
}

int snd_pcm_drop(void *pcm)
{
    card_dropped = 1;
    return 0;
}

int snd_pcm_prepare(void *pcm)
{
    card_stopped &= !card_dropped;
    card_dropped = 0;
    return 0;
}

static int card_run(const char *blocks)
{
    tap_writei = card_writei;
    for (; *blocks; blocks++) {
        card = *blocks;
        staged_frames = TAP_CHUNK;
        tap_flush();
        putchar(card_stopped || card == 'r' ? 'r' : 'a');
        usleep(20000);
    }
    putchar('\n');
    return 0;
}

int main(int argc, char **argv)
{
    StandinRow row = {0};
    uint8_t frame[16 * TAP_SAMPLE_MAX], out[2 * TAP_SAMPLE_MAX];
    char line[1024];
    int vu_mode = argc > 1 && !strcmp(argv[1], "vu");

    if (argc > 2 && !strcmp(argv[1], "card")) {
        return card_run(argv[2]);
    }
    argv += vu_mode;
    argc -= vu_mode;
    tap_format = atoi(argv[1]);
    output_channels[0] = atoi(argv[2]);
    output_channels[1] = atoi(argv[3]);
    tap_bytes = tap_format == 2 ? 2 : 4;
    tap_width = tap_format == 2 ? 16 : tap_format == 6 ? 24 : 32;
    tap_put_width = tap_format == FORMAT_S24_LE ? 32 : tap_width;
    for (int i = 4; i < argc; i++) {
        snprintf(row.args + strlen(row.args), sizeof(row.args) - strlen(row.args), "%s ", argv[i]);
    }
    for (int u = 0; u < 8; u++) {
        frames[u][0] = -1;
    }
    tap_mix(&row);
    tap_vu(&row);
    while (fgets(line, sizeof(line), stdin)) {
        unsigned o, unit;
        int at, val;
        char *word;

        if (line[0] == 'f') {
            sscanf(line + 1, "%u %i %i", &unit, &at, &val);
            if (frames[unit][0] < 0) {
                memset(frames[unit], 0, sizeof(frames[unit]));
            }
            frames[unit][at] = val;
            continue;
        }
        o = atoi(strtok(line, " \n"));
        word = strtok(NULL, " \n");

        for (unsigned c = 0; c < output_channels[o] && word; c++, word = strtok(NULL, " \n")) {
            put(frame + c * tap_bytes, word);
        }
        tap_gains();
        pairs_run(o, frame, 1, 1);
        if (o > 0) {
            hold(o, 1);
            continue;
        }
        if (vu_mode) {
            double peak[TAP_PAIRS_MAX], ml, mr;

            vu_levels(1, peak, &ml, &mr);
            for (unsigned p = 0; p < tap_pairs; p++) {
                printf("%g ", peak[p]);
            }
            printf("%g %g\n", ml, mr);
            continue;
        }
        tap_fill(out, frame, 1, 0, 1);
        print(out);
        putchar(' ');
        print(out + tap_bytes);
        putchar('\n');
    }
    return 0;
}
