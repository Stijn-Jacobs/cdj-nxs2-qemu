/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The stand-in's fbdev kind on the host, for tests/linux/test_standin_fbdev.py:
 * an 8x6 screen in a file, its rows PITCH bytes apart, the player's framebuffer
 * in a file beside it, and no copying thread. stdin plays the player.
 *
 *   mode <bits> <yoffset> <width>    the pixel format, the page panned to, and
 *                            how much of the screen's width the player uses
 *   fill <y> <rows> <hex>    those rows of the player's framebuffer, all bytes <hex>
 *   short <bytes>            the next write to the screen takes no more than these
 *   fail                     the next write to the screen fails
 *   copy                     the thread's tick; prints "<y>+<rows>" for each
 *                            write to the screen
 *   show                     the first and the last pixel of each row of the screen
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <sys/ioctl.h>
#include <unistd.h>

#define W 8
#define H 6
/* More than the pixels take, as a display may have it. */
#define PITCH (W * 4 + 8)

static int screen_ioctl(int fd, unsigned long req, void *arg);
static ssize_t screen_write(int fd, const void *buf, size_t n, off_t at);
#define ioctl screen_ioctl
#define pwrite screen_write
#define pthread_create(t, attr, fn, arg) ((void)(t), (void)(fn), 0)
#include "../../linux/standin/kinds/fbdev.c"
#undef ioctl
#undef pwrite

static size_t most = SIZE_MAX;
static int fail;
static const char *screen_path;

static int screen_ioctl(int fd, unsigned long req, void *arg)
{
    (void)fd;
    if (req == FBIOGET_VSCREENINFO) {
        *(struct fb_var_screeninfo *)arg =
            (struct fb_var_screeninfo) { .xres = W, .yres = H, .xres_virtual = W, .yres_virtual = H, .bits_per_pixel = 32 };
    } else if (req == FBIOGET_FSCREENINFO) {
        *(struct fb_fix_screeninfo *)arg = (struct fb_fix_screeninfo) { .line_length = PITCH, .smem_len = PITCH * H };
    }
    return 0;
}

static ssize_t screen_write(int fd, const void *buf, size_t n, off_t at)
{
    if (fail) {
        fail = 0;
        errno = EIO;
        return -1;
    }
    n = n < most ? n : most;
    most = SIZE_MAX;
    printf("%g+%g ", (double)at / PITCH, (double)n / PITCH);
    return pwrite(fd, buf, n, at);
}

void standin_log(const char *fmt, ...)
{
    va_list ap;

    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
}

/* The screen's file, and beside it the player's framebuffer, on /dev/shm in the guest. */
static int open_here(const char *path, int flags, ...)
{
    char beside[4096];

    if (!strncmp(path, "/dev/shm/", 9)) {
        snprintf(beside, sizeof(beside), "%s.page", screen_path);
        return open(beside, flags, 0600);
    }
    return open(screen_path, flags);
}

void *standin_real(const char *sym)
{
    return !strcmp(sym, "open") ? (void *)open_here : dlsym(RTLD_NEXT, sym);
}

int main(int argc, char **argv)
{
    static StandinRow row = { .name = "screen", .path = "/dev/fb0", .kind = "fbdev" };
    StandinDev dev = { .row = &row };
    char line[80];
    unsigned a, b, c;

    screen_path = argv[argc - 1];
    fbdev_open(&dev);
    while (fgets(line, sizeof(line), stdin)) {
        if (sscanf(line, "mode %u %u %u", &a, &b, &c) == 3) {
            struct fb_var_screeninfo v = var;

            v.bits_per_pixel = a;
            v.yoffset = b;
            v.xres = c;
            fbdev_ioctl(&dev, FBIOPUT_VSCREENINFO, &v);
            fbdev_ioctl(&dev, FBIOPAN_DISPLAY, &v);
        } else if (sscanf(line, "fill %u %u %x", &a, &b, &c) == 3) {
            size_t pitch = W * var.bits_per_pixel / 8;

            memset(shadow + a * pitch, c, b * pitch);
        } else if (sscanf(line, "short %u", &a) == 1) {
            most = a;
        } else if (!strcmp(line, "fail\n")) {
            fail = 1;
        } else if (!strcmp(line, "copy\n")) {
            copy_changes();
            printf("\n");
        } else if (!strcmp(line, "show\n")) {
            uint32_t pixel[W];

            for (int y = 0; y < H && pread(screen_fd, pixel, sizeof(pixel), y * PITCH) == sizeof(pixel); y++) {
                printf("%08x:%08x ", pixel[0], pixel[W - 1]);
            }
            printf("\n");
        }
    }
    return 0;
}
