/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * loading: the player's loading screen on its X display, from the moment the
 * player starts until it maps its own window, which on the XDJ-AZ under TCG
 * is some fifty seconds of an otherwise black screen.
 *
 * Not a row of the table: the start script names the frame in
 * STANDIN_LOADING (XRGB8888 at the screen's size, as linux/image.py writes
 * it). The first process to load the stand-in is the player, and it takes the
 * name out of its environment, so the shells it starts show nothing.
 *
 * A window, because the root window's background never reaches the virtual
 * GPU's scanout under the players' X (xsetroot showed nothing), while a
 * window's contents do. A child process draws it, so nothing touches the
 * player's own Xlib; it is in the player's unit, which stops it with the
 * player. libX11 is the player's root file system's, found at run time.
 */
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#include "../standin.h"

typedef unsigned long XID;

/* Xlib's event and mask numbers, and where its event structs keep the window,
 * counted in longs: the type is the int in the first. */
enum { EXPOSE = 12, MAP_NOTIFY = 19, Z_PIXMAP = 2 };
#define EXPOSURE_MASK (1L << 15)
#define SUBSTRUCTURE_NOTIFY_MASK (1L << 19)
#define EXPOSE_WINDOW 4
#define MAP_WINDOW 5

static void show(const char *frame)
{
    void *x11 = dlopen("libX11.so.6", RTLD_NOW);
#define X(ret, name, ...) ret (*name)(__VA_ARGS__) = (ret (*)(__VA_ARGS__))dlsym(x11, #name)
    X(void *, XOpenDisplay, const char *);
    X(int, XDefaultScreen, void *);
    X(XID, XRootWindow, void *, int);
    X(int, XDisplayWidth, void *, int);
    X(int, XDisplayHeight, void *, int);
    X(void *, XDefaultVisual, void *, int);
    X(void *, XDefaultGC, void *, int);
    X(XID, XCreateSimpleWindow, void *, XID, int, int, unsigned, unsigned, unsigned, unsigned long, unsigned long);
    X(int, XSelectInput, void *, XID, long);
    X(int, XMapWindow, void *, XID);
    X(void *, XCreateImage, void *, void *, unsigned, int, int, char *, unsigned, unsigned, int, int);
    X(int, XPutImage, void *, XID, void *, void *, int, int, int, int, unsigned, unsigned);
    X(int, XFlush, void *);
    X(int, XNextEvent, void *, long *);
#undef X
    void *dpy = XOpenDisplay(NULL);
    long ev[24];
    int screen, w, h;
    char *pixels;
    FILE *f;
    void *image;
    XID win;

    if (!dpy) {
        standin_log("standin loading: no X display\n");
        return;
    }
    screen = XDefaultScreen(dpy);
    w = XDisplayWidth(dpy, screen);
    h = XDisplayHeight(dpy, screen);
    pixels = malloc((size_t)w * h * 4);
    f = fopen(frame, "rb");
    if (!f || fread(pixels, 4, (size_t)w * h, f) != (size_t)w * h) {
        standin_log("standin loading: %s is not a %dx%d frame\n", frame, w, h);
        return;
    }
    fclose(f);
    image = XCreateImage(dpy, XDefaultVisual(dpy, screen), 24, Z_PIXMAP, 0, pixels, w, h, 32, 0);
    win = XCreateSimpleWindow(dpy, XRootWindow(dpy, screen), 0, 0, w, h, 0, 0, 0);
    XSelectInput(dpy, win, EXPOSURE_MASK);
    XSelectInput(dpy, XRootWindow(dpy, screen), SUBSTRUCTURE_NOTIFY_MASK);
    XMapWindow(dpy, win);
    for (;;) {
        XNextEvent(dpy, ev);
        if ((int)ev[0] == EXPOSE && (XID)ev[EXPOSE_WINDOW] == win) {
            XPutImage(dpy, win, XDefaultGC(dpy, screen), image, 0, 0, 0, 0, w, h);
            XFlush(dpy);
        } else if ((int)ev[0] == MAP_NOTIFY && (XID)ev[MAP_WINDOW] != win) {
            /* The player's window, mapped over this one; this one goes when the child exits. */
            return;
        }
    }
}

void standin_loading(void)
{
    const char *frame = getenv("STANDIN_LOADING");

    if (!frame || fork()) {
        unsetenv("STANDIN_LOADING");
        return;
    }
    show(frame);
    _exit(0);
}
