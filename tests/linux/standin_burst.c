/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The alsa kind over the cards of standin_side_real.c, in simulated time, when
 * the host is busy for a moment, for tests/linux/test_standin_burst.py:
 *
 *   standin_burst <direct | dsp> <what> <ms> <seconds>
 *
 * the player writes a ramp, the number of the frame, in blocks of 1024 frames to
 * its master and its headphones, or with dsp to its master alone, through a
 * mixer's DSP that is faster than real time when it is behind, holds the sound
 * for a while and makes silence up when it gets none, as before the player
 * starts. 10 s in, <what> stands still for <ms>: the player; the dsp; the port,
 * which takes nothing; the card with the player, which then takes nothing until
 * it is restarted; or none. Prints for the master and then the headphones the
 * frames missing from the sound after its first 5 s, the largest step between
 * two samples, the frames of silence after 5 s, and how late the card plays at
 * 9 s, at most and at the end; then how far the two outputs were apart at most,
 * in frames, from 1 s after the stop on, and the lost frames of the DSP's port
 * and of the tap.
 *
 *   standin_burst tone <Hz> <int | float>
 *
 * a tone through standin_catch_up, which is switched on and off every few
 * blocks: the largest error against the tone at the places played, in dB of its
 * level, and the frames that went in and came out.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <math.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static double fake_time = 1000;

static int fake_clock(int id, struct timespec *ts)
{
    ts->tv_sec = (time_t)fake_time;
    ts->tv_nsec = (long)((fake_time - (double)ts->tv_sec) * 1e9);
    return 0;
}

static int fake_create(pthread_t *t, const void *attr, void *(*fn)(void *), void *arg)
{
    return 0;
}

static int fake_sleep(unsigned us);
static ssize_t port_write(int fd, const void *buf, size_t n);
static ssize_t port_read(int fd, void *buf, size_t n);

/* The functions here have no versions. */
#define dlvsym(handle, name, version) dlsym(handle, name)
#define clock_gettime fake_clock
#define pthread_create fake_create
#define usleep fake_sleep
#define write port_write
#define read port_read
#include "../../linux/standin/kinds/alsa.c"
#include "../../linux/standin/kinds/alsa_side.c"
#include "../../linux/standin/kinds/alsa_queue.c"
#undef write
#undef read
#include "standin_side.h"

/* Nothing records here. */
void standin_record_open(void)
{
}

void standin_record_sound(const void *frames, long n, unsigned rate, unsigned bytes, unsigned bits, int is_float)
{
}

void standin_record_values(long ahead)
{
}

#define RATE 44100
#define BLOCK 1024
#define DSP_SPEED 1.8           /* times real time, when it has something to do */
#define PORT_ROOM 4096          /* frames the port takes that the DSP has not read */

void standin_log(const char *fmt, ...)
{
    va_list ap;

    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
}

void standin_panel_post(const char *line)
{
}

int standin_frame_byte(unsigned unit, unsigned at)
{
    return -1;
}

static StandinRow the_row;

const StandinRow *standin_row(const char *kind)
{
    return &the_row;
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
    return dflt;
}

/* The DSP: frames in, and the master's pair out. */
#define LINE_FRAMES (1 << 16)
#define DSP_DELAY 300           /* frames in the program itself */
#define DSP_WAIT 0.02           /* s without a frame, then it runs on */
#define BACK_ROOM 40000         /* frames that wait for the player at most */
static int32_t dsp_line[LINE_FRAMES][2 * DSP_DECKS], back[LINE_FRAMES][2];      /* rings */
static size_t line_in, line_out, back_in, back_out;     /* bytes, frames, frames, bytes */
static double dsp_time, dsp_idle, dsp_stopped, port_stopped;

static ssize_t port_write(int fd, const void *buf, size_t n)
{
    size_t room = (line_out + PORT_ROOM) * DSP_FRAME - line_in;

    if (fake_time < port_stopped || !room) {
        errno = EAGAIN;
        return -1;
    }
    n = n < room ? n : room;
    for (size_t i = 0; i < n; i++, line_in++) {
        ((uint8_t *)dsp_line)[line_in % sizeof(dsp_line)] = ((const uint8_t *)buf)[i];
    }
    return n;
}

static ssize_t port_read(int fd, void *buf, size_t n)
{
    size_t have = back_in * 8 - back_out;

    n = n < have ? n : have;
    for (size_t i = 0; i < n; i++, back_out++) {
        ((uint8_t *)buf)[i] = ((uint8_t *)back)[back_out % sizeof(back)];
    }
    errno = EAGAIN;
    return n ? (ssize_t)n : -1;
}

static void dsp_run(double seconds)
{
    static int32_t held_back[DSP_DELAY][2], none[2];
    static unsigned at;

    if (fake_time < dsp_stopped) {
        return;
    }
    dsp_idle = line_in / DSP_FRAME > line_out ? 0 : dsp_idle + seconds;
    for (dsp_time += seconds * RATE * DSP_SPEED; dsp_time >= 1; dsp_time--) {
        const int32_t *in = none;

        if (line_in / DSP_FRAME > line_out) {
            in = dsp_line[line_out++ % LINE_FRAMES];
        } else if (dsp_idle < DSP_WAIT) {
            dsp_time = 0;
            break;
        }
        if (back_in - back_out / 8 < BACK_ROOM) {
            memcpy(back[back_in++ % LINE_FRAMES], held_back[at], sizeof(*back));
        }
        memcpy(held_back[at], in, sizeof(*held_back));
        at = (at + 1) % DSP_DELAY;
    }
}

/* Time goes by in steps of a millisecond at most, for the cards and the DSP. */
static double most_late[2], most_apart, watch_from = 1e9;

static double heard_last(const FakeCard *c)
{
    return c->heard ? c->sound[c->heard - 2] / 100.0 : 0;
}

static double written;

static void pass(double seconds)
{
    while (seconds > 1e-9) {
        double step = seconds < 0.001 ? seconds : 0.001;

        fake_time += step;
        cards_play(step);
        dsp_run(step);
        seconds -= step;
        if (fake_time >= watch_from) {
            double at[2];

            for (int i = 0; i < 2; i++) {
                at[i] = heard_last(&fake_cards[i]) - fake_cards[i].queue;
            }
            most_apart = fabs(at[0] - at[1]) > most_apart ? fabs(at[0] - at[1]) : most_apart;
        }
    }
}

static void turns(void)
{
    for (int i = 0; i < nsides; i++) {
        while (sides[i].started && !sem_trywait(&sides[i].chunk)) {
            side_turn(&sides[i]);
        }
    }
}

/* The threads of the outputs run while the player sleeps. */
static int fake_sleep(unsigned us)
{
    turns();
    pass(us / 1e6);
    return 0;
}

const char *snd_pcm_name(void *pcm)
{
    return pcm;
}

int snd_pcm_hw_params_malloc(void **params)
{
    static int one;

    *params = &one;
    return 0;
}

void snd_pcm_hw_params_free(void *params)
{
}

int snd_pcm_hw_params_current(void *pcm, void *params)
{
    return 0;
}

int snd_pcm_hw_params_get_format(void *params, int *format)
{
    *format = FORMAT_S32_LE;
    return 0;
}

int snd_pcm_hw_params_get_channels(void *params, unsigned *channels)
{
    *channels = 2;
    return 0;
}

int snd_pcm_format_physical_width(int format)
{
    return 32;
}

int snd_pcm_format_width(int format)
{
    return 32;
}

int snd_pcm_format_signed(int format)
{
    return 1;
}

int snd_pcm_format_little_endian(int format)
{
    return 1;
}

/* How far what a card plays now is behind what the player has written, in frames. */
static double late(int i)
{
    return written - (heard_last(&fake_cards[i]) - fake_cards[i].queue);
}

static int burst(char **argv)
{
    static char master[] = "null", phones[] = "phones";
    static int32_t block[2 * BLOCK];
    int dsp = !strcmp(argv[1], "dsp");
    double ms = atof(argv[3]) / 1000, seconds = atof(argv[4]), start, rest[2] = { 0, 0 }, at_end[2];
    long from[2] = { 0, 0 };
    int32_t n = 0;
    int stopped = 0, starts = 0;

    snprintf(the_row.args, sizeof(the_row.args), "pcm=null tap=tap mix=0 %s", dsp ? "dsp=/dev/null" : "headphones=,1");
    if (dsp) {
        pass(1);
    } else {
        setenv("CDJ_OUTPUTS", "headphones", 1);
        standin_side_opened(&the_row, "hw:card,1", phones);
    }
    start = fake_time;
    while (fake_time - start < seconds) {
        double t = fake_time - start;

        if (t >= 10 && !stopped) {
            stopped = 1;
            dsp_stopped = !strcmp(argv[2], "dsp") ? fake_time + ms : 0;
            port_stopped = !strcmp(argv[2], "port") ? fake_time + ms : 0;
            if (!strcmp(argv[2], "player") || !strcmp(argv[2], "card")) {
                pass(ms);
            }
            if (!strcmp(argv[2], "card")) {
                /* The host has played all of its buffer, to the frame. */
                fake_cards[0].queue = fake_cards[0].size;
                fake_cards[0].ran_out = 0;
                fake_cards[0].stuck = 1;
                starts = fake_cards[0].prepared;
            }
            watch_from = fake_time + ms + 1;
        }
        for (int i = 0; i < BLOCK; i++) {
            block[2 * i] = block[2 * i + 1] = 100 * ++n;
        }
        if (!dsp) {
            output_write(phones, block, 1, BLOCK);
        }
        output_write(master, block, 1, BLOCK);
        turns();
        if (fake_cards[0].prepared != starts) {
            fake_cards[0].stuck = 0;
        }
        written = n;
        for (int i = 0; i < 2; i++) {
            if (t < 5) {
                from[i] = fake_cards[i].heard;
            } else if (t < 9) {
                rest[i] = late(i);
            } else if (heard_last(&fake_cards[i])) {
                most_late[i] = late(i) > most_late[i] ? late(i) : most_late[i];
            }
        }
    }
    for (int i = 0; i < 2; i++) {
        const FakeCard *c = &fake_cards[i];
        double missing = 0, step = 0, last = c->sound[from[i]] / 100.0;
        long silent = 0;

        for (long k = from[i] + 2; k < c->heard; k += 2) {
            double v = c->sound[k] / 100.0;

            if (!v) {
                silent++;
                continue;
            }
            missing += v - last > 1.5 ? v - last - 1 : 0;
            step = fabs(v - last) > step ? fabs(v - last) : step;
            last = v;
        }
        at_end[i] = late(i);
        printf("%.0f %.3f %ld %.0f %.0f %.0f ", missing, step, silent, rest[i], most_late[i], at_end[i]);
    }
    printf("%.0f %lu %lu\n", most_apart, dsp_queue.lost, tap_queue.lost);
    return 0;
}

static int tone(double hz, int is_float)
{
    static CatchUp c;
    static int32_t in[2 * CATCH_BLOCK], out[2 * CATCH_OUT];
    const double w = 2 * M_PI * hz / RATE, level = 0x1p29;
    double at = 0, worst = 0;
    long sent = 0, came = 0;
    int phase = 0;

    standin_catch_init();
    for (int b = 0; b < 400; b++) {
        long n = 300 + 7 * (b % 90), got;

        for (long i = 0; i < n; i++, sent++) {
            double v = sin(w * sent);
            float f = (float)v;

            in[2 * i] = in[2 * i + 1] = (int32_t)(v * level);
            if (is_float) {
                memcpy(in + 2 * i, &f, 4);
                memcpy(in + 2 * i + 1, &f, 4);
            }
        }
        standin_catching = b / 3 % 2;
        got = standin_catch_up(&c, standin_catching, is_float, in, n, out);
        for (long i = 0; i < got; i++, came++) {
            double v = out[2 * i + 1] / level, error;
            float f;

            if (is_float) {
                memcpy(&f, out + 2 * i + 1, 4);
                v = f;
            }
            error = fabs(v - sin(w * at));
            worst = error > worst ? error : worst;
            /* A cycle, once begun, is played to its end. */
            if (phase || standin_catching) {
                at += 257 / 256.0;
                phase = (phase + 1) % 256;
            } else {
                at += 1;
            }
        }
    }
    printf("%.1f %ld %ld\n", 20 * log10(worst + 1e-12), sent, came);
    return 0;
}

int main(int argc, char **argv)
{
    if (argc == 4 && !strcmp(argv[1], "tone")) {
        return tone(atof(argv[2]), !strcmp(argv[3], "float"));
    }
    return argc == 5 ? burst(argv) : 2;
}
