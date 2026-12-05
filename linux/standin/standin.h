/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef STANDIN_H
#define STANDIN_H

#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#define STANDIN_MAX_FD 1024
#define STANDIN_MAX_ROWS 32
#define STANDIN_FRAME_MAX 0x100

/* One row of /etc/cdj-standin.tbl: name path kind key=value... */
typedef struct {
    char name[32];
    char path[64];
    char kind[16];
    char args[512];
} StandinRow;

typedef struct StandinDev StandinDev;

typedef struct {
    const char *kind;
    void (*open)(StandinDev *d);
    int (*ioctl)(StandinDev *d, unsigned long req, void *arg);
    ssize_t (*read)(StandinDev *d, int fd, void *buf, size_t n);
} StandinKind;

/* An open stand-in device: the player holds one end of a socket pair, so
 * close, poll and fcntl behave; a byte queued on the peer end makes it poll
 * readable. */
struct StandinDev {
    const StandinRow *row;
    const StandinKind *kind;
    int peer;
    unsigned reads, writes;

    /* framelink */
    unsigned unit, size, crc_at;
    uint8_t rx[STANDIN_FRAME_MAX];
    uint8_t timer_status;
    uint16_t bits_per_word;
    uint32_t reg2, reg4;

    /* gpio */
    uint8_t byte0;
};

extern StandinRow standin_rows[STANDIN_MAX_ROWS];
extern int standin_nrows;
extern StandinDev *standin_devs[STANDIN_MAX_FD];

void standin_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
void *standin_real(const char *sym);
const StandinRow *standin_row(const char *kind);
int standin_arg(const StandinRow *row, const char *key, char *buf, size_t len);
unsigned long standin_arg_ul(const StandinRow *row, const char *key, unsigned long dflt);

extern const StandinKind standin_framelink;
extern const StandinKind standin_gpio;

const char *standin_mailbox(const char *path, char *buf, size_t len);
void standin_patch_all(void);

#endif
