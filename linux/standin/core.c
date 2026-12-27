/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * LD_PRELOAD stand-in for the board devices a Linux player opens, run inside
 * the guest. What it serves comes from /etc/cdj-standin.tbl, one device or
 * feature per row; each kind of row is implemented in kinds/.
 *
 * Log lines go to stderr, which the player's unit sends to the console.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ipc.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <unistd.h>

#include "standin.h"

#define TABLE "/etc/cdj-standin.tbl"

StandinRow standin_rows[STANDIN_MAX_ROWS];
int standin_nrows;
StandinDev *standin_devs[STANDIN_MAX_FD];

static const StandinKind *const kinds[] = {
    &standin_framelink, &standin_gpio, &standin_i2creg, &standin_console, &standin_mem,
    &standin_fbdev, &standin_tsc, &standin_touch, &standin_joglcd, &standin_rtl8309n,
    &standin_mixpanel,
};

void standin_log(const char *fmt, ...)
{
    char line[512];
    va_list ap;

    va_start(ap, fmt);
    vsnprintf(line, sizeof(line), fmt, ap);
    va_end(ap);
    fputs(line, stderr);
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

static void load_table(void)
{
    FILE *f = fopen(TABLE, "r");
    char line[sizeof(standin_rows[0].args) + 128];

    if (!f) {
        return;
    }
    while (fgets(line, sizeof(line), f) && standin_nrows < STANDIN_MAX_ROWS) {
        StandinRow *r = &standin_rows[standin_nrows];
        int args = 0;

        line[strcspn(line, "\n")] = 0;
        if (sscanf(line, "%31s %63s %15s %n", r->name, r->path, r->kind, &args) < 3) {
            continue;
        }
        snprintf(r->args, sizeof(r->args), "%s", line + args);
        standin_nrows++;
    }
    fclose(f);
}

__attribute__((constructor)) static void standin_init(void)
{
    load_table();
    standin_patch_all();
    standin_loading();
}

static const StandinRow *device_row(const char *path, const StandinKind **kind)
{
    for (int i = 0; path && i < standin_nrows; i++) {
        if (strcmp(path, standin_rows[i].path)) {
            continue;
        }
        for (size_t k = 0; k < sizeof(kinds) / sizeof(kinds[0]); k++) {
            if (!strcmp(standin_rows[i].kind, kinds[k]->kind)) {
                *kind = kinds[k];
                return &standin_rows[i];
            }
        }
    }
    return NULL;
}

static int dev_open(const StandinRow *row, const StandinKind *kind)
{
    int sv[2];
    StandinDev *d;

    if (socketpair(AF_UNIX, SOCK_STREAM, 0, sv) < 0) {
        return -1;
    }
    if (sv[0] >= STANDIN_MAX_FD) {
        close(sv[0]);
        close(sv[1]);
        errno = EMFILE;
        return -1;
    }
    d = calloc(1, sizeof(*d));
    d->row = row;
    d->kind = kind;
    d->peer = sv[1];
    if (kind->open) {
        kind->open(d);
    }
    standin_devs[sv[0]] = d;
    standin_log("standin open %s -> fd %d\n", row->path, sv[0]);
    return sv[0];
}

static StandinDev *dev_of(int fd)
{
    return fd >= 0 && fd < STANDIN_MAX_FD ? standin_devs[fd] : NULL;
}

int open(const char *path, int flags, ...)
{
    static int (*real)(const char *, int, ...);
    const StandinKind *kind;
    const StandinRow *row = device_row(path, &kind);
    char redirect[128];
    mode_t mode = 0;
    va_list ap;

    if (row) {
        return dev_open(row, kind);
    }
    if (!real) {
        real = standin_real("open");
    }
    va_start(ap, flags);
    if (flags & (O_CREAT | O_TMPFILE)) {
        mode = va_arg(ap, mode_t);
    }
    va_end(ap);
    path = standin_mailbox(path, redirect, sizeof(redirect), &flags);
    return real(path, flags, mode);
}

int open64(const char *path, int flags, ...) __attribute__((alias("open")));

int openat(int dirfd, const char *path, int flags, ...)
{
    static int (*real)(int, const char *, int, ...);
    const StandinKind *kind;
    const StandinRow *row = device_row(path, &kind);
    char redirect[128];
    mode_t mode = 0;
    va_list ap;

    if (row) {
        return dev_open(row, kind);
    }
    if (!real) {
        real = standin_real("openat");
    }
    va_start(ap, flags);
    if (flags & (O_CREAT | O_TMPFILE)) {
        mode = va_arg(ap, mode_t);
    }
    va_end(ap);
    path = standin_mailbox(path, redirect, sizeof(redirect), &flags);
    return real(dirfd, path, flags, mode);
}

FILE *fopen(const char *path, const char *mode)
{
    static FILE *(*real)(const char *, const char *);
    char redirect[128];
    int flags = mode[0] == 'r' && !strchr(mode, '+') ? O_RDONLY : O_WRONLY;

    if (!real) {
        real = standin_real("fopen");
    }
    path = standin_mailbox(path, redirect, sizeof(redirect), &flags);
    return real(path, mode);
}

FILE *fopen64(const char *path, const char *mode) __attribute__((alias("fopen")));

int close(int fd)
{
    static int (*real)(int);
    StandinDev *d = dev_of(fd);

    if (!real) {
        real = standin_real("close");
    }
    if (d) {
        standin_log("standin close %s (reads %u writes %u)\n", d->row->path, d->reads, d->writes);
        standin_devs[fd] = NULL;
        if (d->kind->close) {
            d->kind->close(d);
        }
        real(d->peer);
        free(d);
    }
    return real(fd);
}

int ioctl(int fd, unsigned long req, ...)
{
    static int (*real)(int, unsigned long, ...);
    StandinDev *d = dev_of(fd);
    va_list ap;
    void *arg;

    va_start(ap, req);
    arg = va_arg(ap, void *);
    va_end(ap);
    if (!d) {
        const StandinKind *kind;
        const StandinRow *row = (req == SIOCGMIIREG || req == SIOCSMIIREG) && arg ? device_row(arg, &kind) : NULL;

        /* The ifreq starts with the interface name, which a row's path names. */
        if (row && kind->mii) {
            if (kind->mii(row, req, arg) == 0) {
                return 0;
            }
            errno = EINVAL;
            return -1;
        }
        if (!real) {
            real = standin_real("ioctl");
        }
        return real(fd, req, arg);
    }
    if (d->kind->ioctl && d->kind->ioctl(d, req, arg) == 0) {
        return 0;
    }
    standin_log("standin %s ioctl 0x%08lx unknown\n", d->row->path, req);
    errno = ENOTTY;
    return -1;
}

ssize_t read(int fd, void *buf, size_t n)
{
    static ssize_t (*real)(int, void *, size_t);
    StandinDev *d = dev_of(fd);

    if (d) {
        if (d->reads++ < 4) {
            standin_log("standin %s read %zu\n", d->row->path, n);
        }
        return d->kind->read ? d->kind->read(d, fd, buf, n) : 0;
    }
    if (!real) {
        real = standin_real("read");
    }
    return real(fd, buf, n);
}

ssize_t write(int fd, const void *buf, size_t n)
{
    static ssize_t (*real)(int, const void *, size_t);
    StandinDev *d = dev_of(fd);

    if (d && d->kind->write) {
        d->writes++;
        return d->kind->write(d, buf, n);
    }
    if (d) {
        if (d->writes++ < 4) {
            char hex[3 * 48 + 1] = "";

            for (size_t i = 0; i < n && i < 48; i++) {
                sprintf(hex + 3 * i, " %02x", ((const uint8_t *)buf)[i]);
            }
            standin_log("standin %s write %zu:%s\n", d->row->path, n, hex);
        }
        return n;
    }
    if (!real) {
        real = standin_real("write");
    }
    return real(fd, buf, n);
}

/* The stand-in devices are character devices: a seek only moves the offset,
 * which picks the pin on a GPIO device. */
off_t lseek(int fd, off_t off, int whence)
{
    static off_t (*real)(int, off_t, int);
    StandinDev *d = dev_of(fd);

    if (d) {
        d->pin = off;
        return off;
    }
    if (!real) {
        real = standin_real("lseek");
    }
    return real(fd, off, whence);
}

/* Every other mapping is made with the system call itself: an allocator maps
 * its first arena before malloc works, and resolving libc's mmap with dlsym
 * would allocate (jemalloc then waits on its own init lock). */
static void *sys_mmap(void *addr, size_t len, int prot, int flags, int fd, off64_t off)
{
#ifdef SYS_mmap2
    return (void *)syscall(SYS_mmap2, addr, len, prot, flags, fd, (long)(off >> 12));
#else
    return (void *)syscall(SYS_mmap, addr, len, prot, flags, fd, off);
#endif
}

void *mmap(void *addr, size_t len, int prot, int flags, int fd, off_t off)
{
    StandinDev *d = dev_of(fd);

    if (d && d->kind->mmap) {
        return d->kind->mmap(d, addr, len, prot);
    }
    return sys_mmap(addr, len, prot, flags, fd, off);
}

/* A 32-bit player maps with a 64-bit offset as well. */
void *mmap64(void *addr, size_t len, int prot, int flags, int fd, off64_t off)
{
    StandinDev *d = dev_of(fd);

    if (d && d->kind->mmap) {
        return d->kind->mmap(d, addr, len, prot);
    }
    return sys_mmap(addr, len, prot, flags, fd, off);
}

int reboot(int how)
{
    standin_log("standin reboot(0x%x) from %p refused\n", how, __builtin_return_address(0));
    errno = EPERM;
    return -1;
}

/*
 * The player runs as root on the unit, where IPC permission bits are not
 * checked; it creates its key-store semaphores and shared memory without
 * owner bits, which locks a normal user out of its own objects.
 */
int semget(key_t key, int nsems, int flags)
{
    static int (*real)(key_t, int, int);

    if (!real) {
        real = standin_real("semget");
    }
    return real(key, nsems, flags | 0600);
}

int shmget(key_t key, size_t size, int flags)
{
    static int (*real)(key_t, size_t, int);

    if (!real) {
        real = standin_real("shmget");
    }
    return real(key, size, flags | 0600);
}

#ifdef __arm__
/*
 * The XDJ-XZ rebuilds its LED table in one thread, every entry cleared and
 * then copied back, while each deck's jog CPU thread reads it unlocked and
 * divides by a blinking LED's period to find its phase. A reader caught in
 * that gap divides by zero, which the player's libgcc turns into SIGFPE: the
 * player died as the end-of-track warning started to blink. On the unit the
 * gap lasts nanoseconds; on an emulated CPU a reader can sit in it far longer.
 * libgcc calls this on a 64-bit division by zero and returns its result as the
 * quotient: the saturated one it passes in.
 */
long long __aeabi_ldiv0(long long saturated)
{
    standin_log("standin: 64-bit division by zero from %p\n", __builtin_return_address(0));
    return saturated;
}
#endif
