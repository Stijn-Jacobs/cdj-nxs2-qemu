/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The side outputs of linux/standin/kinds/alsa_side.c over the cards of
 * standin_side_real.c, in simulated time, for tests/linux/test_standin_side.py:
 *
 *   standin_side pick <format> <channels> <name> <row args...>
 *
 * the player opens <name> and writes 2048 frames whose sample is 100 times
 * the channel plus 1 (as a float, over 1000); prints the card, its format and
 * the first frame heard on it that is not silence, or nothing.
 *
 *   standin_side run <seconds> <tap ppm> <side ppm> [<from> <to> | absent]
 *
 * the player writes blocks of 64 frames in real time to the master and the
 * headphones, on cards whose clocks are that far off; from <from> to <to> the
 * headphones' card stands still, or its card cannot be opened. Prints how far
 * the headphones' queue was from the tap's at most after 10 s (outside the
 * stop and the 70 s after it) and at the end, the underruns after 10 s, how
 * often the card was started, and the largest step between two samples of a
 * slow ramp heard in the seconds after the start.
 */
#include <math.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdlib.h>
#include <time.h>

static double fake_time = 1000;

static int fake_clock(int id, struct timespec *ts)
{
    ts->tv_sec = (time_t)fake_time;
    ts->tv_nsec = (long)((fake_time - (double)ts->tv_sec) * 1e9);
    return 0;
}

/* The thread's turns are taken in turns(), when the player's block is in. */
static int fake_create(pthread_t *t, const void *attr, void *(*fn)(void *), void *arg)
{
    return 0;
}

#define clock_gettime fake_clock
#define pthread_create fake_create
#include "../../linux/standin/kinds/alsa_side.c"
#include "../../linux/standin/kinds/alsa_queue.c"
#include "standin_side.h"

#define RATE 44100
#define BLOCK 64

static int player_format, player_channels;

int standin_pcm_layout(void *pcm, unsigned *channels)
{
    *channels = player_channels;
    return player_format;
}

void standin_log(const char *fmt, ...)
{
    va_list ap;

    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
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

static void turns(void)
{
    for (int i = 0; i < nsides; i++) {
        while (sides[i].started && !sem_trywait(&sides[i].chunk)) {
            side_turn(&sides[i]);
        }
    }
}

static int pick(int argc, char **argv)
{
    static uint8_t block[2048 * 8 * 4];
    StandinRow row = {0};
    FakeCard *c = &fake_cards[1];
    int bytes;
    char player;

    player_format = atoi(argv[2]);
    player_channels = atoi(argv[3]);
    bytes = player_format == FORMAT_S16_LE ? 2 : 4;
    for (int i = 5; i < argc; i++) {
        snprintf(row.args + strlen(row.args), sizeof(row.args) - strlen(row.args), "%s ", argv[i]);
    }
    for (int i = 0; i < 2048 * player_channels; i++) {
        int32_t v = 100 * (i % player_channels) + 1;
        float f = v / 1000.0f;

        memcpy(block + i * bytes, player_format == FORMAT_FLOAT_LE ? (void *)&f : (void *)&v, bytes);
    }
    standin_side_opened(&row, argv[4], &player);
    standin_side_write(&player, block, 1, 2048, RATE);
    turns();
    for (long i = 0; i < c->heard; i += 2) {
        if (c->sound[i] || c->sound[i + 1]) {
            float f[2];

            memcpy(f, c->sound + i, sizeof(f));
            if (c->format == FORMAT_FLOAT_LE) {
                printf("%s %d %g %g\n", c->name, c->format, f[0], f[1]);
            } else {
                printf("%s %d %d %d\n", c->name, c->format, c->sound[i], c->sound[i + 1]);
            }
            return 0;
        }
    }
    return 0;
}

static int run(int argc, char **argv)
{
    static int32_t tap_chunk[2 * SIDE_CHUNK];
    StandinRow row = { .args = "headphones=,1" };
    FakeCard *tap = &fake_cards[0], *side = &fake_cards[1];
    double seconds = atof(argv[2]), from = argc > 6 ? atof(argv[5]) : 1e9, to = argc > 6 ? atof(argv[6]) : 1e9;
    double start = fake_time, most = 0, last = 0, step = 0;
    int32_t block[2 * BLOCK], ramp = 0;
    void *tap_pcm;
    char player;
    int early = 0;
    long staged = 0;

    snd_pcm_open(&tap_pcm, "tap", 0, 0);
    snd_pcm_set_params(tap_pcm, FORMAT_S32_LE, 3, 2, RATE, 1, SIDE_LATENCY_US);
    fake_absent = argc == 6 && !strcmp(argv[5], "absent");
    tap->ppm = atof(argv[3]);
    side->ppm = atof(argv[4]);
    player_format = FORMAT_S32_LE;
    player_channels = 2;
    standin_side_opened(&row, "hw:card,0", &row);
    standin_side_opened(&row, "hw:card,1", &player);
    for (double t = 0; t < seconds; t = fake_time - start) {
        for (int i = 0; i < BLOCK; i++) {
            ramp += 100;
            block[2 * i] = block[2 * i + 1] = ramp;
        }
        side->stuck = t >= from && t < to;
        staged += BLOCK;
        if (staged == SIDE_CHUNK) {
            if (snd_pcm_writei(tap_pcm, tap_chunk, SIDE_CHUNK) == -EPIPE) {
                snd_pcm_recover(tap_pcm, -EPIPE, 1);
                snd_pcm_writei(tap_pcm, tap_chunk, SIDE_CHUNK);
            }
            standin_side_follow(tap_pcm, 0);
            staged = 0;
        }
        standin_side_write(&player, block, 1, BLOCK, RATE);
        turns();
        fake_time += (double)BLOCK / RATE;
        cards_play((double)BLOCK / RATE);
        if (t < 10) {
            early = side->underruns;
        } else if (t < from || t > to + 70) {
            last = fabs(side->queue - tap->queue);
            most = last > most ? last : most;
        }
    }
    for (long i = 2 * 8 * SIDE_CHUNK; i + 2 < side->heard; i += 2) {
        double d = fabs((double)side->sound[i + 2] - side->sound[i]);

        step = side->sound[i] && side->sound[i + 2] && d > step ? d : step;
    }
    printf("%.0f %.0f %d %d %.0f\n", most, last, side->underruns - early, side->prepared, step);
    return 0;
}

int main(int argc, char **argv)
{
    if (argc > 4 && !strcmp(argv[1], "pick")) {
        return pick(argc, argv);
    }
    if (argc > 4 && !strcmp(argv[1], "run")) {
        return run(argc, argv);
    }
    return 2;
}
