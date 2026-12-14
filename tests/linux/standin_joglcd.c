/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The stand-in's joglcd kind on the host, for tests/linux/test_standin_joglcd.py:
 * no sender thread; stdin plays the player's side and the lines that would go
 * to the panel port come out on stdout.
 *
 *   row <name> <path> <kind> <args...>   the jog display's table row, opened
 *   modeset                              what the CDJ-3000X does: the resources,
 *                                        connector, mode, a plane with FB_ID,
 *                                        two dumb buffers mapped and added;
 *                                        prints "<connector> <mode name>"
 *   fill <buffer> <rrggbb> [x y w h]     paint a buffer (all of it, or a box)
 *   commit <buffer>                      an atomic commit of it on the plane,
 *                                        with a flip event; prints the event
 *                                        read back
 *   send                                 the sender's tick
 */
#define _GNU_SOURCE
#include <poll.h>
#include <stdarg.h>
#include <stdlib.h>
#include <sys/ioctl.h>

#include "../../linux/standin/kinds/joglcd.c"

static StandinRow test_row;
static StandinDev dev;
/* The player's end of the device's socket pair. */
static int dev_fd;

void standin_log(const char *fmt, ...)
{
    va_list ap;

    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
}

void *standin_real(const char *sym)
{
    return dlsym(RTLD_NEXT, sym);
}

/* No row to start the sender thread from: "send" is its tick. */
const StandinRow *standin_row(const char *kind)
{
    (void)kind;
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

void standin_panel_post(const char *line)
{
    fputs(line, stdout);
}

static int call(unsigned long req, void *arg)
{
    if (joglcd_ioctl(&dev, req, arg)) {
        printf("ioctl 0x%lx failed\n", req);
        exit(1);
    }
    return 0;
}

static uint8_t *mem[2];
static uint32_t fbs[2], pitch, height;

static void modeset(void)
{
    struct drm_mode_card_res res = { 0 };
    uint32_t connectors[4], encoders[4], crtcs[4];
    struct drm_mode_get_connector conn = { 0 };
    struct drm_mode_modeinfo mode;
    struct drm_mode_get_plane_res planes = { 0 };
    uint32_t plane_ids[4];
    struct drm_mode_obj_get_properties obj = { 0 };
    uint32_t prop_ids[16];
    uint64_t prop_values[16];
    char fb_prop[32] = "";

    call(DRM_IOCTL_MODE_GETRESOURCES, &res);
    res.connector_id_ptr = (uintptr_t)connectors;
    res.encoder_id_ptr = (uintptr_t)encoders;
    res.crtc_id_ptr = (uintptr_t)crtcs;
    call(DRM_IOCTL_MODE_GETRESOURCES, &res);
    conn.connector_id = connectors[0];
    call(DRM_IOCTL_MODE_GETCONNECTOR, &conn);
    conn.modes_ptr = (uintptr_t)&mode;
    conn.count_modes = 1;
    call(DRM_IOCTL_MODE_GETCONNECTOR, &conn);
    call(DRM_IOCTL_MODE_GETPLANERESOURCES, &planes);
    planes.plane_id_ptr = (uintptr_t)plane_ids;
    call(DRM_IOCTL_MODE_GETPLANERESOURCES, &planes);
    obj.obj_id = plane_ids[0];
    obj.obj_type = DRM_MODE_OBJECT_PLANE;
    call(DRM_IOCTL_MODE_OBJ_GETPROPERTIES, &obj);
    obj.props_ptr = (uintptr_t)prop_ids;
    obj.prop_values_ptr = (uintptr_t)prop_values;
    call(DRM_IOCTL_MODE_OBJ_GETPROPERTIES, &obj);
    for (uint32_t i = 0; i < obj.count_props; i++) {
        struct drm_mode_get_property p = { .prop_id = prop_ids[i] };

        call(DRM_IOCTL_MODE_GETPROPERTY, &p);
        if (!strcmp(p.name, "FB_ID")) {
            snprintf(fb_prop, sizeof(fb_prop), "%s", p.name);
        }
    }
    for (int b = 0; b < 2; b++) {
        struct drm_mode_create_dumb c = { .width = mode.hdisplay, .height = mode.vdisplay, .bpp = 32 };
        struct drm_mode_map_dumb m = { 0 };
        struct drm_mode_fb_cmd2 f = { .width = c.width, .height = c.height, .pixel_format = DRM_FORMAT_XRGB8888 };

        call(DRM_IOCTL_MODE_CREATE_DUMB, &c);
        m.handle = c.handle;
        call(DRM_IOCTL_MODE_MAP_DUMB, &m);
        mem[b] = joglcd_mmap(&dev, NULL, c.size, PROT_READ | PROT_WRITE);
        f.handles[0] = c.handle;
        f.pitches[0] = c.pitch;
        call(DRM_IOCTL_MODE_ADDFB2, &f);
        fbs[b] = f.fb_id;
        pitch = c.pitch;
        height = c.height;
    }
    printf("%u-%u %s %s\n", conn.connector_type, conn.connector_type_id, mode.name, fb_prop);
}

static void fill(int b, uint32_t rgb, uint32_t x0, uint32_t y0, uint32_t w, uint32_t h)
{
    for (uint32_t y = y0; y < y0 + h && y < height; y++) {
        for (uint32_t x = x0; x < x0 + w && x < pitch / 4; x++) {
            memcpy(mem[b] + y * pitch + x * 4, &rgb, 4);
        }
    }
}

static void commit(int b)
{
    uint32_t obj = PLANE_ID, count = 1, prop = PROP_FB_ID;
    uint64_t value = fbs[b];
    struct drm_mode_atomic a = {
        .flags = DRM_MODE_PAGE_FLIP_EVENT | DRM_MODE_ATOMIC_NONBLOCK, .count_objs = 1,
        .objs_ptr = (uintptr_t)&obj, .count_props_ptr = (uintptr_t)&count,
        .props_ptr = (uintptr_t)&prop, .prop_values_ptr = (uintptr_t)&value, .user_data = 0x1234 + b,
    };
    struct pollfd p = { .fd = dev_fd, .events = POLLIN };
    struct drm_event_vblank e;
    int readable;
    ssize_t n;

    call(DRM_IOCTL_MODE_ATOMIC, &a);
    readable = poll(&p, 1, 0) == 1;
    n = joglcd_read(&dev, dev_fd, &e, sizeof(e));
    printf("readable %d event %zd %u 0x%llx\n", readable, n, e.base.type, (unsigned long long)e.user_data);
}

int main(void)
{
    char line[4096];
    int sv[2];

    socketpair(AF_UNIX, SOCK_STREAM, 0, sv);
    dev_fd = sv[0];
    dev.row = &test_row;
    dev.peer = sv[1];
    setvbuf(stdout, NULL, _IONBF, 0);
    while (fgets(line, sizeof(line), stdin)) {
        char *arg = strchr(line, ' ');
        unsigned b, rgb, x = 0, y = 0, w = ~0u, h = ~0u;
        int n = 0;

        line[strcspn(line, "\n")] = 0;
        arg = arg ? arg + 1 : line + strlen(line);
        if (!strncmp(line, "row ", 4)) {
            sscanf(arg, "%31s %63s %15s %n", test_row.name, test_row.path, test_row.kind, &n);
            snprintf(test_row.args, sizeof(test_row.args), "%s", arg + n);
            joglcd_configure(&test_row);
            joglcd_open(&dev);
        } else if (!strcmp(line, "modeset")) {
            modeset();
        } else if (!strncmp(line, "fill ", 5) && sscanf(arg, "%u %x %u %u %u %u", &b, &rgb, &x, &y, &w, &h) >= 2) {
            fill(b, rgb, x, y, w, h);
        } else if (!strncmp(line, "commit ", 7) && sscanf(arg, "%u", &b) == 1) {
            commit(b);
        } else if (!strncmp(line, "tx ", 3) && sscanf(arg, "%u %n", &b, &n) == 1) {
            uint8_t frame[256], setup[16] = { 0 };
            uint32_t len = 0;
            uint64_t buf = (uintptr_t)frame;

            for (char *h = arg + n; h[0] && h[1] && len < sizeof(frame); h += 2) {
                sscanf(h, "%2hhx", &frame[len++]);
            }
            memcpy(setup + 4, &len, sizeof(len));
            memcpy(setup + 8, &buf, sizeof(buf));
            standin_joglcd_tx(b, setup);
        } else if (!strcmp(line, "send")) {
            sender_tick();
        }
    }
    return 0;
}
