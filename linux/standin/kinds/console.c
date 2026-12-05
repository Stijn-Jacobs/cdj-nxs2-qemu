/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * console: a vendor driver the player writes its log lines to. Each write
 * goes to the stand-in's log, which is the console, after the row's name.
 *
 * Row args: ioctl=1 takes every ioctl and answers one that reads with zeros,
 * for a driver whose set-up the player needs to succeed and nothing more.
 */
#include <string.h>

#include "../standin.h"

static int console_ioctl(StandinDev *d, unsigned long req, void *arg)
{
    if (!standin_arg_ul(d->row, "ioctl", 0)) {
        return -1;
    }
    /* _IOC_READ: the size the request names is filled in. */
    if ((req >> 31) && arg) {
        memset(arg, 0, (req >> 16) & 0x3fff);
    }
    return 0;
}

static ssize_t console_write(StandinDev *d, const void *buf, size_t n)
{
    const char *text = buf;

    standin_log("%s: %.*s%s", d->row->name, (int)n, text, n && text[n - 1] == '\n' ? "" : "\n");
    return n;
}

const StandinKind standin_console = {
    .kind = "console",
    .ioctl = console_ioctl,
    .write = console_write,
};
