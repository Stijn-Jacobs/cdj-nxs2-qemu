/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * mailbox: paths under a vendor /proc entry (the row's path, ending in *)
 * served from plain files in dir=<directory>, created empty when first
 * opened, so the guest's start script can write the events into them.
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#include "../standin.h"

const char *standin_mailbox(const char *path, char *buf, size_t len)
{
    for (int i = 0; path && i < standin_nrows; i++) {
        const StandinRow *row = &standin_rows[i];
        size_t prefix = strcspn(row->path, "*");
        char dir[64];
        int fd;

        if (strcmp(row->kind, "mailbox") || strncmp(path, row->path, prefix) ||
            !standin_arg(row, "dir", dir, sizeof(dir))) {
            continue;
        }
        snprintf(buf, len, "%s/%s", dir, strrchr(path, '/') + 1);
        if (access(buf, F_OK)) {
            fd = open(buf, O_WRONLY | O_CREAT, 0644);
            if (fd >= 0) {
                close(fd);
            }
            standin_log("standin %s -> %s\n", path, buf);
        }
        return buf;
    }
    return path;
}
