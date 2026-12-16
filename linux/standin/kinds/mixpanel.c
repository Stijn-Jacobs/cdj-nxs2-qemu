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
 *                panel chip would read as minimum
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

static void mix_configure(void)
{
    char v[64];
    unsigned at, len, val;

    unit = standin_arg_ul(mix_row, "unit", 0);
    size = standin_arg_ul(mix_row, "size", 0);
    if (size > STANDIN_FRAME_MAX) {
        size = 0;
    }
    if (standin_arg(mix_row, "centre", v, sizeof(v)) && sscanf(v, "%i+%i:%i", &at, &len, &val) == 3 &&
        at + len <= size) {
        memset(controls + at, val, len);
    }
}

int standin_mixpanel_put(unsigned u, unsigned at, long val, const char *op)
{
    unsigned width = frame_op_width(op);

    if (!mix_row || u != unit) {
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
    *at = now.tv_sec;
    memcpy(sent, frame, size);
    n = write(fd, frame, size);
    for (done = n > 0 ? n : size; done < size; done += n) {
        struct pollfd p = { .fd = fd, .events = POLLOUT };

        if (poll(&p, 1, WRITE_MS) != 1 || (n = write(fd, frame + done, size - done)) <= 0) {
            break;
        }
    }
}

static void mix_post_lamps(const char *tag, const uint8_t *frame, unsigned n, uint8_t *last, time_t *at)
{
    char line[64 + 2 * STANDIN_FRAME_MAX];
    struct timespec now;
    int len;

    clock_gettime(CLOCK_MONOTONIC, &now);
    if (now.tv_sec == *at && !memcmp(frame, last, n)) {
        return;
    }
    *at = now.tv_sec;
    memcpy(last, frame, n);
    len = snprintf(line, sizeof(line), "%s state pnl ", tag);
    for (unsigned i = 0; i < n; i++) {
        len += sprintf(line + len, "%02x", frame[i]);
    }
    line[len++] = '\n';
    line[len] = 0;
    standin_panel_post(line);
}

static void *mix_port_thread(void *unused)
{
    uint8_t sent[STANDIN_FRAME_MAX] = { 0 }, shown[STANDIN_FRAME_MAX] = { 0 }, latest[STANDIN_FRAME_MAX];
    uint8_t pending[2 * STANDIN_FRAME_MAX];
    char lamps[64], port[64], tag[32] = "";
    unsigned lamp_size = 0, lamp_n = 0, have = 0, got = 0;
    time_t sent_at = 0, lamp_at = 0;
    int fd;

    if (standin_arg(mix_row, "lamps", lamps, sizeof(lamps))) {
        sscanf(lamps, "%31[^:]:%i:%i", tag, (int *)&lamp_size, (int *)&lamp_n);
    }
    if (lamp_size > STANDIN_FRAME_MAX || lamp_n > lamp_size) {
        lamp_size = 0;
    }
    if (!standin_arg(mix_row, "port", port, sizeof(port))) {
        return unused;
    }
    while ((fd = open(port, O_RDWR | O_NONBLOCK | O_CLOEXEC)) < 0) {
        sleep(1);
    }
    standin_log("standin mixpanel: controls to %s, %u bytes\n", port, size);
    for (;;) {
        struct pollfd p = { .fd = fd, .events = POLLIN };
        ssize_t n;

        mix_send_controls(fd, sent, &sent_at);
        if (poll(&p, 1, 20) == 1 && (n = read(fd, pending + have, sizeof(pending) - have)) > 0) {
            have += n;
            /* The newest whole frame is the lamps now. */
            while (lamp_size && have >= lamp_size) {
                memcpy(latest, pending, lamp_size);
                got = 1;
                memmove(pending, pending + lamp_size, have -= lamp_size);
            }
            if (!lamp_size) {
                have = 0;
            }
        } else if (p.revents & (POLLHUP | POLLERR)) {
            usleep(100000);
        }
        if (got) {
            mix_post_lamps(tag, latest, lamp_n, shown, &lamp_at);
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
