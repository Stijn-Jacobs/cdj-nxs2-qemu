/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * tsc: a resistive touch controller's character device, as the i.MX6
 * players' TouchPanel thread reads it: each read returns one 6-byte sample,
 * { u8 pressed, pad, u16 x, u16 y } in ADC counts, and the device polls
 * readable when a new one is there. The samples come from the virtual
 * machine's tablet (the window's mouse, or the app's VNC pointer), turned
 * into the counts the player's own calibration maps back to the same pixel.
 * While the finger is down a sample follows every period, as the controller
 * keeps converting; a release waits until the player has read min_down
 * pressed samples, because its filter drops the first sample of a touch.
 *
 * Row args:
 *   screen=<w>x<h>          the pixels the player maps a touch to
 *   x=<min>:<span>[:1]      its calibration per axis: pixel = (count - min) *
 *   y=<min>:<span>[:1]      w / span, counted from the far edge with :1
 *   period=<us>             between samples while pressed (default 10000)
 *   min_down=<n>            pressed samples a tap lasts at least (default 5)
 * The set-up ioctls are taken; one that reads is answered with zeros.
 * A framelink row with touch= takes the same args and samples, for a player
 * whose panel MCU has the touch panel's counts in its frame.
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <linux/input.h>
#include <poll.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>

#include "../standin.h"

#define BITS_LONG (8 * sizeof(long))

struct axis {
    unsigned min, span, flip, pixels;
    int lo, hi;                 /* the tablet's range */
};

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static StandinDev *dev;
static struct axis ax[2];
static uint8_t sample[STANDIN_TOUCH_SAMPLE];
static unsigned read_down;      /* pressed samples the player has read */
static int tablet_started;

static void parse_axis(const StandinRow *row, const char *key, struct axis *a)
{
    char v[32];

    if (standin_arg(row, key, v, sizeof(v))) {
        sscanf(v, "%u:%u:%u", &a->min, &a->span, &a->flip);
    }
}

/* A tablet position, in the tablet's range, as the controller's count. */
static uint16_t count(const struct axis *a, int v)
{
    long range = a->hi - a->lo + 1;
    unsigned p = range > 0 ? (unsigned)((long)(v - a->lo) * a->pixels / range) : 0;

    if (p >= a->pixels) {
        p = a->pixels - 1;
    }
    if (a->flip) {
        p = a->pixels - 1 - p;
    }
    /* The middle of the pixel's share of the span. */
    return a->min + ((2 * p + 1) * a->span) / (2 * a->pixels);
}

static void post(int down, int x, int y)
{
    static const uint8_t tick = 1;
    uint16_t cx = count(&ax[0], x), cy = count(&ax[1], y);

    pthread_mutex_lock(&lock);
    sample[0] = down;
    memcpy(sample + 2, &cx, 2);
    memcpy(sample + 4, &cy, 2);
    if (dev) {
        send(dev->peer, &tick, 1, MSG_DONTWAIT);
    }
    pthread_mutex_unlock(&lock);
}

/* The first event device with absolute X and Y: the virtio tablet. */
static int tablet_open(void)
{
    for (int n = 0; n < 32; n++) {
        unsigned long bits[ABS_CNT / BITS_LONG + 1] = { 0 };
        struct input_absinfo info[2];
        char path[32];
        int fd;

        snprintf(path, sizeof(path), "/dev/input/event%d", n);
        fd = open(path, O_RDONLY);
        if (fd < 0) {
            continue;
        }
        if (ioctl(fd, EVIOCGBIT(EV_ABS, sizeof(bits)), bits) >= 0 && (bits[0] & 3) == 3 &&
            ioctl(fd, EVIOCGABS(ABS_X), &info[0]) >= 0 && ioctl(fd, EVIOCGABS(ABS_Y), &info[1]) >= 0) {
            for (int i = 0; i < 2; i++) {
                ax[i].lo = info[i].minimum;
                ax[i].hi = info[i].maximum;
            }
            standin_log("standin tsc: %s, x %d..%d y %d..%d\n", path, ax[0].lo, ax[0].hi, ax[1].lo, ax[1].hi);
            return fd;
        }
        close(fd);
    }
    return -1;
}

static void *tablet_thread(void *arg)
{
    const StandinRow *row = arg;
    int period_ms = standin_arg_ul(row, "period", 10000) / 1000;
    unsigned min_down = standin_arg_ul(row, "min_down", 5);
    int x = 0, y = 0, down = 0, lifted = 0, fd;

    while ((fd = tablet_open()) < 0) {
        sleep(1);
    }
    for (;;) {
        struct pollfd p = { .fd = fd, .events = POLLIN };
        struct input_event e;

        if (poll(&p, 1, down ? period_ms : -1) <= 0) {
            if (lifted && read_down >= min_down) {
                down = lifted = 0;
            }
            post(down, x, y);
            continue;
        }
        if (read(fd, &e, sizeof(e)) != sizeof(e)) {
            break;
        }
        if (e.type == EV_ABS && e.code == ABS_X) {
            x = e.value;
        } else if (e.type == EV_ABS && e.code == ABS_Y) {
            y = e.value;
        } else if (e.type == EV_KEY && (e.code == BTN_LEFT || e.code == BTN_TOUCH)) {
            if (e.value) {
                pthread_mutex_lock(&lock);
                read_down = 0;
                pthread_mutex_unlock(&lock);
                down = 1;
                lifted = 0;
            } else if (down) {
                lifted = 1;
            }
        } else if (e.type == EV_SYN && e.code == SYN_REPORT && down) {
            if (lifted && read_down >= min_down) {
                down = lifted = 0;
            }
            post(down, x, y);
        }
    }
    standin_log("standin tsc: the tablet went away\n");
    close(fd);
    return NULL;
}

void standin_touch_start(const StandinRow *row)
{
    char screen[32];
    pthread_t t;

    if (standin_arg(row, "screen", screen, sizeof(screen))) {
        sscanf(screen, "%ux%u", &ax[0].pixels, &ax[1].pixels);
    }
    parse_axis(row, "x", &ax[0]);
    parse_axis(row, "y", &ax[1]);
    if (!ax[0].pixels || !ax[1].pixels) {
        standin_log("standin %s: no screen=<w>x<h>, so no touches\n", row->path);
        return;
    }
    if (!tablet_started) {
        tablet_started = 1;
        pthread_create(&t, NULL, tablet_thread, (void *)row);
    }
}

void standin_touch_sample(uint8_t *out)
{
    pthread_mutex_lock(&lock);
    memcpy(out, sample, sizeof(sample));
    if (sample[0]) {
        read_down++;
    }
    pthread_mutex_unlock(&lock);
}

static void tsc_open(StandinDev *d)
{
    pthread_mutex_lock(&lock);
    dev = d;
    pthread_mutex_unlock(&lock);
    standin_touch_start(d->row);
}

static int tsc_ioctl(StandinDev *d, unsigned long req, void *arg)
{
    (void)d;
    /* _IOC_READ: the size the request names is filled in. */
    if ((req >> 31) && arg) {
        memset(arg, 0, (req >> 16) & 0x3fff);
    }
    return 0;
}

static ssize_t tsc_read(StandinDev *d, int fd, void *buf, size_t n)
{
    uint8_t drain[64], now[STANDIN_TOUCH_SAMPLE];

    (void)d;
    while (recv(fd, drain, sizeof(drain), MSG_DONTWAIT) > 0) {
    }
    if (n > sizeof(now)) {
        n = sizeof(now);
    }
    standin_touch_sample(now);
    memcpy(buf, now, n);
    return n;
}

const StandinKind standin_tsc = {
    .kind = "tsc",
    .open = tsc_open,
    .ioctl = tsc_ioctl,
    .read = tsc_read,
};
