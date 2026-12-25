/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * mixpanel: the controls of a mixer MCU's own panel chip, which no link of the
 * player carries. The row's port= is the virtio-serial port the host's mixer
 * panel program is on. The controls the panel port's changes make go out on it
 * as one frame, whole, when they change and once a second; the lamp frames the
 * MCU answers with come back on it, and are published on the panel port as a
 * state page of their own, for the face to light its lamps from.
 *
 * Row args:
 *   port=<path>  the virtio-serial port
 *   unit=<n>     the unit the panel row's field letter names (put() sets bytes
 *                of its frame as it does those of a sub-MCU's)
 *   size=<n>     the controls frame's bytes
 *   centre=<at>+<len>:<val>  those bytes start at val, for knobs a missing
 *                panel chip would read as minimum; more ranges may follow,
 *                comma separated (a fader at its top is a range too)
 *   keys=<unit>:<at>+<len>:<to>  changes to those bytes of that sub-MCU's
 *                frame are made in the controls too, from byte <to> on: keys
 *                the mixer MCU reads itself and answers the player with; more
 *                ranges may follow, comma separated
 *   lamps=<tag>:<size>:<n>  the lamp frames are <size> bytes, and the first n
 *                of each go out as "<tag> state pnl <hex>", when they change
 *                and once a second
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "../frame_op.h"
#include "../standin.h"

static pthread_mutex_t mix_lock = PTHREAD_MUTEX_INITIALIZER;
static const StandinRow *mix_row;
static unsigned unit, size;
static uint8_t controls[STANDIN_FRAME_MAX];

static struct {
    unsigned unit, at, len, to;
} mirrors[4];
static unsigned nmirrors;

static void mix_configure(void)
{
    char v[64];
    unsigned at, len, val;
    int used;

    unit = standin_arg_ul(mix_row, "unit", 0);
    size = standin_arg_ul(mix_row, "size", 0);
    if (size > STANDIN_FRAME_MAX) {
        size = 0;
    }
    if (standin_arg(mix_row, "centre", v, sizeof(v))) {
        for (const char *p = v; sscanf(p, "%i+%i:%i%n", &at, &len, &val, &used) == 3; p += used + 1) {
            if (at + len <= size) {
                memset(controls + at, val, len);
            }
            if (p[used] != ',') {
                break;
            }
        }
    }
    if (standin_arg(mix_row, "keys", v, sizeof(v))) {
        for (const char *p = v; nmirrors < sizeof(mirrors) / sizeof(mirrors[0]) &&
             sscanf(p, "%i:%i+%i:%i%n", (int *)&mirrors[nmirrors].unit, (int *)&mirrors[nmirrors].at,
                    (int *)&mirrors[nmirrors].len, (int *)&mirrors[nmirrors].to, &used) == 4; p += used + 1) {
            nmirrors += mirrors[nmirrors].to + mirrors[nmirrors].len <= size;
            if (p[used] != ',') {
                break;
            }
        }
    }
}

static void mirror_put(unsigned u, unsigned at, long val, const char *op, unsigned width)
{
    for (unsigned i = 0; i < nmirrors; i++) {
        if (u == mirrors[i].unit && at >= mirrors[i].at && at + width <= mirrors[i].at + mirrors[i].len) {
            pthread_mutex_lock(&mix_lock);
            frame_op(controls + mirrors[i].to + at - mirrors[i].at, val, op, 0);
            pthread_mutex_unlock(&mix_lock);
        }
    }
}

/* Whether the change was to the panel chip's controls and no link's frame. */
int standin_mixpanel_put(unsigned u, unsigned at, long val, const char *op)
{
    unsigned width = frame_op_width(op);

    if (!mix_row) {
        return 0;
    }
    if (u != unit) {
        mirror_put(u, at, val, op, width);
        return 0;
    }
    if (at + width > size) {
        return 1;
    }
    pthread_mutex_lock(&mix_lock);
    frame_op(controls + at, val, op, 0);
    pthread_mutex_unlock(&mix_lock);
    return 1;
}

/* How long the host may take to make room for the rest of a frame. */
#define WRITE_MS 20

static void mix_send_controls(int fd, uint8_t *sent, time_t *at)
{
    uint8_t frame[STANDIN_FRAME_MAX];
    struct timespec now;
    unsigned done;
    ssize_t n;

    clock_gettime(CLOCK_MONOTONIC, &now);
    pthread_mutex_lock(&mix_lock);
    memcpy(frame, controls, size);
    pthread_mutex_unlock(&mix_lock);
    if (now.tv_sec == *at && !memcmp(frame, sent, size)) {
        return;
    }
    /* Without room for it, the frame goes at the next call: a short press is one frame down, one up. */
    n = write(fd, frame, size);
    if (n <= 0) {
        return;
    }
    *at = now.tv_sec;
    memcpy(sent, frame, size);
    for (done = n; done < size; done += n) {
        struct pollfd p = { .fd = fd, .events = POLLOUT };

        if (poll(&p, 1, WRITE_MS) != 1 || (n = write(fd, frame + done, size - done)) <= 0) {
            break;
        }
    }
}

void standin_lamps_open(StandinLamps *l, const char *arg)
{
    memset(l, 0, sizeof(*l));
    sscanf(arg, "%31[^:]:%i:%i", l->tag, (int *)&l->size, (int *)&l->n);
    if (l->size > STANDIN_FRAME_MAX || l->n > l->size) {
        l->size = 0;
    }
}

static void post_lamps(StandinLamps *l)
{
    char line[64 + 2 * STANDIN_FRAME_MAX];
    struct timespec now;
    int len;

    clock_gettime(CLOCK_MONOTONIC, &now);
    if (now.tv_sec == l->at && !memcmp(l->latest, l->shown, l->n)) {
        return;
    }
    l->at = now.tv_sec;
    memcpy(l->shown, l->latest, l->n);
    len = snprintf(line, sizeof(line), "%s state pnl ", l->tag);
    for (unsigned i = 0; i < l->n; i++) {
        len += sprintf(line + len, "%02x", l->latest[i]);
    }
    line[len++] = '\n';
    line[len] = 0;
    standin_panel_post(line);
}

ssize_t standin_lamps_read(StandinLamps *l, int fd)
{
    ssize_t n = read(fd, l->pending + l->have, sizeof(l->pending) - l->have);

    if (n > 0) {
        l->have += n;
        /* The newest whole frame is the lamps now. */
        while (l->size && l->have >= l->size) {
            memcpy(l->latest, l->pending, l->size);
            l->got = 1;
            memmove(l->pending, l->pending + l->size, l->have -= l->size);
        }
        if (!l->size) {
            l->have = 0;
        }
    }
    if (l->got) {
        post_lamps(l);
    }
    return n;
}

static void *mix_port_thread(void *unused)
{
    static StandinLamps shown;
    uint8_t sent[STANDIN_FRAME_MAX] = { 0 };
    char lamps[64] = "", port[64];
    time_t sent_at = 0;
    int fd;

    standin_arg(mix_row, "lamps", lamps, sizeof(lamps));
    standin_lamps_open(&shown, lamps);
    if (!standin_arg(mix_row, "port", port, sizeof(port))) {
        return unused;
    }
    while ((fd = open(port, O_RDWR | O_NONBLOCK | O_CLOEXEC)) < 0) {
        sleep(1);
    }
    standin_log("standin mixpanel: controls to %s, %u bytes\n", port, size);
    for (;;) {
        struct pollfd p = { .fd = fd, .events = POLLIN };

        mix_send_controls(fd, sent, &sent_at);
        poll(&p, 1, 20);
        if (standin_lamps_read(&shown, fd) <= 0 && p.revents & (POLLHUP | POLLERR)) {
            usleep(100000);
        }
    }
    return unused;
}

/* Started with the panel port's thread: the row has no device the player opens. */
void standin_mixpanel_start(void)
{
    pthread_t t;

    mix_row = standin_row("mixpanel");
    if (mix_row) {
        mix_configure();
        if (size) {
            pthread_create(&t, NULL, mix_port_thread, NULL);
        }
    }
}

const StandinKind standin_mixpanel = {
    .kind = "mixpanel",
};
