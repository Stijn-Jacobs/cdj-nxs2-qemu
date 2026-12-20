/* SPDX-License-Identifier: GPL-2.0-or-later */
/* A panel's own DATA FL display, for the panels that do not use the CDJ-850's. */
#ifndef CDJ850_VFD_DISPLAY_H
#define CDJ850_VFD_DISPLAY_H
struct FlCanvas;
struct VMStateDescription;

typedef struct VfdDisplay {
    int width, height;
    void (*render)(struct FlCanvas *canvas, void *state);
    void *state;
    const struct VMStateDescription *vmstate;
} VfdDisplay;
#endif
