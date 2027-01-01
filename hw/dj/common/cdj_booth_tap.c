/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "cdj_booth_tap.h"
#include "cdj_getenv.h"
#include "qapi/error.h"
#include "qemu/bswap.h"
#include "qemu/error-report.h"
#include "qemu/sockets.h"

#define BLOCK_FRAMES 256
#define BLOCK_HEADER 8
#define RETRY_FRAMES 44100u
/* What the host may hold of the sound that waits for the hub, 93 ms; it lets
 * the buffer grow to megabytes otherwise, seconds of sound that comes late. */
#define SOCKET_BYTES 16384
#define AHEAD_FRAMES 8192      /* 186 ms at 44.1 kHz */

struct CdjBoothTap {
    char *label;
    InetSocketAddress addr;
    unsigned channel, rate;
    int fd;
    bool dead;
    uint32_t frames;            /* put so far */
    uint32_t retry;             /* frames until the next connect attempt */
    uint32_t sent, taken;       /* frames, on this connection */
    uint8_t ack[4];             /* the count the hub is sending */
    unsigned acked;             /* bytes of it that are in */
    unsigned n;                 /* frames in block */
    uint8_t block[BLOCK_HEADER + BLOCK_FRAMES * 4];
};

CdjBoothTap *cdj_booth_tap_open(const char *label, unsigned rate)
{
    const char *e = getenv("CDJ_BOOTH");
    CdjBoothTap *t;
    char **part;
    unsigned port, channel = 0;
    int fields;

    if (!e || !*e) {
        return NULL;
    }
    part = g_strsplit(e, ":", 3);
    fields = g_strv_length(part);
    if (fields < 2 || !*part[0] || (port = atoi(part[1])) == 0 || port > 65535
        || (fields == 3 && (channel = atoi(part[2])) > 3)) {
        warn_report("%s booth: CDJ_BOOTH=%s is not host:port[:channel 0-3]",
                    label, e);
        g_strfreev(part);
        return NULL;
    }
    t = g_new0(CdjBoothTap, 1);
    t->label = g_strdup(label);
    t->addr.host = g_strdup(part[0]);
    t->addr.port = g_strdup_printf("%u", port);
    t->channel = channel;
    t->rate = rate ? rate : 44100;
    t->fd = -1;
    g_strfreev(part);
    info_report("%s booth: PCM -> %s:%s as channel %u", label, t->addr.host,
                t->addr.port, channel);
    return t;
}

static void booth_connect(CdjBoothTap *t)
{
    uint8_t hello[8] = { 'C', 'B', 'T', 'H', 2, t->channel,
                         t->rate & 0xff, t->rate >> 8 };
    int fd = inet_connect_saddr(&t->addr, NULL);
    int bytes = SOCKET_BYTES;

    if (fd < 0) {
        return;
    }
    socket_set_nodelay(fd);
    setsockopt(fd, SOL_SOCKET, SO_SNDBUF, &bytes, sizeof(bytes));
    if (qemu_send_full(fd, hello, sizeof(hello)) != sizeof(hello)) {
        close(fd);
        return;
    }
    t->fd = fd;
    t->sent = t->taken = t->acked = 0;
    info_report("%s booth: connected to %s:%s", t->label, t->addr.host,
                t->addr.port);
}

/* Waits until the hub is near enough; false when it hung up. */
static bool booth_wait(CdjBoothTap *t)
{
    while (t->sent - t->taken > AHEAD_FRAMES) {
        ssize_t got = recv(t->fd, (void *)(t->ack + t->acked),
                           sizeof(t->ack) - t->acked, 0);

        if (got < 0 && errno == EINTR) {
            continue;
        }
        if (got <= 0) {
            return false;
        }
        t->acked += got;
        if (t->acked == sizeof(t->ack)) {
            t->taken = ldl_le_p(t->ack);
            t->acked = 0;
        }
    }
    return true;
}

static void booth_flush(CdjBoothTap *t)
{
    size_t len = BLOCK_HEADER + t->n * 4;

    stl_le_p(t->block, t->frames - t->n);
    stw_le_p(t->block + 4, t->n);
    stw_le_p(t->block + 6, 0);
    t->sent += t->n;
    t->n = 0;
    if (!booth_wait(t) || qemu_send_full(t->fd, t->block, len) != len) {
        warn_report("%s booth: hub hung up, tap off", t->label);
        close(t->fd);
        t->fd = -1;
        t->dead = true;
    }
}

void cdj_booth_tap_put(CdjBoothTap *t, int16_t left, int16_t right)
{
    if (t->dead) {
        return;
    }
    t->frames++;
    if (t->fd < 0) {
        if (t->retry && --t->retry) {
            return;
        }
        t->retry = RETRY_FRAMES;
        booth_connect(t);
        if (t->fd < 0) {
            return;
        }
        t->n = 0;
    }
    stw_le_p(t->block + BLOCK_HEADER + t->n * 4, left);
    stw_le_p(t->block + BLOCK_HEADER + t->n * 4 + 2, right);
    if (++t->n == BLOCK_FRAMES) {
        booth_flush(t);
    }
}
