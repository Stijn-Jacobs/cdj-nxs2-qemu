/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * joglcd: the on-jog displays, sent to the host as pictures on the panel port.
 *
 * A player gets them on screen one of two ways, and its row names which:
 *
 *   drm=<driver>   the player draws the display itself through a DRM device it
 *                  opens by driver name. The CDJ-3000X opens "rockchip", takes
 *                  the connector DSI-2 and its 1280x240 mode, maps two
 *                  XRGB8888 dumb buffers and puts them on the plane in turn
 *                  with atomic commits, each asking for a flip event. Here
 *                  drmOpen of that name opens the row's path, which answers the
 *                  mode-setting ioctls as that one panel would, and the buffer
 *                  last put on the plane is the picture.
 *   link=<units>   the deck's own MCU draws the display from data the player
 *                  sends it (the XDJ-AZ). Without a model of that MCU this
 *                  is a stop-gap: only the track's artwork, the JPEG the
 *                  player cuts into the TX frames of the framelink rows of
 *                  those units (one unit per deck, in deck order), is passed
 *                  on as it is; the face draws the rest of the display.
 *
 * Row args:
 *   tag=<tag>                the deck tag of the lines (deck n is <tag><n>)
 *   fps=<n>                  at most this many pictures a second (default 10)
 *   drm=<driver> connector=<type>-<n> mode=<w>x<h> hz=<flips a second>
 *   scale=<x>[,<y>]          a drm picture goes at 1/x of its width and 1/y of
 *                            its height (default 2, y as x)
 *   roll=<n>                 and turned n pixels to the right, wrapping round
 *   link=<unit>[,<unit>] at=<offset of the piece in a TX frame> art=<its type>
 *
 * Each picture goes out in parts of at most 3 KB of base64:
 *   <tag><deck> jog <tga|jpeg> <seq> <part> <parts> <base64>
 * A tga is run-length coded true colour, bottom row first.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <drm/drm.h>
#include <drm/drm_fourcc.h>
#include <drm/drm_mode.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include "../standin.h"

#define MAX_DECKS 4
#define LINE_B64 3072

static char tag[16];
static unsigned fps = 10;

/* The picture each deck shows now, and the sequence number last sent. */
static struct {
    uint8_t *data;
    size_t len, cap;
    const char *format;
    unsigned seq, sent;
} shown[MAX_DECKS];
static pthread_mutex_t shown_lock = PTHREAD_MUTEX_INITIALIZER;

static void show(unsigned deck, const char *format, const uint8_t *data, size_t len)
{
    if (deck >= MAX_DECKS) {
        return;
    }
    pthread_mutex_lock(&shown_lock);
    if (len != shown[deck].len || memcmp(data, shown[deck].data, len)) {
        if (len > shown[deck].cap) {
            shown[deck].data = realloc(shown[deck].data, len);
            shown[deck].cap = len;
        }
        memcpy(shown[deck].data, data, len);
        shown[deck].len = len;
        shown[deck].format = format;
        shown[deck].seq++;
    }
    pthread_mutex_unlock(&shown_lock);
}

static size_t base64(char *out, const uint8_t *in, size_t n)
{
    static const char abc[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t o = 0;

    for (size_t i = 0; i < n; i += 3) {
        uint32_t v = in[i] << 16 | (i + 1 < n ? in[i + 1] << 8 : 0) | (i + 2 < n ? in[i + 2] : 0);

        out[o++] = abc[v >> 18];
        out[o++] = abc[v >> 12 & 63];
        out[o++] = i + 1 < n ? abc[v >> 6 & 63] : '=';
        out[o++] = i + 2 < n ? abc[v & 63] : '=';
    }
    return o;
}

static void send_picture(unsigned deck, const char *format, unsigned seq, const uint8_t *data, size_t len)
{
    const size_t per_line = LINE_B64 / 4 * 3;
    unsigned parts = (len + per_line - 1) / per_line;
    char line[64 + LINE_B64 + 2];

    for (unsigned part = 0; part < parts; part++) {
        size_t at = (size_t)part * per_line, n = len - at < per_line ? len - at : per_line;
        int head = snprintf(line, 64, "%s%u jog %s %u %u %u ", tag, deck + 1, format, seq, part, parts);

        head += base64(line + head, data + at, n);
        line[head++] = '\n';
        line[head] = 0;
        standin_panel_post(line);
    }
}

static void drm_capture(void);

/* Each deck's newest picture, sent if it has changed since the last tick. */
static void sender_tick(void)
{
    static uint8_t *copy;
    static size_t cap;

    drm_capture();
    for (unsigned deck = 0; deck < MAX_DECKS; deck++) {
        const char *format;
        unsigned seq;
        size_t len = 0;

        pthread_mutex_lock(&shown_lock);
        seq = shown[deck].seq;
        format = shown[deck].format;
        if (seq != shown[deck].sent) {
            len = shown[deck].len;
            if (len > cap) {
                copy = realloc(copy, len);
                cap = len;
            }
            memcpy(copy, shown[deck].data, len);
            shown[deck].sent = seq;
        }
        pthread_mutex_unlock(&shown_lock);
        if (len) {
            send_picture(deck, format, seq, copy, len);
        }
    }
}

static void *sender(void *unused)
{
    struct timespec tick = { 0, 1000000000L / fps };

    for (;;) {
        nanosleep(&tick, NULL);
        sender_tick();
    }
    return unused;
}

static int link_units[MAX_DECKS] = { -1, -1, -1, -1 };
static unsigned link_at, link_type;

static void joglcd_configure(const StandinRow *row)
{
    char list[32], *p = list;

    standin_arg(row, "tag", tag, sizeof(tag));
    fps = standin_arg_ul(row, "fps", 10);
    fps = fps ? fps : 10;
    if (standin_arg(row, "link", list, sizeof(list))) {
        for (unsigned deck = 0; *p && deck < MAX_DECKS; deck++) {
            link_units[deck] = strtoul(p, &p, 0);
            p += *p == ',';
        }
        link_at = standin_arg_ul(row, "at", 0);
        link_type = standin_arg_ul(row, "art", 0);
    }
}

static void start_once(void)
{
    const StandinRow *row = standin_row("joglcd");
    pthread_t t;

    if (row) {
        joglcd_configure(row);
        pthread_create(&t, NULL, sender, NULL);
    }
}

/* The sender, started by the first use of the row. */
static void start(void)
{
    static pthread_once_t once = PTHREAD_ONCE_INIT;

    pthread_once(&once, start_once);
}

/* ---- link: the artwork the player sends a deck MCU ------------------------ */

/*
 * A piece of a transfer to the MCU, at link_at in a TX frame: a flag, a byte,
 * a 16-bit packet count, the deck in the high nibble, the data's type, the
 * piece's number from 1 and the number of pieces (16-bit little-endian), then
 * PIECE bytes. The artwork's data is its length in 3 bytes little-endian and
 * the JPEG.
 */
#define PIECE 58
#define PIECE_HEAD 10
#define ART_MAX (3 + 0x2b400)

static struct {
    uint8_t data[ART_MAX + PIECE];
    unsigned next;
    size_t len;
} art[MAX_DECKS];

/* One TX frame of a framelink unit, its ioctl's {u32, u32 length, u64 buffer}. */
void standin_joglcd_tx(unsigned unit, const uint8_t *setup)
{
    const uint8_t *piece;
    unsigned deck, number, count;
    uint32_t len;
    uint64_t buf;

    start();
    for (deck = 0; deck < MAX_DECKS && link_units[deck] != (int)unit; deck++) {
    }
    memcpy(&len, setup + 4, sizeof(len));
    memcpy(&buf, setup + 8, sizeof(buf));
    if (deck == MAX_DECKS || len < link_at + PIECE_HEAD + PIECE) {
        return;
    }
    piece = (const uint8_t *)(uintptr_t)buf + link_at;
    number = piece[6] | piece[7] << 8;
    count = piece[8] | piece[9] << 8;
    if (!piece[0] || piece[5] != link_type || !number || number > count) {
        return;
    }
    if (number == 1) {
        art[deck].len = 0;
    } else if (number != art[deck].next) {
        return;
    }
    if (art[deck].len + PIECE > sizeof(art[deck].data)) {
        art[deck].next = 0;
        return;
    }
    memcpy(art[deck].data + art[deck].len, piece + PIECE_HEAD, PIECE);
    art[deck].len += PIECE;
    art[deck].next = number + 1;
    if (number == count) {
        const uint8_t *d = art[deck].data;
        size_t jpeg = d[0] | d[1] << 8 | (size_t)d[2] << 16;

        if (jpeg + 3 <= art[deck].len) {
            show(deck, "jpeg", d + 3, jpeg);
        }
        art[deck].next = 0;
    }
}

/* ---- drm: the player's own drawing --------------------------------------- */

/* libdrm's DRM_PLANE_TYPE_PRIMARY, the "type" property of a primary plane. */
#define PLANE_TYPE_PRIMARY 1

enum { CRTC_ID = 31, CONNECTOR_ID = 41, ENCODER_ID = 51, PLANE_ID = 61, BLOB_ID = 71, FB_BASE = 81 };
enum { PROP_FB_ID = 101, PROP_CRTC_ID, PROP_CRTC_X, PROP_CRTC_Y, PROP_CRTC_W, PROP_CRTC_H, PROP_SRC_X, PROP_SRC_Y,
       PROP_SRC_W, PROP_SRC_H, PROP_TYPE, PROP_ACTIVE, PROP_MODE_ID, PROP_CONN_CRTC_ID };

static const struct {
    uint32_t id, owner;
    const char *name;
} props[] = {
    { PROP_FB_ID, DRM_MODE_OBJECT_PLANE, "FB_ID" },   { PROP_CRTC_ID, DRM_MODE_OBJECT_PLANE, "CRTC_ID" },
    { PROP_CRTC_X, DRM_MODE_OBJECT_PLANE, "CRTC_X" }, { PROP_CRTC_Y, DRM_MODE_OBJECT_PLANE, "CRTC_Y" },
    { PROP_CRTC_W, DRM_MODE_OBJECT_PLANE, "CRTC_W" }, { PROP_CRTC_H, DRM_MODE_OBJECT_PLANE, "CRTC_H" },
    { PROP_SRC_X, DRM_MODE_OBJECT_PLANE, "SRC_X" },   { PROP_SRC_Y, DRM_MODE_OBJECT_PLANE, "SRC_Y" },
    { PROP_SRC_W, DRM_MODE_OBJECT_PLANE, "SRC_W" },   { PROP_SRC_H, DRM_MODE_OBJECT_PLANE, "SRC_H" },
    { PROP_TYPE, DRM_MODE_OBJECT_PLANE, "type" },     { PROP_ACTIVE, DRM_MODE_OBJECT_CRTC, "ACTIVE" },
    { PROP_MODE_ID, DRM_MODE_OBJECT_CRTC, "MODE_ID" }, { PROP_CONN_CRTC_ID, DRM_MODE_OBJECT_CONNECTOR, "CRTC_ID" },
};

#define MAX_BUFFERS 8

static struct {
    uint32_t width, height, hz, connector_type, connector_index, scale_x, scale_y, roll;
    struct {
        uint8_t *mem;
        int fd;
        uint32_t size, pitch, width, height, fb;
    } buf[MAX_BUFFERS];
    unsigned nbuf, mapping;
    /* The framebuffer on the plane, 0 for none. */
    uint32_t fb;
    struct timespec next_flip;
    struct drm_event_vblank event;
    int event_pending;
} drm;
static pthread_mutex_t drm_lock = PTHREAD_MUTEX_INITIALIZER;

static const struct {
    const char *name;
    uint32_t type;
} connector_types[] = {
    { "DSI", DRM_MODE_CONNECTOR_DSI }, { "eDP", DRM_MODE_CONNECTOR_eDP },
    { "HDMI-A", DRM_MODE_CONNECTOR_HDMIA }, { "DPI", DRM_MODE_CONNECTOR_DPI },
};

static void put_ids(uint64_t ptr, uint32_t have, const uint32_t *ids, uint32_t n)
{
    if (ptr && have >= n) {
        memcpy((void *)(uintptr_t)ptr, ids, n * sizeof(*ids));
    }
}

static void mode_info(struct drm_mode_modeinfo *m)
{
    memset(m, 0, sizeof(*m));
    m->hdisplay = drm.width;
    m->hsync_start = drm.width + 8;
    m->hsync_end = drm.width + 16;
    m->htotal = drm.width + 32;
    m->vdisplay = drm.height;
    m->vsync_start = drm.height + 4;
    m->vsync_end = drm.height + 8;
    m->vtotal = drm.height + 16;
    m->vrefresh = drm.hz;
    m->clock = m->htotal * m->vtotal * drm.hz / 1000;
    m->type = DRM_MODE_TYPE_PREFERRED | DRM_MODE_TYPE_DRIVER;
    snprintf(m->name, sizeof(m->name), "%ux%u", drm.width, drm.height);
}

static void object_props(struct drm_mode_obj_get_properties *o)
{
    uint32_t n = 0;

    for (size_t i = 0; i < sizeof(props) / sizeof(props[0]); i++) {
        if (props[i].owner != o->obj_type) {
            continue;
        }
        if (o->props_ptr && n < o->count_props) {
            ((uint32_t *)(uintptr_t)o->props_ptr)[n] = props[i].id;
            ((uint64_t *)(uintptr_t)o->prop_values_ptr)[n] = props[i].id == PROP_TYPE ? PLANE_TYPE_PRIMARY : 0;
        }
        n++;
    }
    o->count_props = n;
}

static int get_property(struct drm_mode_get_property *p)
{
    for (size_t i = 0; i < sizeof(props) / sizeof(props[0]); i++) {
        if (props[i].id != p->prop_id) {
            continue;
        }
        snprintf(p->name, sizeof(p->name), "%s", props[i].name);
        if (props[i].id == PROP_TYPE) {
            struct drm_mode_property_enum primary = { PLANE_TYPE_PRIMARY, "Primary" };

            p->flags = DRM_MODE_PROP_ENUM | DRM_MODE_PROP_IMMUTABLE;
            if (p->values_ptr && p->count_values >= 1) {
                *(uint64_t *)(uintptr_t)p->values_ptr = primary.value;
            }
            if (p->enum_blob_ptr && p->count_enum_blobs >= 1) {
                *(struct drm_mode_property_enum *)(uintptr_t)p->enum_blob_ptr = primary;
            }
            p->count_values = p->count_enum_blobs = 1;
        } else {
            uint64_t range[2] = { 0, UINT32_MAX };

            p->flags = props[i].id == PROP_MODE_ID ? DRM_MODE_PROP_BLOB : DRM_MODE_PROP_RANGE;
            if (p->flags == DRM_MODE_PROP_RANGE && p->values_ptr && p->count_values >= 2) {
                memcpy((void *)(uintptr_t)p->values_ptr, range, sizeof(range));
            }
            p->count_values = p->flags == DRM_MODE_PROP_RANGE ? 2 : 0;
            p->count_enum_blobs = 0;
        }
        return 0;
    }
    return -1;
}

static int create_dumb(struct drm_mode_create_dumb *c)
{
    char name[48];
    unsigned i = drm.nbuf;

    if (i == MAX_BUFFERS) {
        return -1;
    }
    c->pitch = c->width * ((c->bpp + 7) / 8);
    c->size = (uint64_t)c->pitch * c->height;
    snprintf(name, sizeof(name), "/dev/shm/cdj-joglcd-%u", i);
    drm.buf[i].fd = ((int (*)(const char *, int, ...))standin_real("open"))(name, O_RDWR | O_CREAT | O_TRUNC, 0600);
    unlink(name);
    if (drm.buf[i].fd < 0 || ftruncate(drm.buf[i].fd, c->size)) {
        return -1;
    }
    drm.buf[i].mem = mmap(NULL, c->size, PROT_READ | PROT_WRITE, MAP_SHARED, drm.buf[i].fd, 0);
    drm.buf[i].size = c->size;
    drm.buf[i].pitch = c->pitch;
    drm.buf[i].width = c->width;
    drm.buf[i].height = c->height;
    c->handle = i + 1;
    drm.nbuf++;
    return 0;
}

static int buffer_of_fb(uint32_t fb)
{
    for (unsigned i = 0; i < drm.nbuf; i++) {
        if (drm.buf[i].fb == fb) {
            return i;
        }
    }
    return -1;
}

/* The flip completes at the panel's next refresh, which paces the player's drawing. */
static void queue_flip(uint64_t user_data, uint32_t flags)
{
    struct timespec now;

    if (!(flags & DRM_MODE_PAGE_FLIP_EVENT)) {
        return;
    }
    clock_gettime(CLOCK_MONOTONIC, &now);
    drm.next_flip.tv_nsec += 1000000000L / drm.hz;
    if (drm.next_flip.tv_nsec >= 1000000000L) {
        drm.next_flip.tv_nsec -= 1000000000L;
        drm.next_flip.tv_sec++;
    }
    if (drm.next_flip.tv_sec < now.tv_sec || (drm.next_flip.tv_sec == now.tv_sec && drm.next_flip.tv_nsec < now.tv_nsec)) {
        drm.next_flip = now;
    }
    memset(&drm.event, 0, sizeof(drm.event));
    drm.event.base.type = DRM_EVENT_FLIP_COMPLETE;
    drm.event.base.length = sizeof(drm.event);
    drm.event.user_data = user_data;
    drm.event.tv_sec = drm.next_flip.tv_sec;
    drm.event.tv_usec = drm.next_flip.tv_nsec / 1000;
    drm.event.crtc_id = CRTC_ID;
    drm.event_pending = 1;
}

static int atomic(StandinDev *d, struct drm_mode_atomic *a)
{
    const uint32_t *objs = (const uint32_t *)(uintptr_t)a->objs_ptr;
    const uint32_t *counts = (const uint32_t *)(uintptr_t)a->count_props_ptr;
    const uint32_t *ids = (const uint32_t *)(uintptr_t)a->props_ptr;
    const uint64_t *values = (const uint64_t *)(uintptr_t)a->prop_values_ptr;
    unsigned k = 0;

    (void)d;
    if (a->flags & DRM_MODE_ATOMIC_TEST_ONLY) {
        return 0;
    }
    for (uint32_t o = 0; o < a->count_objs; o++) {
        for (uint32_t p = 0; p < counts[o]; p++, k++) {
            if (objs[o] == PLANE_ID && ids[k] == PROP_FB_ID) {
                drm.fb = values[k];
            }
        }
    }
    queue_flip(a->user_data, a->flags);
    return 0;
}

static int joglcd_ioctl(StandinDev *d, unsigned long req, void *arg)
{
    int ret = 0;

    pthread_mutex_lock(&drm_lock);
    switch (req) {
    case DRM_IOCTL_VERSION: {
        struct drm_version *v = arg;
        char name[32] = "";

        standin_arg(d->row, "drm", name, sizeof(name));
        v->version_major = 1;
        if (v->name && v->name_len) {
            snprintf(v->name, v->name_len, "%s", name);
        }
        v->name_len = strlen(name);
        v->date_len = v->desc_len = 0;
        break;
    }
    case DRM_IOCTL_GET_CAP: {
        struct drm_get_cap *c = arg;

        c->value = c->capability == DRM_CAP_DUMB_BUFFER;
        break;
    }
    case DRM_IOCTL_SET_CLIENT_CAP:
        break;
    case DRM_IOCTL_MODE_GETRESOURCES: {
        struct drm_mode_card_res *r = arg;
        const uint32_t crtc = CRTC_ID, connector = CONNECTOR_ID, encoder = ENCODER_ID;

        put_ids(r->crtc_id_ptr, r->count_crtcs, &crtc, 1);
        put_ids(r->connector_id_ptr, r->count_connectors, &connector, 1);
        put_ids(r->encoder_id_ptr, r->count_encoders, &encoder, 1);
        r->count_fbs = 0;
        r->count_crtcs = r->count_connectors = r->count_encoders = 1;
        r->min_width = r->min_height = 1;
        r->max_width = r->max_height = 4096;
        break;
    }
    case DRM_IOCTL_MODE_GETCONNECTOR: {
        struct drm_mode_get_connector *c = arg;
        const uint32_t encoder = ENCODER_ID;
        struct drm_mode_obj_get_properties o = {
            .props_ptr = c->props_ptr, .prop_values_ptr = c->prop_values_ptr,
            .count_props = c->count_props, .obj_type = DRM_MODE_OBJECT_CONNECTOR,
        };

        if (c->connector_id != CONNECTOR_ID) {
            ret = -1;
            break;
        }
        if (c->modes_ptr && c->count_modes >= 1) {
            mode_info((struct drm_mode_modeinfo *)(uintptr_t)c->modes_ptr);
        }
        put_ids(c->encoders_ptr, c->count_encoders, &encoder, 1);
        object_props(&o);
        c->count_props = o.count_props;
        c->count_modes = c->count_encoders = 1;
        c->encoder_id = ENCODER_ID;
        c->connector_type = drm.connector_type;
        c->connector_type_id = drm.connector_index;
        c->connection = 1;
        c->mm_width = 110;
        c->mm_height = 20;
        c->subpixel = 1;
        break;
    }
    case DRM_IOCTL_MODE_GETENCODER: {
        struct drm_mode_get_encoder *e = arg;

        e->encoder_type = DRM_MODE_ENCODER_DSI;
        e->crtc_id = CRTC_ID;
        e->possible_crtcs = 1;
        e->possible_clones = 0;
        break;
    }
    case DRM_IOCTL_MODE_GETCRTC: {
        struct drm_mode_crtc *c = arg;

        c->fb_id = drm.fb;
        c->x = c->y = 0;
        c->gamma_size = 0;
        c->mode_valid = 1;
        mode_info(&c->mode);
        break;
    }
    case DRM_IOCTL_MODE_GETPLANERESOURCES: {
        struct drm_mode_get_plane_res *p = arg;
        const uint32_t plane = PLANE_ID;

        put_ids(p->plane_id_ptr, p->count_planes, &plane, 1);
        p->count_planes = 1;
        break;
    }
    case DRM_IOCTL_MODE_GETPLANE: {
        struct drm_mode_get_plane *p = arg;
        const uint32_t format = DRM_FORMAT_XRGB8888;

        put_ids(p->format_type_ptr, p->count_format_types, &format, 1);
        p->count_format_types = 1;
        p->crtc_id = CRTC_ID;
        p->fb_id = drm.fb;
        p->possible_crtcs = 1;
        p->gamma_size = 0;
        break;
    }
    case DRM_IOCTL_MODE_OBJ_GETPROPERTIES:
        object_props(arg);
        break;
    case DRM_IOCTL_MODE_GETPROPERTY:
        ret = get_property(arg);
        break;
    case DRM_IOCTL_MODE_CREATEPROPBLOB:
        ((struct drm_mode_create_blob *)arg)->blob_id = BLOB_ID;
        break;
    case DRM_IOCTL_MODE_DESTROYPROPBLOB:
        break;
    case DRM_IOCTL_MODE_CREATE_DUMB:
        ret = create_dumb(arg);
        break;
    case DRM_IOCTL_MODE_MAP_DUMB: {
        struct drm_mode_map_dumb *m = arg;

        /* The mmap that follows takes this buffer: the hook is not given the offset. */
        drm.mapping = m->handle;
        m->offset = (uint64_t)m->handle << 12;
        break;
    }
    case DRM_IOCTL_MODE_DESTROY_DUMB:
    case DRM_IOCTL_MODE_RMFB:
        break;
    case DRM_IOCTL_MODE_ADDFB2: {
        struct drm_mode_fb_cmd2 *f = arg;

        if (!f->handles[0] || f->handles[0] > drm.nbuf) {
            ret = -1;
            break;
        }
        f->fb_id = FB_BASE + f->handles[0] - 1;
        drm.buf[f->handles[0] - 1].fb = f->fb_id;
        break;
    }
    case DRM_IOCTL_MODE_SETCRTC:
        drm.fb = ((struct drm_mode_crtc *)arg)->fb_id;
        break;
    case DRM_IOCTL_MODE_SETPLANE:
        drm.fb = ((struct drm_mode_set_plane *)arg)->fb_id;
        break;
    case DRM_IOCTL_MODE_DIRTYFB:
        break;
    case DRM_IOCTL_MODE_PAGE_FLIP: {
        struct drm_mode_crtc_page_flip *f = arg;

        drm.fb = f->fb_id;
        queue_flip(f->user_data, f->flags);
        break;
    }
    case DRM_IOCTL_MODE_ATOMIC:
        ret = atomic(d, arg);
        break;
    default:
        ret = -1;
    }
    if (drm.event_pending) {
        send(d->peer, "", 1, MSG_DONTWAIT);
    }
    pthread_mutex_unlock(&drm_lock);
    return ret;
}

/* The flip event, when the commit asked for one, at the panel's refresh. */
static ssize_t joglcd_read(StandinDev *d, int fd, void *buf, size_t n)
{
    struct drm_event_vblank event;
    struct timespec at;
    uint8_t drain[16];
    int pending;

    (void)d;
    while (recv(fd, drain, sizeof(drain), MSG_DONTWAIT) > 0) {
    }
    pthread_mutex_lock(&drm_lock);
    pending = drm.event_pending && n >= sizeof(event);
    event = drm.event;
    at = drm.next_flip;
    drm.event_pending = 0;
    pthread_mutex_unlock(&drm_lock);
    if (!pending) {
        return 0;
    }
    clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &at, NULL);
    memcpy(buf, &event, sizeof(event));
    return sizeof(event);
}

static void *joglcd_mmap(StandinDev *d, void *addr, size_t len, int prot)
{
    unsigned i = drm.mapping - 1;

    (void)d;
    if (i >= drm.nbuf || len > drm.buf[i].size) {
        return MAP_FAILED;
    }
    return mmap(addr, len, prot, MAP_SHARED, drm.buf[i].fd, 0);
}

static void joglcd_open(StandinDev *d)
{
    char conn[32] = "DSI-1", mode[32] = "", scale[16];

    start();
    standin_arg(d->row, "connector", conn, sizeof(conn));
    standin_arg(d->row, "mode", mode, sizeof(mode));
    for (size_t i = 0; i < sizeof(connector_types) / sizeof(connector_types[0]); i++) {
        size_t n = strlen(connector_types[i].name);

        if (!strncmp(conn, connector_types[i].name, n) && conn[n] == '-') {
            drm.connector_type = connector_types[i].type;
            drm.connector_index = strtoul(conn + n + 1, NULL, 10);
        }
    }
    if (sscanf(mode, "%ux%u", &drm.width, &drm.height) != 2) {
        drm.width = 640;
        drm.height = 480;
    }
    drm.hz = standin_arg_ul(d->row, "hz", 60);
    if (standin_arg(d->row, "scale", scale, sizeof(scale))) {
        char *end;

        drm.scale_x = strtoul(scale, &end, 0);
        drm.scale_y = *end == ',' ? strtoul(end + 1, NULL, 0) : drm.scale_x;
    } else {
        drm.scale_x = drm.scale_y = 2;
    }
    drm.scale_x = drm.scale_x ? drm.scale_x : 1;
    drm.scale_y = drm.scale_y ? drm.scale_y : 1;
    drm.roll = standin_arg_ul(d->row, "roll", 0);
    clock_gettime(CLOCK_MONOTONIC, &drm.next_flip);
    standin_log("standin %s: a %s panel %ux%u at %u Hz\n", d->row->path, conn, drm.width, drm.height, drm.hz);
}

/* The picture on the plane, rolled and shrunk by the row's roll and scale, as a
 * run-length coded TGA. */
static const uint8_t *shown_pixel(int i, uint32_t x, uint32_t y)
{
    uint32_t w = drm.buf[i].width;
    uint32_t from = (x * drm.scale_x + w - drm.roll % w) % w;

    return drm.buf[i].mem + (size_t)y * drm.scale_y * drm.buf[i].pitch + (size_t)from * 4;
}

static void drm_capture(void)
{
    static uint8_t *tga;
    static size_t tga_cap;
    uint32_t w, h;
    size_t o = 18;
    int i;

    pthread_mutex_lock(&drm_lock);
    i = drm.fb ? buffer_of_fb(drm.fb) : -1;
    pthread_mutex_unlock(&drm_lock);
    if (i < 0) {
        return;
    }
    w = drm.buf[i].width / drm.scale_x;
    h = drm.buf[i].height / drm.scale_y;
    if (tga_cap < 18 + (size_t)w * h * 4 + h) {
        tga_cap = 18 + (size_t)w * h * 4 + h;
        tga = realloc(tga, tga_cap);
    }
    memset(tga, 0, 18);
    tga[2] = 10;
    tga[12] = w & 0xff;
    tga[13] = w >> 8;
    tga[14] = h & 0xff;
    tga[15] = h >> 8;
    tga[16] = 24;
    for (uint32_t y = h; y-- > 0;) {
        for (uint32_t x = 0; x < w;) {
            const uint8_t *px = shown_pixel(i, x, y);
            uint32_t run = 1;

            while (x + run < w && run < 128 && !memcmp(px, shown_pixel(i, x + run, y), 3)) {
                run++;
            }
            if (run > 1) {
                tga[o++] = 0x80 | (run - 1);
                memcpy(tga + o, px, 3);
                o += 3;
                x += run;
                continue;
            }
            /* A raw packet up to the next pair of equal pixels. */
            size_t head = o++;
            run = 0;
            while (x < w && run < 128 &&
                   (x + 1 >= w || memcmp(shown_pixel(i, x, y), shown_pixel(i, x + 1, y), 3))) {
                memcpy(tga + o, shown_pixel(i, x, y), 3);
                o += 3;
                x++;
                run++;
            }
            if (!run) {
                o = head;
                continue;
            }
            tga[head] = run - 1;
        }
    }
    show(0, "tga", tga, o);
}

/* drmOpen of the row's driver opens the row's own device. */
int drmOpen(const char *name, const char *busid)
{
    static int (*real)(const char *, const char *);
    const StandinRow *row = standin_row("joglcd");
    char want[32];

    if (row && name && standin_arg(row, "drm", want, sizeof(want)) && !strcmp(name, want)) {
        return open(row->path, O_RDWR);
    }
    if (!real) {
        real = dlsym(RTLD_NEXT, "drmOpen");
    }
    return real ? real(name, busid) : -1;
}

const StandinKind standin_joglcd = {
    .kind = "joglcd",
    .open = joglcd_open,
    .ioctl = joglcd_ioctl,
    .read = joglcd_read,
    .mmap = joglcd_mmap,
};
