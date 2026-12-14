/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The stand-in's tsc kind on the host, for tests/linux/test_standin_tsc.py: no
 * tablet thread; the tablet's range and its events come from stdin.
 *
 *   row <name> <path> <kind> <args...>   the touch controller's table row, opened
 *   range <xlo> <xhi> <ylo> <yhi>        the tablet's axes
 *   post <down> <x> <y>                  a tablet sample
 *   read                                 what the player reads, in hex, and
 *                                        whether the device was readable first
 */
#include <stdarg.h>
#include <stdlib.h>

#include "../../linux/standin/kinds/tsc.c"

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

unsigned long standin_arg_ul(const StandinRow *row, const char *key, unsigned long dflt)
{
    char v[32];

    return standin_arg(row, key, v, sizeof(v)) ? strtoul(v, NULL, 0) : dflt;
}

int main(void)
{
    static StandinRow row;
    static StandinDev d;
    char line[1024];
    int sv[2];

    tablet_started = 1;
    socketpair(AF_UNIX, SOCK_STREAM, 0, sv);
    d.row = &row;
    d.peer = sv[1];
    setvbuf(stdout, NULL, _IONBF, 0);
    while (fgets(line, sizeof(line), stdin)) {
        char *arg = strchr(line, ' ');
        int n = 0, down, x, y;

        line[strcspn(line, "\n")] = 0;
        arg = arg ? arg + 1 : line + strlen(line);
        if (!strncmp(line, "row ", 4)) {
            sscanf(arg, "%31s %63s %15s %n", row.name, row.path, row.kind, &n);
            snprintf(row.args, sizeof(row.args), "%s", arg + n);
            tsc_open(&d);
        } else if (!strncmp(line, "range ", 6)) {
            sscanf(arg, "%d %d %d %d", &ax[0].lo, &ax[0].hi, &ax[1].lo, &ax[1].hi);
        } else if (!strncmp(line, "post ", 5) && sscanf(arg, "%d %d %d", &down, &x, &y) == 3) {
            post(down, x, y);
        } else if (!strcmp(line, "read")) {
            struct pollfd p = { .fd = sv[0], .events = POLLIN };
            uint8_t s[6];
            int ready = poll(&p, 1, 0) == 1;

            tsc_read(&d, sv[0], s, sizeof(s));
            printf("%d %02x%02x%02x%02x%02x%02x %u\n", ready, s[0], s[1], s[2], s[3], s[4], s[5], read_down);
        }
    }
    return 0;
}
