/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The display board's debug pokes and peeks, and the firmware patches it
 * finds by signature. */
#include "sh7269gui.h"


/*
 * CDJ_GUI_MPOKE="<addr>:<val>[:<size>],...": hold GUI RAM words at the given
 * values, rewritten every 2 ms (size 1, 2 or 4, default 4). Debug aid.
 */
#define GUI_MPOKE_MAX 8

static struct { uint32_t addr, val; unsigned size; } gui_mpoke[GUI_MPOKE_MAX];
static unsigned gui_mpoke_n;
static QEMUTimer *gui_mpoke_timer;
static uint64_t gui_mpoke_writes;

static void gui_peek_report(void);

static void gui_mpoke_tick(void *opaque)
{
    unsigned i;

    for (i = 0; i < gui_mpoke_n; i++) {
        /* The guest is big-endian. */
        uint8_t b[4];
        unsigned k;
        uint32_t v = gui_mpoke[i].val;

        for (k = 0; k < gui_mpoke[i].size; k++) {
            b[k] = (v >> (8 * (gui_mpoke[i].size - 1 - k))) & 0xFF;
        }
        physical_memory_write(gui_mpoke[i].addr, b, gui_mpoke[i].size);
        gui_mpoke_writes++;
    }
    gui_peek_report();
    timer_mod(gui_mpoke_timer,
              qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 2 * 1000000);
}

/*
 * CDJ_GUI_PEEK=<addr>[:<words>][,<addr>[:<words>]...]: log GUI RAM words
 * (big-endian, up to 8 per entry) whenever they change, sampled on the
 * CDJ_GUI_MPOKE timer.
 */
#define GUI_PEEK_MAX 8

static struct { uint32_t addr, words, last[8]; bool seen; } gui_peek[GUI_PEEK_MAX];
static unsigned gui_peek_n;

static void gui_peek_report(void)
{
    unsigned i, k;

    for (i = 0; i < gui_peek_n; i++) {
        uint32_t v[8];
        bool diff = !gui_peek[i].seen;

        for (k = 0; k < gui_peek[i].words; k++) {
            uint8_t b[4];

            physical_memory_read(gui_peek[i].addr + 4 * k, b, 4);
            v[k] = ((uint32_t)b[0] << 24) | ((uint32_t)b[1] << 16)
                 | ((uint32_t)b[2] << 8) | (uint32_t)b[3];
            if (v[k] != gui_peek[i].last[k]) {
                diff = true;
            }
        }
        if (!diff) {
            continue;
        }
        gui_peek[i].seen = true;
        for (k = 0; k < gui_peek[i].words; k++) {
            gui_peek[i].last[k] = v[k];
            info_report("gui peek: *0x%08x = 0x%08x (%d) at %" PRId64 " ms",
                        gui_peek[i].addr + 4 * k, v[k], (int32_t)v[k],
                        qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL));
        }
    }
}

static void gui_peek_init(void)
{
    const char *e = getenv("CDJ_GUI_PEEK");

    while (e && *e && gui_peek_n < GUI_PEEK_MAX) {
        const char *start = e;
        uint32_t a = strtoul(e, (char **)&e, 0);
        uint32_t n = 1;

        if (*e == ':') {
            n = strtoul(e + 1, (char **)&e, 0);
        }
        if (e == start) {
            break;
        }
        if (!n || n > 8) {
            n = 1;
        }
        gui_peek[gui_peek_n].addr = a;
        gui_peek[gui_peek_n].words = n;
        gui_peek_n++;
        info_report("gui peek: watching 0x%08x .. 0x%08x for CHANGES",
                    a, a + 4 * n - 4);
        e += *e == ',';
    }
}

void gui_mpoke_init(void)
{
    const char *e = getenv("CDJ_GUI_MPOKE");

    while (e && *e && gui_mpoke_n < GUI_MPOKE_MAX) {
        const char *start = e;
        uint32_t a = strtoul(e, (char **)&e, 0);
        uint32_t v = 0;
        unsigned sz = 4;

        if (*e == ':') {
            v = strtoul(e + 1, (char **)&e, 0);
        }
        if (*e == ':') {
            sz = strtoul(e + 1, (char **)&e, 0);
        }
        if (e == start) {           /* unparsable */
            break;
        }
        if (sz != 1 && sz != 2 && sz != 4) {
            sz = 4;
        }
        gui_mpoke[gui_mpoke_n].addr = a;
        gui_mpoke[gui_mpoke_n].val = v;
        gui_mpoke[gui_mpoke_n].size = sz;
        gui_mpoke_n++;
        e += *e == ',';
    }
    gui_peek_init();
    /* The timer also drives CDJ_GUI_PEEK. */
    if (!gui_mpoke_n && !gui_peek_n) {
        return;
    }
    {
        unsigned i;

        for (i = 0; i < gui_mpoke_n; i++) {
            info_report("gui mpoke: holding *0x%08x = 0x%x (%u bytes, "
                        "big-endian) -- EXPERIMENT, not a fix",
                        gui_mpoke[i].addr, gui_mpoke[i].val,
                        gui_mpoke[i].size);
        }
    }
    gui_mpoke_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, gui_mpoke_tick, NULL);
    timer_mod(gui_mpoke_timer,
              qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 2 * 1000000);
}

/*
 * Firmware patches find their instruction by a signature: the halfwords of
 * the instruction and its neighbours, searched in the code the load table put
 * in memory. A patch is made only when the signature occurs exactly once, so
 * another firmware build is left alone rather than patched in the wrong place.
 */
typedef struct GuiCodeSig {
    const char *what;
    uint16_t op[8];
    unsigned n;         /* halfwords in op */
    unsigned at;        /* index of the instruction to patch */
} GuiCodeSig;

/* The address of sig->op[at], or 0 (with a warning) unless found exactly once. */
static uint32_t gui_find_code(const GuiCodeSig *sig)
{
    uint32_t found = 0;
    unsigned hits = 0, c;

    for (c = 0; c < gui_code_n; c++) {
        g_autofree uint8_t *buf = g_malloc(gui_code[c].size);
        uint32_t off, k;

        physical_memory_read(gui_code[c].dest, buf, gui_code[c].size);
        for (off = 0; off + sig->n * 2 <= gui_code[c].size; off += 2) {
            for (k = 0; k < sig->n; k++) {
                if (lduw_be_p(buf + off + k * 2) != sig->op[k]) {
                    break;
                }
            }
            if (k == sig->n) {
                found = gui_code[c].dest + off + sig->at * 2;
                hits++;
            }
        }
    }
    if (hits != 1) {
        warn_report("sh7269gui: %s: signature found %u times -- not patched",
                    sig->what, hits);
        return 0;
    }
    return found;
}

/* Replace the instruction at pc, whose destination register is kept. */
static void gui_patch_mov_imm(uint32_t pc, uint8_t imm)
{
    uint8_t b[2];

    physical_memory_read(pc, b, 2);
    b[0] = 0xE0 | (b[0] & 0x0F);                    /* mov #imm,rN */
    b[1] = imm;
    physical_memory_write(pc, b, 2);
}

/*
 * CDJ_GUI_CLOCK_DT=<ms>: how often the deck screen's REMAIN/elapsed clock is
 * repainted (default 0: the firmware's own pace).
 *
 * The UI task times each frame's drawing, excluding its 15 ms sleep, and
 * stores that dt. Two pacers add dt to an accumulator and act only once the
 * sum passes 42 ms:
 *   - while a track plays, the layer upload posts the deck-screen redraw
 *     message 0x16 that way;
 *   - otherwise the clock widget repaints the time that way.
 * On the real board a frame's drawing is slow enough for that to be every
 * frame or two. The emulated board draws in a few ms, so the clock was
 * repainted about three times a second while the waveform ran at ~45.
 *
 * With the knob both pacers add a fixed <ms> per frame instead: their dt
 * load becomes `mov #<ms>,rN`. 22 repaints every second frame, 43 every
 * frame. The frame-budget readers of dt keep the measured value.
 */
static const GuiCodeSig gui_clock_sigs[] = {
    /* the play pacer's dt load (v1.81: 0x1C002D84):
     * mov.l @r11,r13; mov #42,r14; mov.l @r5,r12; add r13,r12 */
    { "CDJ_GUI_CLOCK_DT play pacer", { 0x6DB2, 0xEE2A, 0x6C52, 0x3CDC }, 4, 0 },
    /* the clock widget's dt load (v1.81: 0x1C0084C6):
     * mov.l @r1,r2; mov #42,r12; mov.l @r4,r7; add r7,r2; cmp/hi r12,r2 */
    { "CDJ_GUI_CLOCK_DT widget pacer",
      { 0x6212, 0xEC2A, 0x6742, 0x327C, 0x32C6 }, 5, 2 },
};

void gui_clock_dt_init(void)
{
    const char *e = getenv("CDJ_GUI_CLOCK_DT");
    long ms = e ? strtol(e, NULL, 0) : 0;
    unsigned i;

    if (ms <= 0) {
        return;
    }
    ms = MIN(ms, 127);                          /* mov #imm is signed 8-bit */
    for (i = 0; i < ARRAY_SIZE(gui_clock_sigs); i++) {
        uint32_t pc = gui_find_code(&gui_clock_sigs[i]);

        if (pc) {
            gui_patch_mov_imm(pc, ms);
            info_report("sh7269gui: clock pacer at 0x%08x counts %ld ms per "
                        "frame (CDJ_GUI_CLOCK_DT)", pc, ms);
        }
    }
}

/*
 * CDJ_GUI_FRAME_MS=<ms>: the display firmware's shortest frame, 1-14 ms
 * (default 0: the firmware's own 15).
 *
 * The UI task draws a frame and, when that took dt < 15 ms, sleeps 15 - dt
 * ticks, then one more: a `mov #15,r9` before its loop is the compare and a
 * `mov #15,r4` after it the sleep. Both become <ms>. Zoomed fully in, the
 * centre waveform scrolls ~146 px/s but changed only ~33 times a second; at
 * 6 it changes ~73 times a second, for ~20 % of a core more. At the default
 * zoom it scrolls ~35 px/s, so there is little to gain (32 -> 36).
 * r9 is loaded once, before the loop, so this is patched only here, before
 * the CPU runs, and only when both are found: a compare and a sleep that
 * disagree would sleep ms - dt < 0 ticks.
 *
 * Animations step once per frame, so they would speed up too. The BROWSE
 * list's long-title marquee moves its text 3 px a frame; with this knob it
 * moves 3 px per native frame of time instead, through CDJ_TIMED_ADD in
 * target/sh4.
 */
static const GuiCodeSig gui_frame_sigs[] = {
    /* the compare's limit (v1.81: 0x1C00148C):
     * mov.l r8,@r1; mov #15,r9; mov.l r14,@r2 */
    { "CDJ_GUI_FRAME_MS compare", { 0x2182, 0xE90F, 0x22E2 }, 3, 1 },
    /* the sleep (v1.81: 0x1C0014C8): cmp/hs r9,r6; bt/s; mov.l r6,@r5;
     * mov #15,r4; jsr @r13; sub r6,r4; mov #1,r4 */
    { "CDJ_GUI_FRAME_MS sleep",
      { 0x3692, 0x8D03, 0x2562, 0xE40F, 0x4D0B, 0x3468, 0xE401 }, 7, 3 },
};

/* the marquee step (v1.81: 0x0E51FF6E), the offset at widget+0x50:
 * mov #0x50,r0; mov #0,r2; mov.l @(r0,r14),r1; add #-3,r1; mov.l r1,@(r0,r14) */
static const GuiCodeSig gui_marquee_sig = {
    "CDJ_GUI_FRAME_MS marquee", { 0xE050, 0xE200, 0x01EE, 0x71FD, 0x0E16 }, 5, 3
};

/* With the firmware's floor the marquee moved 77-82 px/s (3 px a frame),
 * so an emulated UI frame is ~38 ms apart. */
#define GUI_NATIVE_FRAME_MS 38

void gui_frame_ms_init(void)
{
    const char *e = getenv("CDJ_GUI_FRAME_MS");
    long ms = e ? strtol(e, NULL, 0) : 0;
    uint32_t pc[ARRAY_SIZE(gui_frame_sigs)], marquee;
    unsigned i;

    if (ms <= 0 || ms >= 15) {
        return;
    }
    for (i = 0; i < ARRAY_SIZE(gui_frame_sigs); i++) {
        pc[i] = gui_find_code(&gui_frame_sigs[i]);
        if (!pc[i]) {
            return;
        }
    }
    for (i = 0; i < ARRAY_SIZE(gui_frame_sigs); i++) {
        gui_patch_mov_imm(pc[i], ms);
    }
    info_report("sh7269gui: UI frames at least %ld ms apart instead of 15 "
                "(CDJ_GUI_FRAME_MS, 0x%08x/0x%08x)", ms, pc[0], pc[1]);
    marquee = gui_find_code(&gui_marquee_sig);
    if (marquee && !getenv("CDJ_TIMED_ADD")) {
        g_autofree char *spec = g_strdup_printf("0x%08x:%u", marquee,
                                                GUI_NATIVE_FRAME_MS);

        g_setenv("CDJ_TIMED_ADD", spec, true);
    }
}
