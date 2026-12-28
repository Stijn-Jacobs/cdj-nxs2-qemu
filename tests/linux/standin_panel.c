/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The stand-in's framelink kind on the host, for tests/linux/test_standin_panel.py:
 * the table rows and the player's calls come from stdin, one per line.
 *
 *   row <name> <path> <kind> <args...>   a table row
 *   open <row>                           the player opens the device of row n
 *   line <text>                          a line on the panel port
 *   read <row>                           the frame the player reads, in hex
 *   tx <row> <hex>                       a TX frame; lamp reports go to stdout
 *   wait <ms>                            before the next step
 *   word <row> <bits>                    the player sets the link's word size
 *   ready <row>                          whether the link turns readable within a second
 *   ticks <row> <ms>                     how often the link turned readable in that time
 *   epoll <ms>                           how long epoll_wait with that timeout takes, in ms
 *   close <row>                          the player closes the device of row n
 *   block                                the player writes an audio block
 *   threads                              the threads the stand-in runs
 *   gone                                 the panel port's host side closed
 *   controls                             the mixpanel row's controls frame, in hex
 *   keyrow <row>                         a row of the key table
 *   key <code> <value>                   a keyboard event: 1 press, 2 repeat, 0 release
 *   tick                                 one tick of the keys held down
 *   touch <down> <x> <y>                 a tablet sample, its range 0 to 32767
 *   gpio <row> <pin>                     the player opens row n's GPIO device on a pin
 *   gread <row>                          whether it polls readable, then the pin's level
 *   gwrite <row> <0|1>                   the player sets the pin's output level
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <stdarg.h>
#include <sys/epoll.h>

#include "../../linux/standin/kinds/framelink.c"
#include "../../linux/standin/kinds/gpio.c"
#include "../../linux/standin/kinds/mixpanel.c"
#include "../../linux/standin/kinds/tsc.c"

StandinRow standin_rows[STANDIN_MAX_ROWS];
int standin_nrows;
StandinDev *standin_devs[STANDIN_MAX_FD];
unsigned standin_blocks;

void standin_joglcd_tx(unsigned unit, const uint8_t *setup)
{
}

void standin_log(const char *fmt, ...)
{
    va_list ap;

    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
}

void *standin_real(const char *sym)
{
    return dlsym(RTLD_NEXT, sym);
}

const StandinRow *standin_row(const char *kind)
{
    for (int i = 0; i < standin_nrows; i++) {
        if (!strcmp(standin_rows[i].kind, kind)) {
            return &standin_rows[i];
        }
    }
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

int main(void)
{
    char line[1024];
    int fds[STANDIN_MAX_ROWS] = { 0 };

    panel_fd = 1;
    tablet_started = 1;
    ax[0].hi = ax[1].hi = 32767;
    setvbuf(stdout, NULL, _IONBF, 0);
    while (fgets(line, sizeof(line), stdin)) {
        char *arg = strchr(line, ' ');
        int fd, n = 0;

        line[strcspn(line, "\n")] = 0;
        arg = arg ? arg + 1 : line + strlen(line);
        if (!strncmp(line, "row ", 4)) {
            StandinRow *r = &standin_rows[standin_nrows++];

            sscanf(arg, "%31s %63s %15s %n", r->name, r->path, r->kind, &n);
            snprintf(r->args, sizeof(r->args), "%s", arg + n);
        } else if (!strncmp(line, "open ", 5)) {
            StandinDev *d = calloc(1, sizeof(*d));
            int sv[2];

            socketpair(AF_UNIX, SOCK_STREAM, 0, sv);
            d->row = &standin_rows[atoi(arg)];
            d->kind = &standin_framelink;
            d->peer = sv[1];
            standin_framelink.open(d);
            standin_devs[sv[0]] = d;
            fds[atoi(arg)] = sv[0];
        } else if (!strncmp(line, "line ", 5)) {
            if (!mix_row && (mix_row = standin_row("mixpanel"))) {
                mix_configure();
            }
            panel_line(arg);
        } else if (!strcmp(line, "block")) {
            standin_blocks++;
        } else if (!strcmp(line, "controls")) {
            for (unsigned i = 0; i < size; i++) {
                printf("%02x", controls[i]);
            }
            putchar('\n');
        } else if (!strncmp(line, "read ", 5)) {
            uint8_t frame[STANDIN_FRAME_MAX];

            fd = fds[atoi(arg)];
            n = standin_framelink.read(standin_devs[fd], fd, frame, sizeof(frame));
            for (int i = 0; i < n; i++) {
                printf("%02x", frame[i]);
            }
            printf("\n");
        } else if (!strncmp(line, "tx ", 3)) {
            uint8_t frame[STANDIN_FRAME_MAX] = { 0 }, setup[16] = { 0, 0, 0, 1 };
            uint64_t buf = (uintptr_t)frame;
            uint32_t len = 0;
            char *hex;

            fd = fds[strtol(arg, &hex, 0)];
            while (*hex == ' ') {
                hex++;
            }
            while (len < sizeof(frame) && sscanf(hex + 2 * len, "%2hhx", &frame[len]) == 1) {
                len++;
            }
            memcpy(setup + 4, &len, sizeof(len));
            memcpy(setup + 8, &buf, sizeof(buf));
            standin_framelink.ioctl(standin_devs[fd], 0x40107000, setup);
        } else if (!strncmp(line, "wait ", 5)) {
            usleep(1000 * atoi(arg));
        } else if (!strncmp(line, "word ", 5)) {
            char *bits;
            uint16_t word;

            fd = fds[strtol(arg, &bits, 0)];
            word = atoi(bits);
            standin_framelink.ioctl(standin_devs[fd], 0x40027003, &word);
        } else if (!strncmp(line, "ready ", 6)) {
            struct pollfd p = { .fd = fds[atoi(arg)], .events = POLLIN };

            printf("%d\n", poll(&p, 1, 1000) == 1);
        } else if (!strncmp(line, "ticks ", 6)) {
            long end;
            int ms, left;
            char byte;

            sscanf(arg, "%d %d", &fd, &ms);
            fd = fds[fd];
            for (end = now_ms() + ms; (left = end - now_ms()) > 0;) {
                struct pollfd p = { .fd = fd, .events = POLLIN };

                if (poll(&p, 1, left) == 1 && recv(fd, &byte, 1, MSG_DONTWAIT) == 1) {
                    n++;
                }
            }
            printf("%d\n", n);
        } else if (!strncmp(line, "epoll ", 6)) {
            struct epoll_event e;
            struct timespec from, to;
            int ep = epoll_create1(0);

            clock_gettime(CLOCK_MONOTONIC, &from);
            epoll_wait(ep, &e, 1, atoi(arg));
            clock_gettime(CLOCK_MONOTONIC, &to);
            close(ep);
            printf("%.2f\n", (to.tv_sec - from.tv_sec) * 1e3 + (to.tv_nsec - from.tv_nsec) / 1e6);
        } else if (!strncmp(line, "close ", 6)) {
            fd = fds[atoi(arg)];
            standin_framelink.close(standin_devs[fd]);
            close(standin_devs[fd]->peer);
            free(standin_devs[fd]);
            standin_devs[fd] = NULL;
            close(fd);
        } else if (!strcmp(line, "threads")) {
            DIR *tasks = opendir("/proc/self/task");

            while (readdir(tasks)) {
                n++;
            }
            closedir(tasks);
            printf("%d\n", n - 2);
        } else if (!strcmp(line, "gone")) {
            release_all();
        } else if (!strncmp(line, "keyrow ", 7)) {
            key_row(arg);
        } else if (!strncmp(line, "key ", 4)) {
            unsigned code;
            int value;

            if (sscanf(arg, "%u %d", &code, &value) == 2) {
                key_event(code, value);
            }
        } else if (!strcmp(line, "tick")) {
            keys_tick();
        } else if (!strncmp(line, "touch ", 6)) {
            int down, x, y;

            if (sscanf(arg, "%d %d %d", &down, &x, &y) == 3) {
                post(down, x, y);
            }
        } else if (!strncmp(line, "gpio ", 5)) {
            StandinDev *d = calloc(1, sizeof(*d));
            int sv[2], row, pin;

            sscanf(arg, "%d %i", &row, &pin);
            socketpair(AF_UNIX, SOCK_STREAM, 0, sv);
            d->row = &standin_rows[row];
            d->kind = &standin_gpio;
            d->peer = sv[1];
            d->pin = pin;
            standin_gpio.open(d);
            standin_devs[sv[0]] = d;
            fds[row] = sv[0];
        } else if (!strncmp(line, "gread ", 6)) {
            struct pollfd p = { .fd = fds[atoi(arg)], .events = POLLIN };
            int readable = poll(&p, 1, 0);
            uint8_t level;

            standin_gpio.read(standin_devs[p.fd], p.fd, &level, 1);
            printf("gpio %d %u\n", readable, level);
        } else if (!strncmp(line, "gwrite ", 7)) {
            uint8_t level = atoi(strchr(arg, ' '));

            standin_gpio.write(standin_devs[fds[atoi(arg)]], &level, 1);
        }
    }
    return 0;
}
