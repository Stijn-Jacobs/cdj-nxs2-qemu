/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * onelibrary: opens the rekordbox OneLibrary (PIONEER/rekordbox/
 * exportLibrary.db) on a USB stick or SD card. Row args:
 *
 *   under=<dir>[,<dir>...]   the mount folders of the player's removable media
 *
 * The player decrypts the key it passes to sqlite3_key with a file every unit
 * is given at the factory, which no update carries, so on the virtual machine
 * the key is wrong and the library falls back to folder browsing. For a
 * database under one of the mount folders the key is replaced with the
 * passphrase rekordbox encrypts every export with; any other database keeps
 * the player's own key.
 *
 * Without an onelibrary row every call goes straight to SQLCipher.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <string.h>

#include "../standin.h"

/*
 * rekordbox's export passphrase, the same on every stick. It is public: the
 * pyrekordbox project (pyrekordbox/onelibrary/database.py) opens exports with
 * it, stored there obfuscated and read with utils.deobfuscate.
 */
static const char export_passphrase[] = "r8gddnr4k847830ar6cqzbkk0el6qytmb3trbbx805jm74vez64i5o8fnrqryqls";

static int on_media(const StandinRow *row, const char *path)
{
    char under[256], *save;

    if (!path || !standin_arg(row, "under", under, sizeof(under))) {
        return 0;
    }
    for (char *dir = strtok_r(under, ",", &save); dir; dir = strtok_r(NULL, ",", &save)) {
        if (!strncmp(path, dir, strlen(dir))) {
            return 1;
        }
    }
    return 0;
}

int sqlite3_key(void *db, const void *key, int len)
{
    static int (*real)(void *, const void *, int);
    static const char *(*db_filename)(void *, const char *);
    const StandinRow *row = standin_row("onelibrary");
    const char *path;

    if (!real) {
        real = standin_real("sqlite3_key");
        db_filename = dlsym(RTLD_DEFAULT, "sqlite3_db_filename");
    }
    if (!row) {
        return real(db, key, len);
    }
    path = db_filename(db, "main");
    if (!on_media(row, path)) {
        return real(db, key, len);
    }
    standin_log("standin %s: export passphrase for %s\n", row->name, path);
    return real(db, export_passphrase, sizeof(export_passphrase) - 1);
}
