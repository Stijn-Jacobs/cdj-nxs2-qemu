/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * linux/standin/kinds/record.c in a small player, for
 * tests/linux/test_standin_record.py:
 *
 *   standin_record <socket> <blocks>
 *
 * plays that many blocks of 64 frames, once the host at the other end of the
 * socket has said go, whose samples are the frame's number. The deck's
 * position goes up 64 a block; its knob turns at block 100, and its file is
 * another from block 200.
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/socket.h>
#include <sys/un.h>

static int port_connect(const char *path, int flags);
#define RECORD_PORT "port"
#define open(path, flags, ...) (path[0] == 'p' ? port_connect(path, flags) : open(path, flags))
#include "../../linux/standin/kinds/record.c"
#undef open

static const char *port_path;

static int port_connect(const char *path, int flags)
{
    struct sockaddr_un to = { .sun_family = AF_UNIX };
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);

    snprintf(to.sun_path, sizeof(to.sun_path), "%s", port_path);
    return connect(fd, (struct sockaddr *)&to, sizeof(to)) ? -1 : fd;
}

void standin_log(const char *fmt, ...)
{
    va_list ap;

    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
}

int standin_frame_byte(unsigned unit, unsigned at)
{
    return unit == 0 && at < 2 ? (int)(at + 1) : -1;
}

/* The player. Its names are only in its symbol table, as static ones are. */
static struct engine {
    int block;
} engine_only;

static const uint16_t curve[4] __attribute__((used)) = { 1, 2, 3, 4 };

/* A mixer of one channel, whose sound after the fader is at half and has something of its own from block 100. */
static float dry[2 * 64], wet[2 * 64];
static struct {
    int number;
    float *dry, *wet;
} channel_only = { 0, dry, wet };
static struct {
    int number;
    void *channel;
} mixer_only = { 0, &channel_only };

static __attribute__((used, noinline)) void *mixer_get(void)
{
    return &mixer_only;
}

static __attribute__((used, noinline)) struct engine *engine_get(void)
{
    return &engine_only;
}

static __attribute__((used, noinline)) int engine_position(const struct engine *e, int deck)
{
    return e->block * 64 + deck;
}

static __attribute__((used, noinline)) float engine_knob(const struct engine *e, int deck)
{
    return e->block < 100 ? 0.25f : 0.5f;
}

static __attribute__((used, noinline)) const char *engine_file(const struct engine *e, int deck)
{
    return e->block < 200 ? "" : "/media/a.wav";
}

static __attribute__((used, noinline)) void engine_loop(int32_t *out, const struct engine *e, int deck)
{
    memset(out, 0, 0x338);
    out[2] = 1000 + deck;
}

int main(int argc, char **argv)
{
    int32_t block[2 * 64];
    int blocks = atoi(argv[2]);

    port_path = argv[1];
    standin_record_open();
    for (int i = 0; port >= 0 && i < 500 && __atomic_load_n(&state, __ATOMIC_ACQUIRE) == RECORD_IDLE; i++) {
        usleep(10000);
    }
    /* The block it begins at. */
    standin_record_sound(block, 64, 44100, 4, 24, 0);
    for (int i = 0; i < blocks; i++) {
        engine_only.block = i;
        for (int k = 0; k < 64; k++) {
            block[2 * k] = block[2 * k + 1] = i * 64 + k;
            dry[2 * k] = dry[2 * k + 1] = (i * 64 + k) / 65536.0f;
            wet[2 * k] = dry[2 * k] / 2 + (i >= 100 ? 0.1f : 0);
            wet[2 * k + 1] = dry[2 * k + 1] / 2 - (i >= 100 ? 0.1f : 0);
        }
        standin_record_values(64);
        standin_record_sound(block, 64, 44100, 4, 24, 0);
        usleep(1000);
    }
    usleep(300000);
    return 0;
}
