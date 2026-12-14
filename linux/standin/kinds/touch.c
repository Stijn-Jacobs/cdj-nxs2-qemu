/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * touch: a multi-touch panel served from the virtual machine's tablet. The
 * CDJ-1500X reads its touch controller itself, as type-B multi-touch events
 * (ABS_MT_TRACKING_ID, ABS_MT_POSITION_X/Y in screen pixels), and makes the
 * X pointer events out of them; its X server has no input driver of its own.
 * The tablet's absolute pointer (ABS_X/ABS_Y over its range, BTN_LEFT) is
 * read here and written to the player as one finger.
 *
 * Row args: w=<screen width> h=<screen height>.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <fcntl.h>
#include <linux/input.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>

#include "../standin.h"

#define BIT(bits, n) ((bits)[(n) / (8 * sizeof(long))] >> ((n) % (8 * sizeof(long))) & 1)

static int open_tablet(struct input_absinfo *ax, struct input_absinfo *ay)
{
    DIR *dir = opendir("/dev/input");
    struct dirent *e;
    int found = -1;

    while (dir && found < 0 && (e = readdir(dir))) {
        unsigned long abs[ABS_MAX / (8 * sizeof(long)) + 1] = { 0 };
        char path[300];
        int fd;

        if (strncmp(e->d_name, "event", 5)) {
            continue;
        }
        snprintf(path, sizeof(path), "/dev/input/%s", e->d_name);
        fd = open(path, O_RDONLY);
        if (fd < 0) {
            continue;
        }
        if (ioctl(fd, EVIOCGBIT(EV_ABS, sizeof(abs)), abs) >= 0 && BIT(abs, ABS_X) && !BIT(abs, ABS_MT_POSITION_X) &&
            ioctl(fd, EVIOCGABS(ABS_X), ax) >= 0 && ioctl(fd, EVIOCGABS(ABS_Y), ay) >= 0) {
            standin_log("standin touch: %s\n", path);
            found = fd;
        } else {
            close(fd);
        }
    }
    if (dir) {
        closedir(dir);
    }
    return found;
}

static void put(struct input_event *out, int *n, const struct input_event *at, int type, int code, int value)
{
    out[*n] = *at;
    out[*n].type = type;
    out[*n].code = code;
    out[*n].value = value;
    (*n)++;
}

static int scale(int v, const struct input_absinfo *a, int pixels)
{
    long span = (long)a->maximum - a->minimum + 1;

    return (int)((long)(v - a->minimum) * pixels / span);
}

static void *touch_thread(void *arg)
{
    StandinDev *d = arg;
    int peer = d->peer, w = standin_arg_ul(d->row, "w", 1280), h = standin_arg_ul(d->row, "h", 800);
    struct input_absinfo ax, ay;
    struct input_event e, out[8];
    int fd = open_tablet(&ax, &ay);
    int x = 0, y = 0, down = 0, was_down = 0, moved = 0, id = 0;

    if (fd < 0) {
        standin_log("standin touch: no tablet in /dev/input\n");
        return NULL;
    }
    while (read(fd, &e, sizeof(e)) == sizeof(e)) {
        int n = 0;

        if (e.type == EV_ABS && e.code == ABS_X) {
            x = scale(e.value, &ax, w);
            moved = 1;
        } else if (e.type == EV_ABS && e.code == ABS_Y) {
            y = scale(e.value, &ay, h);
            moved = 1;
        } else if (e.type == EV_KEY && (e.code == BTN_LEFT || e.code == BTN_TOUCH)) {
            down = e.value != 0;
        } else if (e.type == EV_SYN && e.code == SYN_REPORT) {
            if (down && !was_down) {
                put(out, &n, &e, EV_ABS, ABS_MT_TRACKING_ID, id++ & 0xffff);
            }
            if (down && (moved || !was_down)) {
                put(out, &n, &e, EV_ABS, ABS_MT_POSITION_X, x);
                put(out, &n, &e, EV_ABS, ABS_MT_POSITION_Y, y);
            }
            if (!down && was_down) {
                put(out, &n, &e, EV_ABS, ABS_MT_TRACKING_ID, -1);
            }
            if (n) {
                put(out, &n, &e, EV_SYN, SYN_REPORT, 0);
                if (send(peer, out, n * sizeof(out[0]), MSG_NOSIGNAL) < 0) {
                    break;
                }
            }
            was_down = down;
            moved = 0;
        }
    }
    standin_log("standin touch: the tablet went away\n");
    close(fd);
    return NULL;
}

static void touch_open(StandinDev *d)
{
    pthread_t t;

    if (pthread_create(&t, NULL, touch_thread, d) == 0) {
        pthread_detach(t);
    }
}

static int touch_ioctl(StandinDev *d, unsigned long req, void *arg)
{
    (void)d;
    /* EVIOCGRAB and the like are taken; queries answer zeros. */
    if (_IOC_DIR(req) & _IOC_READ) {
        memset(arg, 0, _IOC_SIZE(req));
    }
    return 0;
}

/*
 * One report per read: the player applies a whole read's events before it
 * acts on the finger, so a press and its release read together would be
 * no tap at all.
 */
static ssize_t touch_read(StandinDev *d, int fd, void *buf, size_t n)
{
    struct input_event *e = buf;
    size_t got = 0;

    (void)d;
    while ((got + 1) * sizeof(*e) <= n) {
        if (recv(fd, &e[got], sizeof(*e), MSG_WAITALL) != sizeof(*e)) {
            return got ? (ssize_t)(got * sizeof(*e)) : -1;
        }
        if (e[got++].type == EV_SYN) {
            break;
        }
    }
    return got * sizeof(*e);
}

const StandinKind standin_touch = {
    .kind = "touch",
    .open = touch_open,
    .ioctl = touch_ioctl,
    .read = touch_read,
};
