/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * fbdev: the player's framebuffer, for a player whose DirectFB sets a pixel
 * format the virtual machine's display cannot show. The kernel's DRM
 * framebuffer keeps the format it was made with (XRGB8888 on virtio-gpu) and
 * refuses any other, so the player gets a framebuffer of its own instead: it
 * sets whatever 16 or 32 bits per pixel geometry fits, maps it, pans it, and a
 * thread copies the visible page into the real /dev/fb0 thirty times a
 * second, converting RGB565 to XRGB8888 on the way. What changed since the
 * last copy goes out in one write(), from the first changed row to the last,
 * so that no half of a picture is passed on by itself. The DRM framebuffer
 * passes a write on at once, where it passes mapped writes on only every 50 ms
 * (deferred I/O at HZ / 20) and takes a page fault for each page of every
 * picture.
 *
 * A wait for vsync ends at the next refresh of the 60 Hz panel, as on the
 * unit, whatever the copy's rate.
 *
 * Row args: none. The real /dev/fb0's size is the screen's, and the player's
 * framebuffer holds three pages of it at 32 bits per pixel, in a deleted file
 * on /dev/shm: each of the player's mappings is a mapping of its own, so one
 * the player unmaps leaves the others in place.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#include "../standin.h"

#define PAGES 3
#define REFRESH_NS (1000000000L / 60)
#define FBIO_WAITFORVSYNC_REQ 0x40044620

static struct fb_var_screeninfo var, real_var;
static struct fb_fix_screeninfo real_fix;
/* The page as last copied, and in the screen's format; one buffer at 32 bits. */
static uint8_t *shadow, *shown, *screen;
static size_t shadow_len;
static int shadow_fd = -1, screen_fd = -1;
/* Set by a new geometry: every row is copied again, whatever it held. */
static int redraw = 1;
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;

/*
 * Whether two rows hold the same pixels. Not memcmp: the i.MX6 players' C
 * library compares a byte at a time, and a 1280x800 page took it some 100 ms
 * of a virtual CPU, so the copy never rested and starved the audio thread.
 * Eight bytes at a time, four to a test, it is a quarter of that and less. The
 * rows start word aligned.
 */
static int same_row(const uint8_t *a, const uint8_t *b, size_t n)
{
    typedef uint64_t __attribute__((may_alias)) word;
    const word *x = (const word *)a, *y = (const word *)b;
    size_t i = 0;

    for (; i + 4 <= n / 8; i += 4) {
        if ((x[i] ^ y[i]) | (x[i + 1] ^ y[i + 1]) | (x[i + 2] ^ y[i + 2]) | (x[i + 3] ^ y[i + 3])) {
            return 0;
        }
    }
    return !memcmp(a + i * 8, b + i * 8, n - i * 8);
}

static void convert_row(uint32_t *out, const uint8_t *in, unsigned width)
{
    for (unsigned x = 0; x < width; x++) {
        unsigned p = in[2 * x] | in[2 * x + 1] << 8;
        unsigned r = p >> 11, g = p >> 5 & 0x3f, b = p & 0x1f;

        out[x] = (r << 3 | r >> 2) << 16 | (g << 2 | g >> 4) << 8 | (b << 3 | b >> 2);
    }
}

/* The screen's rows from first up to end, out of `from`; whether all of them went. */
static int show_rows(const uint8_t *from, unsigned first, unsigned end)
{
    size_t at = (size_t)first * real_fix.line_length, stop = (size_t)end * real_fix.line_length;

    while (at < stop) {
        ssize_t n = pwrite(screen_fd, from + at, stop - at, at);

        if (n > 0) {
            at += n;
        } else if (n == 0 || errno != EINTR) {
            return 0;
        }
    }
    return 1;
}

/*
 * Sleeps to the next tick of a grid of period_ns. A player that draws and then
 * waits for vsync flips at the next refresh, as on the unit; a whole frame's
 * sleep after its drawing made each of its frames that much longer.
 */
static void wait_tick(long period_ns)
{
    struct timespec t;
    long long ns;

    clock_gettime(CLOCK_MONOTONIC, &t);
    ns = ((long long)t.tv_sec * 1000000000L + t.tv_nsec) / period_ns * period_ns + period_ns;
    t.tv_sec = ns / 1000000000L;
    t.tv_nsec = ns % 1000000000L;
    clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &t, NULL);
}

/* What changed in the visible page since the last copy, to the screen. */
static void copy_changes(void)
{
    static int failed;
    unsigned bpp, pitch, width, height, top = 0, end = 0;
    const uint8_t *out;
    size_t first;

    pthread_mutex_lock(&lock);
    bpp = var.bits_per_pixel;
    pitch = var.xres_virtual * bpp / 8;
    width = var.xres < real_var.xres ? var.xres : real_var.xres;
    height = var.yres < real_var.yres ? var.yres : real_var.yres;
    first = (size_t)var.yoffset * pitch + var.xoffset * bpp / 8;
    out = bpp == 32 ? shown : screen;
    if ((bpp == 16 || bpp == 32) && first + (size_t)height * pitch <= shadow_len) {
        if (redraw) {
            /* Beside a smaller picture nothing of the last one stays. */
            memset(shown, 0, (size_t)real_var.yres * real_fix.line_length);
            memset(screen, 0, (size_t)real_var.yres * real_fix.line_length);
            end = real_var.yres;
        }
        for (unsigned y = 0; y < height; y++) {
            const uint8_t *row = shadow + first + (size_t)y * pitch;
            uint8_t *last = shown + (size_t)y * real_fix.line_length;

            if (!redraw && same_row(last, row, width * bpp / 8)) {
                continue;
            }
            memcpy(last, row, width * bpp / 8);
            if (bpp == 16) {
                convert_row((uint32_t *)(screen + (size_t)y * real_fix.line_length), last, width);
            }
            if (!redraw) {
                top = end ? top : y;
                end = y + 1;
            }
        }
        redraw = 0;
    }
    pthread_mutex_unlock(&lock);
    /* Not under the lock: the player's next pan does not wait for the screen. */
    if (!show_rows(out, top, end)) {
        if (!failed++) {
            standin_log("standin: the screen took no picture (%s); trying again\n", strerror(errno));
        }
        pthread_mutex_lock(&lock);
        redraw = 1;
        pthread_mutex_unlock(&lock);
    }
}

static void *blit_thread(void *unused)
{
    for (;;) {
        wait_tick(2 * REFRESH_NS);
        copy_changes();
    }
    return unused;
}

static void fbdev_open(StandinDev *d)
{
    int (*real_open)(const char *, int, ...) = standin_real("open");
    pthread_t t;
    int fd;

    if (shadow) {
        return;
    }
    fd = real_open(d->row->path, O_RDWR);
    if (fd < 0 || ioctl(fd, FBIOGET_VSCREENINFO, &real_var) || ioctl(fd, FBIOGET_FSCREENINFO, &real_fix) ||
        real_var.bits_per_pixel != 32) {
        standin_log("standin %s: no 32 bits per pixel framebuffer to show the player's on\n", d->row->path);
        return;
    }
    /* With no console on it, the display stays off until a mode is set. */
    real_var.activate = FB_ACTIVATE_NOW | FB_ACTIVATE_FORCE;
    ioctl(fd, FBIOPUT_VSCREENINFO, &real_var);
    screen_fd = fd;
    shadow_len = (size_t)real_var.xres * real_var.yres * 4 * PAGES;
    shadow_fd = real_open("/dev/shm/cdj-fbdev", O_RDWR | O_CREAT | O_TRUNC, 0600);
    unlink("/dev/shm/cdj-fbdev");
    if (shadow_fd < 0 || ftruncate(shadow_fd, shadow_len)) {
        standin_log("standin %s: no room on /dev/shm for the player's framebuffer\n", d->row->path);
        return;
    }
    shadow = mmap(NULL, shadow_len, PROT_READ | PROT_WRITE, MAP_SHARED, shadow_fd, 0);
    shown = calloc(real_var.yres, real_fix.line_length);
    screen = calloc(real_var.yres, real_fix.line_length);
    if (shadow == MAP_FAILED || !shown || !screen) {
        standin_log("standin %s: no memory for the player's framebuffer\n", d->row->path);
        shadow = NULL;
        return;
    }
    var = real_var;
    var.yres_virtual = var.yres * PAGES;
    var.xoffset = var.yoffset = 0;
    standin_log("standin %s: %ux%u, shown on the real one\n", d->row->path, var.xres, var.yres);
    pthread_create(&t, NULL, blit_thread, NULL);
}

static int fbdev_ioctl(StandinDev *d, unsigned long req, void *arg)
{
    struct fb_var_screeninfo *v = arg;
    struct fb_fix_screeninfo *fix = arg;

    switch (req) {
    case FBIOGET_VSCREENINFO:
        *v = var;
        return 0;
    case FBIOPUT_VSCREENINFO:
        if ((v->bits_per_pixel != 16 && v->bits_per_pixel != 32) ||
            (size_t)v->xres_virtual * v->yres_virtual * v->bits_per_pixel / 8 > shadow_len) {
            standin_log("standin %s: %ux%u virtual %ux%u at %u bits refused\n", d->row->path, v->xres, v->yres,
                        v->xres_virtual, v->yres_virtual, v->bits_per_pixel);
            return -1;
        }
        if ((v->activate & FB_ACTIVATE_MASK) != FB_ACTIVATE_TEST) {
            pthread_mutex_lock(&lock);
            var = *v;
            redraw = 1;
            pthread_mutex_unlock(&lock);
        }
        return 0;
    case FBIOPAN_DISPLAY:
        pthread_mutex_lock(&lock);
        var.xoffset = v->xoffset;
        var.yoffset = v->yoffset;
        pthread_mutex_unlock(&lock);
        return 0;
    case FBIOGET_FSCREENINFO:
        *fix = real_fix;
        fix->smem_len = shadow_len;
        fix->line_length = var.xres_virtual * var.bits_per_pixel / 8;
        fix->ypanstep = 1;
        return 0;
    case FBIO_WAITFORVSYNC_REQ:
        wait_tick(REFRESH_NS);
        return 0;
    }
    /* Colour maps, blanking and the SoC's own requests: nothing to do. */
    return 0;
}

static void *fbdev_mmap(StandinDev *d, void *addr, size_t len, int prot)
{
    standin_log("standin %s mapped (%zu bytes)\n", d->row->path, len);
    return len <= shadow_len ? mmap(addr, len, prot, MAP_SHARED, shadow_fd, 0) : MAP_FAILED;
}

const StandinKind standin_fbdev = {
    .kind = "fbdev",
    .open = fbdev_open,
    .ioctl = fbdev_ioctl,
    .mmap = fbdev_mmap,
};
