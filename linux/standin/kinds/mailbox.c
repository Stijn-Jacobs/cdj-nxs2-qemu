/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * mailbox: paths under a vendor /proc entry (the row's path, ending in *)
 * served from plain files in dir=<directory>, created empty when first
 * opened, so the guest's start script can write the events into them.
 *
 * With fifo=1 each is a named pipe instead, opened for reading and writing so
 * the open never waits for a writer and the player never reads end of file:
 * for a player that waits in poll() for each event and reads it as one
 * message, as from the vendor kernel's own entry.
 *
 * With once=1 a message is handed out once, as the vendor entry does: a
 * player that opens the entry again for each look would otherwise take the
 * same message every time. Each open for reading takes the file's message
 * away to <file>.read and leaves the file empty for the next one.
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "../standin.h"

const char *standin_mailbox(const char *path, char *buf, size_t len, int *flags)
{
    for (int i = 0; path && i < standin_nrows; i++) {
        const StandinRow *row = &standin_rows[i];
        size_t prefix = strcspn(row->path, "*");
        int fifo = standin_arg_ul(row, "fifo", 0);
        int once = standin_arg_ul(row, "once", 0);
        struct stat st;
        char dir[64];
        int fd;

        if (strcmp(row->kind, "mailbox") || strncmp(path, row->path, prefix) ||
            !standin_arg(row, "dir", dir, sizeof(dir))) {
            continue;
        }
        snprintf(buf, len, "%s/%s", dir, strrchr(path, '/') + 1);
        if (access(buf, F_OK)) {
            if (fifo) {
                mkfifo(buf, 0644);
            } else if ((fd = open(buf, O_WRONLY | O_CREAT, 0644)) >= 0) {
                close(fd);
            }
            standin_log("standin %s -> %s\n", path, buf);
        }
        if (fifo && flags) {
            *flags = (*flags & ~O_ACCMODE) | O_RDWR;
        }
        if (once && flags && (*flags & O_ACCMODE) == O_RDONLY && !stat(buf, &st) && st.st_size) {
            char taken[sizeof(dir) + 64];

            snprintf(taken, sizeof(taken), "%s.read", buf);
            if (!rename(buf, taken) && (fd = open(buf, O_WRONLY | O_CREAT, 0644)) >= 0) {
                close(fd);
            }
            snprintf(buf, len, "%s", taken);
        }
        return buf;
    }
    return path;
}
