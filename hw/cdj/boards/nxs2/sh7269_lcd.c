/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The display board's screen: LCD memory, VDC4, the frame outputs, the
 * host keyboard and the touch screen. */
#include "sh7269gui.h"
#include "cdj_panelkeys.h"
#include "cdj_gui_keys.h"


/*
 * The LCD at 0x2C000000. The firmware sends frames with DMAC channel 6:
 *
 *   SAR=0x3C27A060  DAR=0x2C000100  TCR=0xBB80  CHCR=0x80004418  (TS = 16 byte)
 *
 * 0xBB80 * 16 = 768,000 bytes = 800 * 480 * 2. This region is display memory,
 * not an SDRAM mirror. Pixels are big-endian RGB565 starting at +0x100; the
 * first 256 bytes are not displayed.
 */
#define SH7269_LCD_OFFSET   0x100
#define SH7269_LCD_BYTES    (SH7269_LCD_WIDTH * SH7269_LCD_HEIGHT * 2)
#define SH7269_LCD_WIDTH    800
#define SH7269_LCD_HEIGHT   480

typedef struct {
    MemoryRegion iomem;
    MemoryRegion *scan;      /* the region the dirty log lives on (see lcd_init) */
    QemuConsole *con;
    uint8_t *fb;
    bool invalid;
    bool dirty;
    uint8_t *vdc_copy;       /* CDJ_GUI_VDC_SCANOUT: staged frame + previous  */
    uint8_t *vdc_prev;
    QEMUTimer *refresh_timer;
    long refresh_period_ms;
} Sh7269Lcd;

static Sh7269Lcd *lcd_state;

/* Called by the DMAC when a transfer lands inside the framebuffer. */
void lcd_mark_dirty(void)
{
    if (lcd_state) {
        lcd_state->dirty = true;
    }
}

/*
 * CDJ_GUI_VDC_SCANOUT: scan out the frame buffer the firmware programs into
 * VDC5 GR3_FLM2 (0xFFFF778C, typically 0x1C080000 / 0x1C13B800) instead of
 * LCD memory + 0x100. Set it to a register address (e.g. 0xffff760c for GR1)
 * to read another layer's base, or to any other value for GR3.
 */
#define SH7269_VDC_GR3_FLM2 0xFFFF778C

static uint32_t vdc_scanout_reg(void)
{
    const char *e = getenv("CDJ_GUI_VDC_SCANOUT");

    if (!e || !*e) {
        return 0;
    }
    if (e[0] == '0' && (e[1] == 'x' || e[1] == 'X')) {
        return (uint32_t)strtoul(e, NULL, 16);
    }
    return SH7269_VDC_GR3_FLM2;
}

/*
 * CDJ_GUI_PRESENT_FPS=1: count every frame that actually reaches the display
 * backend (a poll that finds nothing new does not call this) and print how
 * many landed per second of host wall-clock time at exit. This is the number
 * a person watching the window would see change, as opposed to how often the
 * firmware redraws its own buffer.
 */
typedef struct {
    unsigned per_sec[300];
    int64_t start_ms;
    unsigned total;
    Notifier exit;
} GuiPresentFps;

static GuiPresentFps *present_fps;

static void present_fps_summary(Notifier *n, void *data)
{
    GuiPresentFps *p = container_of(n, GuiPresentFps, exit);
    char line[ARRAY_SIZE(p->per_sec) * 4 + 1];
    unsigned i, last = 0;
    int off = 0;

    for (i = 0; i < ARRAY_SIZE(p->per_sec); i++) {
        if (p->per_sec[i]) {
            last = i + 1;
        }
    }
    for (i = 0; i < last; i++) {
        off += snprintf(line + off, sizeof(line) - off, "%u ", p->per_sec[i]);
    }
    info_report("lcd: frames presented per 1 s (host wall clock), %u total: "
                "%s", p->total, line);
}

static void present_fps_init(void)
{
    if (!getenv("CDJ_GUI_PRESENT_FPS")) {
        return;
    }
    present_fps = g_new0(GuiPresentFps, 1);
    present_fps->start_ms = qemu_clock_get_ms(QEMU_CLOCK_REALTIME);
    present_fps->exit.notify = present_fps_summary;
    qemu_add_exit_notifier(&present_fps->exit);
}

static void lcd_present(Sh7269Lcd *s)
{
    qemu_console_update_full(s->con);
    if (present_fps) {
        int64_t sec = (qemu_clock_get_ms(QEMU_CLOCK_REALTIME)
                       - present_fps->start_ms) / 1000;

        if (sec >= 0 && (uint64_t)sec < ARRAY_SIZE(present_fps->per_sec)) {
            present_fps->per_sec[sec]++;
        }
        present_fps->total++;
    }
}

/*
 * lcd_update only runs when the console layer polls hw_ops->gfx_update, and
 * that poll sits behind ui/console.c's own host timer, capped at 30 ms
 * (GUI_REFRESH_INTERVAL_DEFAULT) unless a display backend asks for something
 * faster. A firmware frame drawn quicker than that cap never reaches the
 * window: the guest has already drawn several more by the time the host
 * timer fires again.
 *
 * Poll the console ourselves on a faster host timer instead of waiting for
 * that cap. lcd_update already returns immediately when nothing changed
 * (dirty bitmap or VDC diff), so an extra poll that finds no new frame costs
 * one comparison, not a redraw.
 *
 * CDJ_GUI_REFRESH_MS=<ms>: the poll period, default 4 ms (0 falls back to
 * QEMU's own timer).
 */
static void gui_refresh_tick(void *opaque)
{
    Sh7269Lcd *s = opaque;

    qemu_console_hw_update(s->con);
    timer_mod(s->refresh_timer,
              qemu_clock_get_ms(QEMU_CLOCK_REALTIME) + s->refresh_period_ms);
}

static void gui_refresh_timer_init(Sh7269Lcd *s)
{
    const char *e = getenv("CDJ_GUI_REFRESH_MS");
    long ms = e ? strtol(e, NULL, 0) : 4;

    if (ms <= 0) {
        return;
    }
    s->refresh_period_ms = ms;
    s->refresh_timer = timer_new_ms(QEMU_CLOCK_REALTIME, gui_refresh_tick, s);
    timer_mod(s->refresh_timer, qemu_clock_get_ms(QEMU_CLOCK_REALTIME) + ms);
    info_report("sh7269gui: polling the display every %ld ms instead of "
                "QEMU's 30 ms refresh timer (CDJ_GUI_REFRESH_MS)", ms);
}

static bool lcd_update(void *opaque)
{
    Sh7269Lcd *s = opaque;
    DisplaySurface *surf = qemu_console_surface(s->con);
    const uint8_t *src = s->fb + SH7269_LCD_OFFSET;
    uint32_t *dst = surface_data(surf);
    DirtyBitmapSnapshot *snap;
    uint32_t reg = vdc_scanout_reg();
    bool changed;
    int x, y;

    if (reg) {
        uint32_t base = 0;

        physical_memory_read(reg, &base, 4);
        base = be32_to_cpu(base);
        if (base) {
            if (!s->vdc_copy) {
                s->vdc_copy = g_malloc0(SH7269_LCD_BYTES);
                s->vdc_prev = g_malloc0(SH7269_LCD_BYTES);
            }
            physical_memory_read(base, s->vdc_copy, SH7269_LCD_BYTES);
            /* No dirty log on this memory, so diff against the last frame. */
            if (!s->invalid
                && !memcmp(s->vdc_copy, s->vdc_prev, SH7269_LCD_BYTES)) {
                return true;
            }
            memcpy(s->vdc_prev, s->vdc_copy, SH7269_LCD_BYTES);
            s->invalid = false;
            for (y = 0; y < SH7269_LCD_HEIGHT; y++) {
                const uint8_t *p = s->vdc_copy + y * SH7269_LCD_WIDTH * 2;
                for (x = 0; x < SH7269_LCD_WIDTH; x++, p += 2) {
                    uint16_t v = (p[0] << 8) | p[1];
                    uint8_t r = (v >> 11) & 0x1f;
                    uint8_t g = (v >> 5) & 0x3f;
                    uint8_t b = v & 0x1f;

                    *dst++ = 0xff000000
                           | ((r << 3 | r >> 2) << 16)
                           | ((g << 2 | g >> 4) << 8)
                           |  (b << 3 | b >> 2);
                }
            }
            lcd_present(s);
            return true;
        }
    }

    if (getenv("CDJ_GUI_LCD_DEBUG")) {
        const uint32_t *p = (const uint32_t *)(s->fb + SH7269_LCD_OFFSET);
        size_t n = (size_t)SH7269_LCD_WIDTH * SH7269_LCD_HEIGHT / 2, i, nz = 0;
        static unsigned calls;
        for (i = 0; i < n; i++) {
            if (p[i]) {
                nz++;
            }
        }
        if (calls++ < 40) {
            info_report("lcd_update: call %u  src-nonzero %zu/%zu  surf=%p",
                        calls, nz, n, (void *)dst);
        }
    }

    /*
     * Repaint only when the frame changed; converting every tick starves the
     * vCPU. Use the dirty log, not a DMAC flag: ch6 is a fill (SM=0/DM=1) and
     * the drawing itself arrives as CPU stores.
     */
    /* Only the visible extent, not the whole 4 MiB aperture. */
    snap = memory_region_snapshot_and_clear_dirty(s->scan, SH7269_LCD_OFFSET,
                                                  SH7269_LCD_BYTES,
                                                  DIRTY_MEMORY_VGA);
    changed = memory_region_snapshot_get_dirty(s->scan, snap,
                                               SH7269_LCD_OFFSET,
                                               SH7269_LCD_BYTES);
    /* CDJ_GUI_LCD_FORCE: always repaint (gdbstub writes set no dirty bit). */
    if (!s->invalid && !changed && !getenv("CDJ_GUI_LCD_FORCE")) {
        g_free(snap);
        return true;
    }
    g_free(snap);
    s->dirty = false;
    s->invalid = false;

    /* CDJ_GUI_LCD_TESTPATTERN: draw colour bars instead of the frame, to test
     * the console pipeline. */
    if (getenv("CDJ_GUI_LCD_TESTPATTERN")) {
        static const uint32_t bars[8] = {
            0xffffffff, 0xffffff00, 0xff00ffff, 0xff00ff00,
            0xffff00ff, 0xffff0000, 0xff0000ff, 0xff202020,
        };
        int band = SH7269_LCD_HEIGHT / 8;
        for (y = 0; y < SH7269_LCD_HEIGHT; y++) {
            uint32_t c = bars[y / band < 8 ? y / band : 7];
            for (x = 0; x < SH7269_LCD_WIDTH; x++) {
                uint32_t shade = 0x40 + (x * 0xc0) / SH7269_LCD_WIDTH;
                uint8_t r = ((c >> 16) & 0xff) * shade / 255;
                uint8_t g = ((c >> 8) & 0xff) * shade / 255;
                uint8_t b = (c & 0xff) * shade / 255;
                *dst++ = 0xff000000 | (r << 16) | (g << 8) | b;
            }
        }
        lcd_present(s);
        return true;
    }

    for (y = 0; y < SH7269_LCD_HEIGHT; y++) {
        for (x = 0; x < SH7269_LCD_WIDTH; x++) {
            uint16_t p = (src[0] << 8) | src[1];      /* big-endian RGB565 */
            uint8_t r = (p >> 11) & 0x1f;
            uint8_t g = (p >> 5) & 0x3f;
            uint8_t b = p & 0x1f;

            /* Expand to 8 bits, replicating the top bits into the low ones. */
            *dst++ = 0xff000000
                   | ((r << 3 | r >> 2) << 16)
                   | ((g << 2 | g >> 4) << 8)
                   |  (b << 3 | b >> 2);
            src += 2;
        }
    }
    lcd_present(s);

    /* Log once when the frame first has content (CPU stores included). */
    {
        static bool announced;

        if (!announced) {
            const uint32_t *p = (const uint32_t *)(s->fb + SH7269_LCD_OFFSET);
            size_t n = (size_t)SH7269_LCD_WIDTH * SH7269_LCD_HEIGHT / 2;
            size_t i, nz = 0;

            for (i = 0; i < n; i++) {
                if (p[i]) {
                    nz++;
                }
            }
            if (nz) {
                announced = true;
                info_report("lcd: PANEL HAS CONTENT -- %zu of %zu longwords "
                            "non-zero", nz, n);
            }
        }
    }
    return true;
}

static void lcd_invalidate(void *opaque)
{
    ((Sh7269Lcd *)opaque)->invalid = true;
}

/*
 * CDJ_GUI_FRAME_FILE=<path>: publish the scanned-out frame to a file, checked
 * CDJ_GUI_FRAME_HZ (default 120) times a host second and rewritten whenever it
 * changed, for a viewer that wants the screen faster than a display backend
 * refreshes it (QEMU's VNC server stops at 33 Hz). The virtual deck app
 * (emulator/app/) reads it. Off unless set; the console is untouched.
 *
 * Layout, integers little-endian:
 *   0   "CDJLCD1\0"
 *   8   u32 done      sequence number of the last frame written in full
 *   12  u16 width, u16 height (800 x 480)
 *   16  u32 format    1 = RGB565 big-endian, as the VDC scans it out
 *   20  12 bytes zero
 *   32  the frame, width * height * 2 bytes
 *   end u32 started   sequence number of the frame being written
 * A frame is written as started, pixels, done. A reader that reads the file
 * front to back and finds done == started has a whole frame.
 *
 * The file is written by a thread of its own. A write can block for a second
 * when the file sits on a slow disk (Windows throttles a writer whose dirty
 * pages the disk cannot take), and on the main loop that held the BQL and
 * stopped the display CPU with it: no CMI0 tick taken, no link transfer, the
 * screen frozen. A frame that comes while the last is being written replaces
 * the one waiting.
 */
#define CDJ_FRAME_HDR 32

static struct {
    FILE *f;
    QEMUTimer *timer;
    unsigned period_ms;
    uint8_t *cur, *prev, *next, *out;
    bool sent;
    QemuThread thread;
    QemuMutex lock;
    QemuCond ready;
    bool pending;
} gui_frame;

static void gui_frame_put32(long off, uint32_t v)
{
    uint8_t b[4] = { v, v >> 8, v >> 16, v >> 24 };

    fseek(gui_frame.f, off, SEEK_SET);
    fwrite(b, 1, 4, gui_frame.f);
}

static void gui_frame_tick(void *opaque)
{
    Sh7269Lcd *s = opaque;
    uint32_t reg = vdc_scanout_reg(), base = 0;

    timer_mod(gui_frame.timer, qemu_clock_get_ms(QEMU_CLOCK_REALTIME)
                               + gui_frame.period_ms);
    if (reg) {
        physical_memory_read(reg, &base, 4);
        base = be32_to_cpu(base);
    }
    if (base) {
        physical_memory_read(base, gui_frame.cur, SH7269_LCD_BYTES);
    } else {
        memcpy(gui_frame.cur, s->fb + SH7269_LCD_OFFSET, SH7269_LCD_BYTES);
    }
    if (gui_frame.sent && !memcmp(gui_frame.cur, gui_frame.prev, SH7269_LCD_BYTES)) {
        return;
    }
    memcpy(gui_frame.prev, gui_frame.cur, SH7269_LCD_BYTES);
    gui_frame.sent = true;
    qemu_mutex_lock(&gui_frame.lock);
    memcpy(gui_frame.next, gui_frame.cur, SH7269_LCD_BYTES);
    gui_frame.pending = true;
    qemu_cond_signal(&gui_frame.ready);
    qemu_mutex_unlock(&gui_frame.lock);
}

static void *gui_frame_writer(void *opaque)
{
    uint32_t seq = 0;

    for (;;) {
        qemu_mutex_lock(&gui_frame.lock);
        while (!gui_frame.pending) {
            qemu_cond_wait(&gui_frame.ready, &gui_frame.lock);
        }
        memcpy(gui_frame.out, gui_frame.next, SH7269_LCD_BYTES);
        gui_frame.pending = false;
        qemu_mutex_unlock(&gui_frame.lock);

        seq++;
        gui_frame_put32(CDJ_FRAME_HDR + SH7269_LCD_BYTES, seq);
        fflush(gui_frame.f);
        fseek(gui_frame.f, CDJ_FRAME_HDR, SEEK_SET);
        fwrite(gui_frame.out, 1, SH7269_LCD_BYTES, gui_frame.f);
        fflush(gui_frame.f);
        gui_frame_put32(8, seq);
        fflush(gui_frame.f);
    }
    return NULL;
}

static void gui_frame_init(Sh7269Lcd *s)
{
    const char *path = getenv("CDJ_GUI_FRAME_FILE");
    const char *hz = getenv("CDJ_GUI_FRAME_HZ");
    uint8_t hdr[CDJ_FRAME_HDR] = "CDJLCD1";
    unsigned rate = hz && atoi(hz) > 0 ? atoi(hz) : 120;

    if (!path || !*path) {
        return;
    }
#ifdef _WIN32
    /* "T": a temporary file, which Windows keeps in its cache instead of
     * writing it back, so a slow disk does not limit the frame rate. */
    gui_frame.f = fopen(path, "w+bT");
#else
    gui_frame.f = fopen(path, "w+b");
#endif
    if (!gui_frame.f) {
        warn_report("CDJ_GUI_FRAME_FILE: cannot open %s: %s", path,
                    strerror(errno));
        return;
    }
    stw_le_p(hdr + 12, SH7269_LCD_WIDTH);
    stw_le_p(hdr + 14, SH7269_LCD_HEIGHT);
    stl_le_p(hdr + 16, 1);
    fwrite(hdr, 1, sizeof(hdr), gui_frame.f);
    gui_frame.cur = g_malloc0(SH7269_LCD_BYTES);
    gui_frame.prev = g_malloc0(SH7269_LCD_BYTES);
    gui_frame.next = g_malloc0(SH7269_LCD_BYTES);
    gui_frame.out = g_malloc0(SH7269_LCD_BYTES);
    fwrite(gui_frame.cur, 1, SH7269_LCD_BYTES, gui_frame.f);
    gui_frame_put32(CDJ_FRAME_HDR + SH7269_LCD_BYTES, 0);
    fflush(gui_frame.f);
    qemu_mutex_init(&gui_frame.lock);
    qemu_cond_init(&gui_frame.ready);
    qemu_thread_create(&gui_frame.thread, "cdj-frames", gui_frame_writer, NULL,
                       QEMU_THREAD_DETACHED);
    gui_frame.period_ms = MAX(1000 / rate, 1);
    gui_frame.timer = timer_new_ms(QEMU_CLOCK_REALTIME, gui_frame_tick, s);
    timer_mod(gui_frame.timer, qemu_clock_get_ms(QEMU_CLOCK_REALTIME));
    info_report("sh7269gui: frames to %s, checked every %u ms", path,
                gui_frame.period_ms);
}

/*
 * CDJ_GUI_BAND_FPS=<ms>: every <ms> of virtual time, compare the deck
 * screen's waveform band (x 60-740, y 110-275) of the displayed frame with
 * the last sample, and print at exit how many times a second it changed.
 * Sampled inside the board, so unlike monitor screendumps (~45-90 a second)
 * it can count past the display's frame rate.
 */
#define BAND_X0 60
#define BAND_X1 740
#define BAND_Y0 110
#define BAND_Y1 276
#define BAND_ROW_BYTES ((BAND_X1 - BAND_X0) * 2)

typedef struct {
    QEMUTimer *timer;
    int64_t period_ns;
    uint8_t *last;
    unsigned changes[300];              /* per 1 s of virtual time */
    unsigned samples;
    Notifier exit;
} GuiBandFps;

static void band_fps_sample(void *opaque)
{
    GuiBandFps *b = opaque;
    uint32_t reg = vdc_scanout_reg();
    uint32_t base = 0;
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    int64_t sec = now / NANOSECONDS_PER_SECOND;
    bool changed = false;
    int y;

    /* the frame lcd_update shows: the VDC's buffer, or LCD memory */
    if (reg) {
        physical_memory_read(reg, &base, 4);
        base = be32_to_cpu(base);
    }
    for (y = BAND_Y0; y < BAND_Y1; y++) {
        uint32_t off = (y * SH7269_LCD_WIDTH + BAND_X0) * 2;
        uint8_t *copy = b->last + (y - BAND_Y0) * BAND_ROW_BYTES;
        uint8_t row[BAND_ROW_BYTES];

        if (base) {
            physical_memory_read(base + off, row, BAND_ROW_BYTES);
        } else {
            memcpy(row, lcd_state->fb + SH7269_LCD_OFFSET + off,
                   BAND_ROW_BYTES);
        }
        if (changed || memcmp(copy, row, BAND_ROW_BYTES)) {
            memcpy(copy, row, BAND_ROW_BYTES);
            changed = true;
        }
    }
    if (changed && b->samples && (uint64_t)sec < ARRAY_SIZE(b->changes)) {
        b->changes[sec]++;
    }
    b->samples++;
    timer_mod(b->timer, now + b->period_ns);
}

static void band_fps_summary(Notifier *n, void *data)
{
    GuiBandFps *b = container_of(n, GuiBandFps, exit);
    char line[ARRAY_SIZE(b->changes) * 4 + 1];
    int p = 0;
    unsigned i, last = 0;

    for (i = 0; i < ARRAY_SIZE(b->changes); i++) {
        if (b->changes[i]) {
            last = i + 1;
        }
    }
    for (i = 0; i < last; i++) {
        p += snprintf(line + p, sizeof(line) - p, "%u ", b->changes[i]);
    }
    info_report("lcd: waveform band changes per 1 s (sampled every %" PRId64
                " us): %s", b->period_ns / 1000, line);
}

static void band_fps_init(void)
{
    const char *e = getenv("CDJ_GUI_BAND_FPS");
    long ms = e ? strtol(e, NULL, 0) : 0;
    GuiBandFps *b;

    if (ms <= 0) {
        return;
    }
    b = g_new0(GuiBandFps, 1);
    b->period_ns = ms * SCALE_MS;
    b->last = g_malloc0((BAND_Y1 - BAND_Y0) * BAND_ROW_BYTES);
    b->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, band_fps_sample, b);
    timer_mod(b->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + b->period_ns);
    b->exit.notify = band_fps_summary;
    qemu_add_exit_notifier(&b->exit);
}

/*
 * Host keyboard to front panel (cdj_gui_keys.c). The report bits are the ones
 * midi/cdj_actions.py lists as confirmed unless marked otherwise; keep the two
 * tables in step.
 *
 *   Space play/pause    C cue           Q/W/E loop in/out/reloop
 *   Up/Down browse      PgUp/PgDn x10   Enter/Right load/enter  Left/Esc/Bksp back
 *   , .  track -/+      [ ]  search -/+ (held)
 *   - =  nudge slower/faster while held, Shift for a harder nudge
 *   B browse  M menu  U usb  L link  R rekordbox  D disc  T tag list  I info
 *   S sync  A master  K master tempo  P tempo range  V slip  J jog mode  Z reverse
 *
 * CDJ_PANEL_SWEEP=1 adds a probe for unnamed bits: F9/F10 pick a report
 * byte, F1-F8 press its bits.
 */
static const CdjGuiKey cdj_gui_keys[] = {
    { Q_KEY_CODE_SPC,           0x10, 0x01, "PLAY/PAUSE",   true  },
    { Q_KEY_CODE_C,             0x10, 0x02, "CUE",          true  },
    { Q_KEY_CODE_E,             0x10, 0x04, "RELOOP/EXIT",  true  },
    { Q_KEY_CODE_W,             0x10, 0x08, "LOOP OUT",     true  },
    { Q_KEY_CODE_Q,             0x10, 0x10, "LOOP IN",      true  },
    { Q_KEY_CODE_RET,           0x11, 0x01, "ROTARY PUSH",  true  },
    { Q_KEY_CODE_KP_ENTER,      0x11, 0x01, "ROTARY PUSH",  true  },
    { Q_KEY_CODE_RIGHT,         0x11, 0x01, "ROTARY PUSH",  true  },
    { Q_KEY_CODE_V,             0x11, 0x02, "SLIP",         true  },
    { Q_KEY_CODE_Z,             0x11, 0x04, "DIRECTION REV", true },
    { Q_KEY_CODE_COMMA,         0x12, 0x04, "TRACK -",      true  },
    { Q_KEY_CODE_DOT,           0x12, 0x08, "TRACK +",      true  },
    { Q_KEY_CODE_BRACKET_LEFT,  0x12, 0x10, "SEARCH -",     true  },
    { Q_KEY_CODE_BRACKET_RIGHT, 0x12, 0x20, "SEARCH +",     true  },
    { Q_KEY_CODE_R,             0x13, 0x01, "REKORDBOX",    false },
    { Q_KEY_CODE_L,             0x13, 0x02, "LINK",         false },
    { Q_KEY_CODE_U,             0x13, 0x04, "USB",          true  },
    { Q_KEY_CODE_D,             0x13, 0x10, "DISC",         false },
    { Q_KEY_CODE_B,             0x14, 0x01, "BROWSE",       true  },
    { Q_KEY_CODE_T,             0x14, 0x02, "TAG LIST",     true  },
    { Q_KEY_CODE_I,             0x14, 0x04, "INFO",         true  },
    { Q_KEY_CODE_M,             0x14, 0x08, "MENU",         true  },
    { Q_KEY_CODE_ESC,           0x14, 0x10, "BACK",         true  },
    { Q_KEY_CODE_LEFT,          0x14, 0x10, "BACK",         true  },
    { Q_KEY_CODE_BACKSPACE,     0x14, 0x10, "BACK",         true  },
    { Q_KEY_CODE_J,             0x15, 0x01, "JOG MODE",     false },
    { Q_KEY_CODE_S,             0x15, 0x02, "SYNC",         true  },
    { Q_KEY_CODE_A,             0x15, 0x04, "MASTER",       false },
    { Q_KEY_CODE_P,             0x15, 0x08, "TEMPO RANGE",  true  },
    { Q_KEY_CODE_K,             0x15, 0x10, "MASTER TEMPO", true  },
};

/*
 * Touch screen from the host mouse (CDJ_TOUCH=1): left button is the finger.
 * Changes are forwarded to MAIN's key socket (CDJ_TOUCH_FWD overrides the
 * name), which holds short clicks long enough for the firmware's filter.
 * Off by default because registering an ABS handler switches the gtk window
 * to absolute pointer mode.
 */
typedef struct {
    CdjTouch cur;
    CdjTouch sent;              /* last state forwarded                      */
    const char *fwd;
    Notifier exit;
} GuiTouch;

static GuiTouch *gui_touch;

static void gui_touch_changed(GuiTouch *s)
{
    bool edge = s->cur.down != s->sent.down;

    /* Forward presses, drags and releases, not hovering. */
    if (!edge && (!s->cur.down
                  || (s->cur.x == s->sent.x && s->cur.y == s->sent.y))) {
        return;
    }
    if (edge) {
        info_report("touch: %s at (%u, %u)", s->cur.down ? "DOWN" : "UP",
                    s->cur.x, s->cur.y);
    }
    s->sent = s->cur;
    cdj_touch_send(s->fwd, &s->cur);
}

static void gui_touch_event(DeviceState *dev, QemuConsole *src,
                            QemuInputEvent *evt)
{
    GuiTouch *s = gui_touch;

    if (!s || !lcd_state || src != lcd_state->con) {
        return;
    }
    switch (evt->type) {
    case INPUT_EVENT_KIND_ABS: {
        InputMoveEvent *m = &evt->abs;

        /* The axis spans the 800x480 console at any window zoom. */
        if (m->axis == INPUT_AXIS_X) {
            s->cur.x = qemu_input_scale_axis(m->value, INPUT_EVENT_ABS_MIN,
                                             INPUT_EVENT_ABS_MAX, 0,
                                             CDJ_TOUCH_W - 1);
        } else if (m->axis == INPUT_AXIS_Y) {
            s->cur.y = qemu_input_scale_axis(m->value, INPUT_EVENT_ABS_MIN,
                                             INPUT_EVENT_ABS_MAX, 0,
                                             CDJ_TOUCH_H - 1);
        }
        break;
    }
    case INPUT_EVENT_KIND_BTN: {
        InputBtnEvent *b = &evt->btn;

        if (b->button == INPUT_BUTTON_LEFT) {
            s->cur.down = b->down;
            s->cur.events++;
        }
        break;
    }
    default:
        break;
    }
}

/* A move and its button arrive as one batch; act once the batch is whole. */
static void gui_touch_sync(DeviceState *dev)
{
    if (gui_touch) {
        gui_touch_changed(gui_touch);
    }
}

static QemuInputHandler gui_touch_handler = {
    .name  = "CDJ touch screen",
    .mask  = INPUT_EVENT_MASK_ABS | INPUT_EVENT_MASK_BTN,
    .event = gui_touch_event,
    .sync  = gui_touch_sync,
};

static void gui_touch_summary(Notifier *n, void *opaque)
{
    GuiTouch *s = container_of(n, GuiTouch, exit);

    info_report("touch: %" PRIu64 " button events from the window",
                s->cur.events);
}

static void gui_touch_init(void)
{
    const char *fwd = getenv("CDJ_TOUCH_FWD");
    GuiTouch *s;

    if (!cdj_touch_enabled()) {
        return;
    }
    if (!fwd || !*fwd) {
        fwd = getenv(CDJ_PANELKEY_ENV);
    }
    if (!fwd || !*fwd) {
        warn_report("touch: CDJ_TOUCH is set but neither CDJ_TOUCH_FWD nor "
                    CDJ_PANELKEY_ENV " names MAIN's socket -- clicks go "
                    "nowhere");
        return;
    }
    s = g_new0(GuiTouch, 1);
    s->fwd = fwd;
    gui_touch = s;
    qemu_input_handler_register(NULL, &gui_touch_handler);
    s->exit.notify = gui_touch_summary;
    qemu_add_exit_notifier(&s->exit);
    info_report("sh7269gui: touch screen live -- left button is a finger, "
                "forwarded to %s", fwd);
}

static const GraphicHwOps lcd_ops = {
    .gfx_update = lcd_update,
    .invalidate = lcd_invalidate,
};

/*
 * 0x2C000000-0x2FFFFFFF is an uncached view of the CS3 SDRAM at 0x0C000000
 * (manual table 10.2), so the LCD is an alias of the SDRAM and CPU stores and
 * DMA land in the same place. 0x1C000000 is separate on-chip RAM (manual
 * table 47.2). CDJ_GUI_LEGACY_MAP=1 gives 0x2C its own RAM block instead.
 */
void lcd_init(MemoryRegion *sysmem, MemoryRegion *sdram)
{
    Sh7269Lcd *s = g_new0(Sh7269Lcd, 1);

    if (getenv("CDJ_GUI_LEGACY_MAP")) {
        memory_region_init_ram(&s->iomem, NULL, "sh7269.lcd", SH7269_LCD_SIZE,
                               &error_fatal);
        memory_region_add_subregion(sysmem, SH7269_LCD_BASE, &s->iomem);
        s->fb = memory_region_get_ram_ptr(&s->iomem);
        memory_region_set_log(&s->iomem, true, DIRTY_MEMORY_VGA);
        s->scan = &s->iomem;
    } else {
        memory_region_init_alias(&s->iomem, NULL, "sh7269.sdram-2c", sdram, 0,
                                 memory_region_size(sdram));
        memory_region_add_subregion(sysmem, SH7269_LCD_BASE, &s->iomem);
        s->fb = memory_region_get_ram_ptr(sdram);
        memory_region_set_log(sdram, true, DIRTY_MEMORY_VGA);
        s->scan = sdram;
    }

    s->con = qemu_graphic_console_create(NULL, 0, &lcd_ops, s);
    qemu_console_resize(s->con, SH7269_LCD_WIDTH, SH7269_LCD_HEIGHT);
    lcd_state = s;
    gui_refresh_timer_init(s);
    present_fps_init();
    band_fps_init();
    cdj_gui_keys_init(cdj_gui_keys, ARRAY_SIZE(cdj_gui_keys), "sh7269gui");
    gui_touch_init();
    gui_frame_init(s);
}


/*
 * VDC4 CLUT tables at 0xFFFF6000 (three blocks: 6000-63FF, 6400-67FF,
 * 6800-6BFF), as storage. Inside the sh7269.onchip-hi RAM window, so mapped
 * at a higher priority.
 */
#define SH7269_VDC4_BASE    0xFFFF6000
#define SH7269_VDC4_SIZE    0x0C00

typedef struct {
    MemoryRegion iomem;
    uint8_t reg[SH7269_VDC4_SIZE];
} Sh7269Vdc;

static uint64_t vdc_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269Vdc *s = opaque;
    uint64_t v = 0;
    unsigned i;

    for (i = 0; i < size; i++) {
        v = (v << 8) | s->reg[(off + i) % SH7269_VDC4_SIZE];
    }
    if (getenv("CDJ_GUI_VDC_DEBUG")) {
        static unsigned n;
        if (n++ < 200) {
            info_report("vdc: read  +0x%03x size %u -> 0x%llx",
                        (unsigned)off, size, (unsigned long long)v);
        }
    }
    return v;
}

static void vdc_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269Vdc *s = opaque;
    unsigned i;

    for (i = 0; i < size; i++) {
        s->reg[(off + size - 1 - i) % SH7269_VDC4_SIZE] = val >> (8 * i);
    }
    if (getenv("CDJ_GUI_VDC_DEBUG")) {
        static unsigned n;
        if (n++ < 200) {
            info_report("vdc: write +0x%03x size %u = 0x%llx",
                        (unsigned)off, size, (unsigned long long)val);
        }
    }
}

static const MemoryRegionOps vdc_ops = {
    .read = vdc_read,
    .write = vdc_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static const VMStateDescription vmstate_vdc4 = {
    .name = "sh7269-vdc4",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT8_ARRAY(reg, Sh7269Vdc, SH7269_VDC4_SIZE),
        VMSTATE_END_OF_LIST()
    }
};

void vdc_init(MemoryRegion *sysmem)
{
    Sh7269Vdc *s = g_new0(Sh7269Vdc, 1);

    vmstate_register_any(NULL, &vmstate_vdc4, s);
    memory_region_init_io(&s->iomem, NULL, &vdc_ops, s, "sh7269.vdc4",
                          SH7269_VDC4_SIZE);
    /* priority 1: must win over sh7269.onchip-hi, which covers this range */
    memory_region_add_subregion_overlap(sysmem, SH7269_VDC4_BASE,
                                        &s->iomem, 1);
}

/*
 * VDC4 system controller at 0xFFFF7A80 (manual table 37.7). The firmware
 * programs:
 *
 *      SYSCNT_INT2      = 0x00001000     INT_STA3    -- VLINE armed
 *      SYSCNT_INT4      = 0x00001000     INT_OUT3_ON -- VLINE output enabled
 *      SYSCNT_PANEL_CLK = 0x2102         (reset value is 0x0001)
 *
 * VLINE is vector 174 (IPR10 bits 7-4), handler at 0xFFF800D4.
 *
 *   +0x00 SYSCNT_INT1   +0x04 SYSCNT_INT2   +0x08 SYSCNT_INT3
 *   +0x0C SYSCNT_INT4   +0x10 PANEL_CLK (16) +0x12 CLUT (16, read-only)
 *
 * INT_STA*: write 0 clears the status, write 1 starts acceptance; reads 1
 * when an interrupt has occurred.
 *
 * CDJ_GUI_VLINE_HZ sets the frame rate (default 60); CDJ_GUI_VLINE_OFF=1
 * stops the timer.
 */
#define SH7269_VDCSYS_BASE      0xFFFF7A80
#define SH7269_VDCSYS_SIZE      0x20
#define SH7269_VLINE_VECTOR     174         /* manual table 7.4 */
#define SH7269_VLINE_PRIO       5           /* firmware writes IPR10 = 0x0555 */
#define VDCSYS_VLINE_BIT        (1u << 12)  /* INT_STA3 / INT_OUT3_ON */

/*
 * Video interrupt vectors 171-179. SYSCNT_INT2 packs INT_STA0..7 at a 4-bit
 * stride (manual 37.2.2) and each handler returns unless both its enable bit
 * (SYSCNT_INT4) and status bit are set:
 *
 *   171 bit 0  INT_STA0  VI_VSYNC     video input vsync (unused on this deck)
 *   172 bit 4  INT_STA1  LO_VSYNC     LCD output vsync: start of frame
 *   173 bit 8  INT_STA2  VSYNCERR     error
 *   174 bit 12 INT_STA3  VLINE        mid-frame scanline
 *   175 bit 16 INT_STA4  VFIELD       field toggle, interlaced only
 *   176 bit 20 INT_STA5  VBUFERR1     error
 *   177 bit 24 INT_STA6  VBUFERR2     error
 *   178 bit 28 INT_STA7  VBUFERR3     error
 *   179 SYSCNT_INT1 bit 0 INT_STA8    VBUFERR4  error (a second register pair)
 *
 * Only LO_VSYNC, VLINE and VFIELD are raised; the rest are faults.
 */
#define SH7269_LO_VSYNC_VECTOR  172
#define VDCSYS_LO_VSYNC_BIT     (1u << 4)   /* INT_STA1 / INT_OUT1_ON */
#define SH7269_VFIELD_VECTOR    175
#define VDCSYS_VFIELD_BIT       (1u << 16)  /* INT_STA4 / INT_OUT4_ON */

typedef struct {
    MemoryRegion iomem;
    QEMUTimer *timer;
    SuperHCPU *cpu;
    uint32_t int1, int2, int3, int4;
    uint16_t panel_clk, clut;
    uint64_t period_ns;
    unsigned fired;
} Sh7269VdcSys;

static void vdcsys_rearm(Sh7269VdcSys *s)
{
    timer_mod(s->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + s->period_ns);
}

static void vdcsys_fire(void *opaque)
{
    Sh7269VdcSys *s = opaque;

    /* Raise only the sources whose output the firmware has enabled. */
    static const struct { uint32_t bit; int vec; const char *name; } sources[] = {
        { VDCSYS_LO_VSYNC_BIT, SH7269_LO_VSYNC_VECTOR, "LO_VSYNC" },
        { VDCSYS_VLINE_BIT,    SH7269_VLINE_VECTOR,    "VLINE"    },
        { VDCSYS_VFIELD_BIT,   SH7269_VFIELD_VECTOR,   "VFIELD"   },
    };
    unsigned i;

    /* In frame order: start of frame, scanline, field. */
    for (i = 0; i < ARRAY_SIZE(sources); i++) {
        if (!(s->int4 & sources[i].bit)) {
            continue;
        }
        s->int2 |= sources[i].bit;           /* INT_STAn: an interrupt occurred */
        sh2a_raise(s->cpu, sources[i].vec, SH7269_VLINE_PRIO);
        if (getenv("CDJ_GUI_VLINE_DEBUG") && s->fired < 40) {
            info_report("vdcsys: %s #%u vec=%d int2=0x%08x int4=0x%08x",
                        sources[i].name, s->fired, sources[i].vec,
                        s->int2, s->int4);
        }
        s->fired++;
    }
    vdcsys_rearm(s);
}

static uint64_t vdcsys_read(void *opaque, hwaddr off, unsigned size)
{
    Sh7269VdcSys *s = opaque;
    uint64_t v;

    switch (off) {
    case 0x00: v = s->int1; break;
    case 0x04: v = s->int2; break;
    case 0x08: v = s->int3; break;
    case 0x0C: v = s->int4; break;
    case 0x10: v = s->panel_clk; break;
    case 0x12: v = s->clut; break;
    default:   v = 0; break;
    }
    if (getenv("CDJ_GUI_VDC_DEBUG")) {
        info_report("vdcsys: read  +0x%02x size %u -> 0x%llx",
                    (unsigned)off, size, (unsigned long long)v);
    }
    return v;
}

static void vdcsys_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    Sh7269VdcSys *s = opaque;

    switch (off) {
    case 0x00: s->int1 = val; break;
    case 0x08: s->int3 = val; break;
    case 0x04:
        /* Writing 0 (clear) or 1 (start acceptance) both leave the status
         * low until the next event. */
        s->int2 &= ~(uint32_t)val;
        break;
    case 0x0C: s->int4 = val; break;
    case 0x10: s->panel_clk = val; break;
    default: break;
    }
    if (getenv("CDJ_GUI_VDC_DEBUG")) {
        info_report("vdcsys: write +0x%02x size %u = 0x%llx",
                    (unsigned)off, size, (unsigned long long)val);
    }
}

static const MemoryRegionOps vdcsys_ops = {
    .read = vdcsys_read,
    .write = vdcsys_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static const VMStateDescription vmstate_vdcsys = {
    .name = "sh7269-vdcsys",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_TIMER_PTR(timer, Sh7269VdcSys),
        VMSTATE_UINT32(int1, Sh7269VdcSys),
        VMSTATE_UINT32(int2, Sh7269VdcSys),
        VMSTATE_UINT32(int3, Sh7269VdcSys),
        VMSTATE_UINT32(int4, Sh7269VdcSys),
        VMSTATE_UINT16(panel_clk, Sh7269VdcSys),
        VMSTATE_UINT16(clut, Sh7269VdcSys),
        VMSTATE_UINT64(period_ns, Sh7269VdcSys),
        VMSTATE_END_OF_LIST()
    }
};

void vdcsys_init(MemoryRegion *sysmem, SuperHCPU *cpu)
{
    Sh7269VdcSys *s = g_new0(Sh7269VdcSys, 1);
    const char *hz = getenv("CDJ_GUI_VLINE_HZ");
    unsigned rate = hz ? atoi(hz) : 60;

    if (rate == 0) {
        rate = 60;
    }
    s->cpu = cpu;
    s->panel_clk = 0x0001;                  /* manual: initial value */
    s->period_ns = 1000000000ULL / rate;
    s->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, vdcsys_fire, s);
    vmstate_register_any(NULL, &vmstate_vdcsys, s);

    memory_region_init_io(&s->iomem, NULL, &vdcsys_ops, s, "sh7269.vdc4-syscnt",
                          SH7269_VDCSYS_SIZE);
    /* priority 1: sh7269.onchip-hi covers this range and would swallow it */
    memory_region_add_subregion_overlap(sysmem, SH7269_VDCSYS_BASE,
                                        &s->iomem, 1);
    if (!getenv("CDJ_GUI_VLINE_OFF")) {
        vdcsys_rearm(s);
    }
}
