/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * framelink: a sub-MCU on Pioneer's subucom_spi driver. The player sends one
 * frame per TX ioctl and reads one frame back; the frame read is the row's
 * idle frame, sealed with a CRC-16/X-25 over the bytes before crc=, with the
 * changes the host sends on the panel row's port applied.
 *
 * Row args: unit=<n> size=<frame bytes> crc=<offset> idle=<hex bytes>
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#include "../standin.h"

static uint16_t crc_x25(const uint8_t *p, size_t n)
{
    uint16_t crc = 0xffff;

    while (n--) {
        crc ^= *p++;
        for (int i = 0; i < 8; i++) {
            crc = (crc & 1) ? (crc >> 1) ^ 0x8408 : crc >> 1;
        }
    }
    return ~crc;
}

static void seal(StandinDev *d)
{
    uint16_t crc = crc_x25(d->rx, d->crc_at);

    d->rx[d->crc_at] = crc & 0xff;
    d->rx[d->crc_at + 1] = crc >> 8;
}

/*
 * Lines "<unit> <byte> <bit> <0|1>" from the host, each applied to the frame
 * every open device of that unit returns.
 */
static void apply(const char *line)
{
    unsigned unit, byte, bit, on;

    if (sscanf(line, "%u %u %u %u", &unit, &byte, &bit, &on) != 4 || bit > 7) {
        return;
    }
    for (int fd = 0; fd < STANDIN_MAX_FD; fd++) {
        StandinDev *d = standin_devs[fd];

        if (d && d->kind == &standin_framelink && d->unit == unit && byte < d->crc_at) {
            if (on) {
                d->rx[byte] |= 1 << bit;
            } else {
                d->rx[byte] &= ~(1 << bit);
            }
            seal(d);
        }
    }
    standin_log("standin panel %u %u %u %u\n", unit, byte, bit, on);
}

static void *panel_thread(void *path)
{
    char line[64];
    size_t used = 0;

    for (;;) {
        int fd = open(path, O_RDONLY);
        ssize_t n;

        if (fd < 0) {
            sleep(1);
            continue;
        }
        while ((n = read(fd, line + used, sizeof(line) - 1 - used)) > 0) {
            char *end;

            used += n;
            line[used] = 0;
            while ((end = strchr(line, '\n'))) {
                *end = 0;
                apply(line);
                used -= end + 1 - line;
                memmove(line, end + 1, used + 1);
            }
            if (used == sizeof(line) - 1) {
                used = 0;
            }
        }
        close(fd);
        usleep(100000);
    }
    return NULL;
}

static void panel_start(void)
{
    const StandinRow *row = standin_row("panel");
    pthread_t t;

    if (row) {
        pthread_create(&t, NULL, panel_thread, (void *)row->path);
    }
}

static void framelink_open(StandinDev *d)
{
    static pthread_once_t panel_once = PTHREAD_ONCE_INIT;
    char idle[2 * STANDIN_FRAME_MAX + 1] = "";

    d->bits_per_word = 8;
    d->unit = standin_arg_ul(d->row, "unit", 0);
    d->size = standin_arg_ul(d->row, "size", 0);
    d->crc_at = standin_arg_ul(d->row, "crc", 0);
    if (d->size > STANDIN_FRAME_MAX || d->crc_at + 2 > d->size) {
        standin_log("standin %s: frame size 0x%x with its CRC at 0x%x does not fit\n",
                    d->row->path, d->size, d->crc_at);
        d->size = d->crc_at = 0;
        return;
    }
    standin_arg(d->row, "idle", idle, sizeof(idle));
    for (unsigned i = 0; i < d->crc_at && idle[2 * i] && idle[2 * i + 1]; i++) {
        sscanf(idle + 2 * i, "%2hhx", &d->rx[i]);
    }
    seal(d);
    pthread_once(&panel_once, panel_start);
}

static int framelink_ioctl(StandinDev *d, unsigned long req, void *arg)
{
    static const uint8_t tick = 1;
    uint8_t setup[16];

    switch ((uint32_t)req) {
    case 0x40107000:
        /* One TX frame, {u32 0x01000000, u32 len, u64 buf}; each answers one RX. */
        memcpy(setup, arg, sizeof(setup));
        if (d->writes++ < 2) {
            char hex[3 * sizeof(setup) + 1];

            for (size_t i = 0; i < sizeof(setup); i++) {
                sprintf(hex + 3 * i, " %02x", setup[i]);
            }
            standin_log("standin %s tx%s\n", d->row->path, hex);
        }
        send(d->peer, &tick, 1, MSG_DONTWAIT);
        return 0;
    case 0x80017001:
        *(uint8_t *)arg = d->timer_status;
        return 0;
    case 0x40017001:
        d->timer_status = *(uint8_t *)arg;
        standin_log("standin %s timer_status %u\n", d->row->path, d->timer_status);
        return 0;
    case 0x80047002:
        *(uint32_t *)arg = d->reg2;
        return 0;
    case 0x40047002:
        d->reg2 = *(uint32_t *)arg;
        standin_log("standin %s reg2 %u\n", d->row->path, d->reg2);
        return 0;
    case 0x80027003:
        *(uint16_t *)arg = d->bits_per_word;
        return 0;
    case 0x40027003:
        d->bits_per_word = *(uint16_t *)arg;
        standin_log("standin %s bits_per_word %u\n", d->row->path, d->bits_per_word);
        return 0;
    case 0x80047004:
        *(uint32_t *)arg = d->reg4;
        return 0;
    case 0x40047004:
        d->reg4 = *(uint32_t *)arg;
        standin_log("standin %s reg4 %u\n", d->row->path, d->reg4);
        return 0;
    }
    return -1;
}

static ssize_t framelink_read(StandinDev *d, int fd, void *buf, size_t n)
{
    uint8_t drain[64];

    while (recv(fd, drain, sizeof(drain), MSG_DONTWAIT) > 0) {
    }
    if (n > d->size) {
        n = d->size;
    }
    memcpy(buf, d->rx, n);
    return n;
}

const StandinKind standin_framelink = {
    .kind = "framelink",
    .open = framelink_open,
    .ioctl = framelink_ioctl,
    .read = framelink_read,
};
