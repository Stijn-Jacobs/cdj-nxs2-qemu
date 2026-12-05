/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * console: a vendor driver the player writes its log lines to. Each write
 * goes to the stand-in's log, which is the console, after the row's name.
 */
#include "../standin.h"

static ssize_t console_write(StandinDev *d, const void *buf, size_t n)
{
    const char *text = buf;

    standin_log("%s: %.*s%s", d->row->name, (int)n, text, n && text[n - 1] == '\n' ? "" : "\n");
    return n;
}

const StandinKind standin_console = {
    .kind = "console",
    .write = console_write,
};
