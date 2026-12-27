/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The SPI link to MAIN. MAIN (little-endian) and the GUI (big-endian) run as
 * separate QEMU processes, so the SPI is carried over a chardev socket named
 * "spilink" on both sides:
 *
 *   GUI:   -chardev socket,id=spilink,path=/tmp/cdj-spi.sock
 *   MAIN:  -chardev socket,id=spilink,path=/tmp/cdj-spi.sock,server=on,wait=off
 *
 * Without the chardev the link is absent.
 */
#include "sh7269gui.h"
#include "cdj_link_ring.h"


SpiLink spilink;

/* Host monotonic milliseconds; QEMU_CLOCK_REALTIME does not warp with -icount. */
static int64_t gui_wall_ms(void)
{
    return qemu_clock_get_ns(QEMU_CLOCK_REALTIME) / 1000000;
}

/* Stamp wall[sec] on first use; a large gap between stamps is a stall. */
static void gui_wall_stamp(int64_t *wall, size_t n, int64_t sec)
{
    if (sec >= 0 && sec < (int64_t)n && !wall[sec]) {
        wall[sec] = gui_wall_ms();
    }
}

/* Real time each virtual second consumed; 1000 means it cost a real second. */
void gui_wall_report(const char *what, const int64_t *wall, size_t n)
{
    char line[60 * 8 + 1];
    unsigned i, p = 0;
    int64_t prev = 0;

    for (i = 0; i < n; i++) {
        int64_t d = 0;

        if (wall[i]) {
            d = prev ? wall[i] - prev : 0;
            prev = wall[i];
        }
        p += snprintf(line + p, sizeof(line) - p, "%" PRId64 " ", d);
    }
    info_report("dmac: link %s real ms per virtual 1 s: %s", what, line);
}

/*
 * Keep window in frames (SPILINK_KEEP_FRAMES, default 8). Large enough for
 * the 9900-byte type-0x39 message that carries the display model.
 */
#define SPILINK_KEEP        (spilink_keep_frames() * SPILINK_FRAME)

static unsigned spilink_keep_frames(void)
{
    static int frames = -1;

    if (frames < 0) {
        const char *e = getenv("SPILINK_KEEP_FRAMES");
        int n = e ? (int)strtoul(e, NULL, 0) : 0;

        frames = n > 0 ? n : 8;
    }
    return frames;
}

/* CDJ_SPILINK_OVERFLOW=1: admit one frame past a full window (default off). */
static bool spilink_overflow_ok(void)
{
    static int on = -1;

    if (on < 0) {
        const char *e = getenv("CDJ_SPILINK_OVERFLOW");

        on = e && *e != '0';
    }
    return on;
}

/*
 * CDJ_GUI_LINK_IDLE_MS=<ms>: after a receive has starved this long, feed it
 * one all-zero frame (default 0, off).
 *
 * The GUI link task waits for both TX and RX TE with a ~1000-tick timeout and
 * on timeout disarms both channels without re-arming, so one starved receive
 * kills the link for the rest of the boot. Real SPI has no flow control; a
 * starved slave still clocks in idle bits. The zero frame fails the header
 * check at 0x0E5018C0 and the driver carries on.
 */
int64_t spilink_idle_ms(void)
{
    static int64_t ms = -1;

    if (ms < 0) {
        const char *e = getenv("CDJ_GUI_LINK_IDLE_MS");

        ms = e ? (int64_t)strtoll(e, NULL, 0) : 0;
    }
    return ms;
}

static int spilink_can_receive(void *opaque)
{
    /* Report the room left in the keep window. Back-pressure is safe: MAIN
     * writes non-blocking and holds the rest of a frame. */
    unsigned room = spilink.rx ? spilink.rx->len : 0;

    /* Polls per virtual second, to tell a starved main loop from lost bytes. */
    {
        int64_t sec = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / 1000000000;

        if (sec >= 0 && sec < (int64_t)ARRAY_SIZE(spilink.poll_bucket)) {
            spilink.poll_bucket[sec]++;
        }
        gui_wall_stamp(spilink.poll_wall, ARRAY_SIZE(spilink.poll_wall), sec);
    }

    if (room >= SPILINK_KEEP) {
        /* Returning 0 forever can wedge the link: MAIN's DMA then holds a
         * frame it can never send. With CDJ_SPILINK_OVERFLOW the oldest whole
         * frame is dropped instead. */
        return spilink_overflow_ok() ? SPILINK_FRAME : 0;
    }
    return (int)(SPILINK_KEEP - room);
}

/*
 * CDJ_SPILINK_DEDUP=1: when the window overflows, evict the oldest frame that
 * has a twin before evicting a distinct one (default off). About 96% of the
 * link is a two-frame idle heartbeat, while display-model frames are rare and
 * would otherwise be dropped before the GUI reads them.
 */
static bool spilink_dedup_ok(void)
{
    static int on = -1;

    if (on < 0) {
        const char *e = getenv("CDJ_SPILINK_DEDUP");

        on = e && *e != '0';
    }
    return on;
}

static uint32_t spilink_frame_hash(const uint8_t *p)
{
    uint32_t h = 2166136261u;
    unsigned i;

    for (i = 0; i < SPILINK_FRAME; i++) {
        h = (h ^ p[i]) * 16777619u;
    }
    return h;
}

/* Multiset of frame hashes in the window, so duplicate lookup is O(1). */
static void spilink_count_add(uint32_t h, int delta)
{
    gpointer key = GUINT_TO_POINTER(h);
    guint n = GPOINTER_TO_UINT(g_hash_table_lookup(spilink.rx_count, key));

    n = (guint)((int)n + delta);
    if (n) {
        g_hash_table_insert(spilink.rx_count, key, GUINT_TO_POINTER(n));
    } else {
        g_hash_table_remove(spilink.rx_count, key);
    }
}

static guint spilink_count_of(uint32_t h)
{
    return GPOINTER_TO_UINT(g_hash_table_lookup(spilink.rx_count,
                                                GUINT_TO_POINTER(h)));
}

/* Keep one hash per complete frame, so eviction never rehashes the window. */
void spilink_hash_sync(void)
{
    unsigned frames = spilink.rx->len / SPILINK_FRAME;

    while (spilink.rx_hash->len > frames) {
        unsigned last = spilink.rx_hash->len - 1;

        spilink_count_add(g_array_index(spilink.rx_hash, uint32_t, last), -1);
        g_array_remove_index(spilink.rx_hash, last);
    }
    while (spilink.rx_hash->len < frames) {
        uint32_t h = spilink_frame_hash(spilink.rx->data +
                                        spilink.rx_hash->len * SPILINK_FRAME);

        g_array_append_val(spilink.rx_hash, h);
        spilink_count_add(h, 1);
    }
}

static void spilink_drop_frame(unsigned idx)
{
    g_byte_array_remove_range(spilink.rx, idx * SPILINK_FRAME, SPILINK_FRAME);
    if (idx < spilink.rx_hash->len) {
        spilink_count_add(g_array_index(spilink.rx_hash, uint32_t, idx), -1);
        g_array_remove_index(spilink.rx_hash, idx);
    }
}

/* The oldest frame with a twin in the window, or -1; the newest copy stays. */
static int spilink_oldest_duplicate(void)
{
    unsigned i, n = spilink.rx_hash->len;

    for (i = 0; i < n; i++) {
        if (spilink_count_of(g_array_index(spilink.rx_hash, uint32_t, i)) > 1) {
            return (int)i;
        }
    }
    return -1;
}

/*
 * CDJ_SPILINK_DUPCAP=<n>: on arrival, keep at most <n> copies of any
 * byte-identical frame (default 0, off). Unlike DEDUP this bounds how far new
 * content sits from the front of the queue; the GUI reads only ~3 frames a
 * second. Collapsing duplicates can empty the queue, in which case see
 * CDJ_GUI_LINK_IDLE_MS.
 */
static unsigned spilink_dupcap(void)
{
    static int cap = -1;

    if (cap < 0) {
        const char *e = getenv("CDJ_SPILINK_DUPCAP");

        cap = e ? (int)strtol(e, NULL, 0) : 0;
        if (cap < 0) {
            cap = 0;
        }
    }
    return (unsigned)cap;
}

/*
 * CDJ_SPILINK_FRESH=<n>: on arrival, keep only the newest <n> pure heartbeats
 * (default 0, off; 2 suits the two alternating deck buffers). A heartbeat is
 * a batch of one type-3 message and carries the whole deck state, so older
 * ones are worthless and only add latency. Frames carrying anything else are
 * kept. Wire layout: +0x18..+0x1B message count repeated, +0x1D first type.
 */
static unsigned spilink_fresh(void)
{
    static int keep = -1;

    if (keep < 0) {
        const char *e = getenv("CDJ_SPILINK_FRESH");

        keep = e ? MAX((int)strtol(e, NULL, 0), 0) : 0;
    }
    return (unsigned)keep;
}

bool spilink_is_heartbeat(const uint8_t *f)
{
    return f[0x18] == 1 && f[0x19] == 1 && f[0x1a] == 1 && f[0x1b] == 1
        && f[0x1d] == 3;
}

static void spilink_supersede_heartbeats(unsigned keep)
{
    unsigned frames = spilink.rx->len / SPILINK_FRAME, seen = 0;
    int i;

    spilink_hash_sync();
    for (i = (int)frames - 1; i >= 0; i--) {
        if (!spilink_is_heartbeat(spilink.rx->data + i * SPILINK_FRAME)) {
            continue;
        }
        if (!seen) {
            const uint8_t *f = spilink.rx->data + i * SPILINK_FRAME;

            /* Handed out by the idle feeder when the queue runs dry. */
            memcpy(spilink.last_hb, f, SPILINK_FRAME);
            spilink.have_hb = true;
            /* CDJ_SPILINK_POSLOG=1: log the heartbeat's position word
             * (+0x09C, ms) whenever it changes. */
            if (getenv("CDJ_SPILINK_POSLOG")) {
                static uint32_t last_pos;
                uint32_t pos = ldl_he_p(f + 0x9c);

                if (pos != last_pos) {
                    last_pos = pos;
                    info_report("spilink: pos %08x at %" PRId64 " ms", pos,
                                qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / 1000000);
                }
            }
        }
        if (++seen > keep) {
            spilink_drop_frame((unsigned)i);
            spilink.fresh_dropped++;
        }
    }
}

/* The oldest frame that has more than <cap> copies in the window, or -1. */
static int spilink_over_cap(unsigned cap)
{
    unsigned i, n = spilink.rx_hash->len;

    for (i = 0; i < n; i++) {
        if (spilink_count_of(g_array_index(spilink.rx_hash, uint32_t, i))
            > cap) {
            return (int)i;
        }
    }
    return -1;
}

/* Drop the hashes of frames the receive DMA consumed. A read that is not
 * whole frames resets the cache. */
void spilink_consume_hashes(uint32_t n)
{
    unsigned frames = n / SPILINK_FRAME;

    unsigned i;

    if (!spilink.rx_hash) {
        return;
    }
    if (n % SPILINK_FRAME || frames > spilink.rx_hash->len) {
        g_array_set_size(spilink.rx_hash, 0);
        g_hash_table_remove_all(spilink.rx_count);
        return;
    }
    for (i = 0; i < frames; i++) {
        spilink_count_add(g_array_index(spilink.rx_hash, uint32_t, i), -1);
    }
    g_array_remove_range(spilink.rx_hash, 0, frames);
}

/* CDJ_GUI_RXDUMP=<file>: write the bytes the receive DMA hands the guest. */
void spilink_rxdump(const uint8_t *p, uint32_t n)
{
    static FILE *f;
    static int tried;
    const char *path = getenv("CDJ_GUI_RXDUMP");

    if (!path) {
        return;
    }
    if (!f && !tried) {
        tried = 1;
        f = fopen(path, "wb");
    }
    if (f) {
        fwrite(p, 1, n, f);
        fflush(f);
    }
}

static void spilink_receive(void *opaque, const uint8_t *buf, int size)
{
    /* Bytes delivered per virtual second. */
    {
        int64_t sec = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / 1000000000;

        spilink.rx_in_bytes += size;
        if (sec >= 0 && sec < (int64_t)ARRAY_SIZE(spilink.rx_in_bucket)) {
            spilink.rx_in_bucket[sec] += size;
        }
        gui_wall_stamp(spilink.rx_wall, ARRAY_SIZE(spilink.rx_wall), sec);
    }

    /* Log where non-zero content starts in each chunk (chunk-relative, not
     * frame-aligned), when it changes. */
    {
        int i, nz = 0, first = -1;

        for (i = 0; i < size; i++) {
            if (buf[i]) {
                if (first < 0) {
                    first = i;
                }
                nz++;
            }
        }
        if (nz) {
            static int last_first = -2, last_nz;

            if (first != last_first || nz != last_nz) {
                last_first = first;
                last_nz = nz;
                info_report("spilink: RX SOCKET first non-zero at +0x%03x, "
                            "%d of %d bytes non-zero", first, nz, size);
            }
        }
    }

    /* CDJ_SPILINK_SKEW=<bytes>: drop the first <bytes> of the stream once,
     * shifting every later frame boundary (diagnostic). */
    {
        static int skew = -1;
        static int dropped;

        if (skew < 0) {
            const char *e = getenv("CDJ_SPILINK_SKEW");

            skew = e ? (int)strtol(e, NULL, 0) : 0;
            if (skew) {
                info_report("spilink: SKEW armed -- dropping the first %d "
                            "bytes to realign the frame grid", skew);
            }
        }
        if (skew > 0 && dropped < skew) {
            int drop = MIN(skew - dropped, size);

            dropped += drop;
            buf += drop;
            size -= drop;
            if (dropped >= skew) {
                info_report("spilink: SKEW complete -- %d bytes dropped, grid "
                            "shifted", dropped);
            }
            if (size <= 0) {
                return;
            }
        }
    }

    g_byte_array_append(spilink.rx, buf, size);

    if (spilink_fresh()) {
        spilink_supersede_heartbeats(spilink_fresh());
    }

    /* Collapse duplicates first, whether or not the window is full. */
    if (spilink_dupcap()) {
        unsigned cap = spilink_dupcap();
        int over;

        spilink_hash_sync();
        while ((over = spilink_over_cap(cap)) >= 0) {
            spilink_drop_frame((unsigned)over);
            spilink.dupcap_dropped++;
        }
    }

    /* Drop whole frames only, or every later read straddles two frames. */
    while (spilink.rx->len > SPILINK_KEEP) {
        int dup = -1;

        if (spilink_dedup_ok()) {
            spilink_hash_sync();
            dup = spilink_oldest_duplicate();
        }
        if (dup >= 0) {
            spilink_drop_frame((unsigned)dup);
            spilink.dedup_dropped++;
        } else {
            spilink_drop_frame(0);
            spilink.fifo_dropped++;
        }
    }
}

static int spilink_pre_save(void *opaque)
{
    spilink.mig_rx = spilink.rx->data;
    spilink.mig_rx_len = spilink.rx->len;
    spilink.mig_hash = (uint32_t *)spilink.rx_hash->data;
    spilink.mig_hash_len = spilink.rx_hash->len;
    return 0;
}

static void spilink_post_save(void *opaque)
{
    spilink.mig_rx = NULL;
    spilink.mig_hash = NULL;
}

static int spilink_post_load(void *opaque, int version_id)
{
    g_byte_array_set_size(spilink.rx, 0);
    g_byte_array_append(spilink.rx, spilink.mig_rx, spilink.mig_rx_len);
    g_array_set_size(spilink.rx_hash, 0);
    g_hash_table_remove_all(spilink.rx_count);
    for (uint32_t i = 0; i < spilink.mig_hash_len; i++) {
        g_array_append_val(spilink.rx_hash, spilink.mig_hash[i]);
        spilink_count_add(spilink.mig_hash[i], 1);
    }
    g_free(spilink.mig_rx);
    g_free(spilink.mig_hash);
    spilink.mig_rx = NULL;
    spilink.mig_hash = NULL;
    return 0;
}

static const VMStateDescription vmstate_spilink = {
    .name = "sh7269-spilink",
    .version_id = 1,
    .minimum_version_id = 1,
    .pre_save = spilink_pre_save,
    .post_save = spilink_post_save,
    .post_load = spilink_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32(mig_rx_len, SpiLink),
        VMSTATE_UINT32(mig_hash_len, SpiLink),
        VMSTATE_VBUFFER_ALLOC_UINT32(mig_rx, SpiLink, 0, NULL, mig_rx_len),
        VMSTATE_VARRAY_UINT32_ALLOC(mig_hash, SpiLink, mig_hash_len, 0,
                                    vmstate_info_uint32, uint32_t),
        VMSTATE_UINT8_ARRAY(last_hb, SpiLink, 4096),
        VMSTATE_BOOL(have_hb, SpiLink),
        VMSTATE_END_OF_LIST()
    }
};

void spilink_init(void)
{
    Chardev *c = qemu_chr_find("spilink");

    if (!c) {
        c = cdj_link_ring_chardev("spilink");
    }
    spilink.rx = g_byte_array_new();
    spilink.rx_hash = g_array_new(FALSE, FALSE, sizeof(uint32_t));
    spilink.rx_count = g_hash_table_new(g_direct_hash, g_direct_equal);
    vmstate_register_any(NULL, &vmstate_spilink, &spilink);
    if (!c) {
#ifdef __EMSCRIPTEN__
        spilink.present = true;
        info_report("sh7269gui: SPI link fed by the page's recording");
#endif
        return;
    }
    qemu_chr_fe_init(&spilink.chr, c, &error_abort);
    qemu_chr_fe_set_handlers(&spilink.chr, spilink_can_receive,
                             spilink_receive, NULL, NULL, NULL, NULL, true);
    spilink.present = true;
    info_report("sh7269gui: SPI link to MAIN attached on chardev 'spilink'");
}
