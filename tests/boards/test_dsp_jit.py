# SPDX-License-Identifier: GPL-2.0-or-later
"""The DSP56300 JIT (hw/dj/dsp56300/dsp56300_jit_x64.h) against the interpreter.

One harness binary runs the same work twice, once with CDJ_DSP_NOJIT=1, and
prints a digest of the DSP after every step: the core registers, P, X and Y
memory (the low 4K words each step, all of it every 64th step and at the
end), both I/O spaces, the run state and every audio frame the ESAI sent. The two runs have to agree step for step, so the JIT may change how
fast the DSP runs and nothing else.

Two workloads:

  random   programs of random words over random registers and address
           modifiers; they reach every instruction kind, branches, DO and REP
           loops, modulo addressing and P-memory writes (the JIT's
           invalidation) without firmware.
  idle     the pass counter loop the CDJ-850's and CDJ-350's DSP program idles
           in (the three instructions at P:$0C4C..$0C4E of their program, here
           at P:$4C), clocked slot by slot with their idle skip and slot
           budget, with the loop broken from outside now and then and P memory
           written elsewhere. Needs no firmware.
  cdj400   the CDJ-400's own DSP program, booted over SHI from the four
           segments in your firmware's MAIN image (extract/cdj400/), then
           idle, PLAY with a tone into ESAI RX, pause, an effect and play
           again, slot by slot as the board clocks it. Skipped without the
           firmware.
"""
import os
import platform
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "hw/dj/dsp56300/dsp56300_core.c"
SOURCE = ROOT / "hw/dj/dsp56300/dsp56300.c"
CDJ400_MAIN = ROOT / "extract/cdj400/main_unpacked.bin"
CDJ400_MAIN_BASE = 0x31000000
# The four SHI boot segments in the CDJ-400 v1.33 MAIN image, as
# dsp_boot_download (0x3108bdb0) streams them: count, address, words.
CDJ400_SEGMENTS = ((0x3108DC88, 33), (0x3108DCAC, 270), (0x3108DDBC, 2694), (0x3108E844, 11145))

pytestmark = pytest.mark.skipif(
    platform.machine() not in ("x86_64", "AMD64"),
    reason="the JIT is built for x86-64 hosts")

COMMON = r"""
#ifndef CDJ_DSP_TEST_STUBS_H
#define CDJ_DSP_TEST_STUBS_H
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <inttypes.h>
#include <assert.h>
typedef struct MemoryRegion MemoryRegion;
typedef struct SuperHCPU SuperHCPU;
typedef struct QEMUTimer { int unused; } QEMUTimer;
#define QEMU_CLOCK_VIRTUAL 0
#define g_new0(t, n) ((t *)calloc(n, sizeof(t)))
#define info_report(...) ((void)0)
#define qatomic_set(p, v) (*(p) = (v))
#define qatomic_read(p) (*(p))
static int64_t qemu_clock_get_ns(int c) { return 0; }
static QEMUTimer *timer_new_ns(int c, void (*cb)(void *), void *o) { return NULL; }
static void timer_mod(QEMUTimer *t, int64_t ns) {}
#endif
"""
AUDIO = r"""
typedef struct CdjHostAudio { int unused; } CdjHostAudio;
typedef struct CdjHostAudioCfg { const char *env, *voice, *label, *source; unsigned rate; } CdjHostAudioCfg;
static uint64_t audio_hash = 1469598103934665603ull;
static unsigned audio_frames;
static CdjHostAudio *cdj_host_audio_open(const CdjHostAudioCfg *cfg) { return NULL; }
static void cdj_host_audio_put(CdjHostAudio *a, int16_t l, int16_t r)
{
    uint32_t v = ((uint32_t)(uint16_t)l << 16) | (uint16_t)r;
    for (int i = 0; i < 4; i++) { audio_hash = (audio_hash ^ ((v >> (8 * i)) & 0xff)) * 1099511628211ull; }
    audio_frames++;
}
"""
HARNESS = r"""
#include "DSP_CORE"
#include "DSP_SOURCE"

static uint64_t fnv(uint64_t h, const void *p, size_t n)
{
    const uint8_t *b = p;
    for (size_t i = 0; i < n; i++) { h = (h ^ b[i]) * 1099511628211ull; }
    return h;
}

/* FNV over 32-bit words, for the memories. */
static uint64_t fnv32(uint64_t h, const uint32_t *w, size_t n)
{
    for (size_t i = 0; i < n; i++) { h = (h ^ w[i]) * 1099511628211ull; }
    return h;
}

/* Everything the program can see or leave behind. Hashing all of P, X and Y
 * (1.3 MB) after every step is most of the run time, so a step hashes the
 * first 4K words of each memory, where the programs here work, and every
 * 64th step and the last one hash all of it. */
static uint64_t digest_n(const Dsp56300 *d, size_t pn, size_t dn)
{
    uint64_t h = 1469598103934665603ull;
    h = fnv(h, &d->a, offsetof(Dsp56300, halted) - offsetof(Dsp56300, a));
    uint8_t run[4] = { d->halted, d->wait_mode, d->stop_mode, (uint8_t)d->boot_state };
    h = fnv(h, run, sizeof(run));
    h = fnv32(h, d->p, pn);
    h = fnv32(h, d->x, dn);
    h = fnv32(h, d->y, dn);
    h = fnv(h, d->x_io, sizeof(d->x_io));
    h = fnv(h, d->y_io, sizeof(d->y_io));
    h = fnv(h, &d->esai_tx_words, sizeof(d->esai_tx_words));
    h = fnv(h, &audio_hash, sizeof(audio_hash));
    return h;
}

static uint64_t digest(const Dsp56300 *d, bool full)
{
    return full ? digest_n(d, DSP_PRAM_SIZE, DSP_DRAM_SIZE) : digest_n(d, 0x1000, 0x1000);
}

static uint64_t rng = 0x9E3779B97F4A7C15ull;
static uint32_t next_rand(void)
{
    rng ^= rng << 13; rng ^= rng >> 7; rng ^= rng << 17;
    return (uint32_t)(rng >> 16);
}

/* Host code the JIT made, on stderr at the end: none means the JIT run was
 * the interpreter again. */
static size_t jit_bytes;
static void done(Dsp56300 *d)
{
    jit_bytes += d->jit.used - d->jit.preamble_used;
    free(d);
}

static bool play_held, dreq;
static bool h_play(void *o) { return play_held; }
static void h_set_dreq(void *o, bool level) { dreq = level; }
static bool h_get_dreq(void *o) { return dreq; }

static Dsp56300 *fresh(void)
{
    Dsp56300 *d = calloc(1, sizeof(*d));
    for (int i = 0; i < 8; i++) { d->m[i] = DSP_MASK24; }
    d->sr = 0x0300u;
    d->omr = 0x05u;
    d->pc = DSP_BOOT_ROM;
    d->halted = true;
    d->boot_state = BOOT_COUNT;
    dsp = d;
    return d;
}

/* random <seed> <programs> <steps>: random words in P:0..255 with a JMP
 * back to 0, random registers and modifiers, run in steps of 1..96. */
static int run_random(uint64_t seed, unsigned programs, unsigned steps)
{
    rng ^= seed * 0x2545F4914F6CDD1Dull;
    for (unsigned prog = 0; prog < programs; prog++) {
        Dsp56300 *d = fresh();
        d->boot_state = BOOT_RUN;
        d->halted = false;
        d->sr = next_rand() & 0x00C0FFu & ~0x300u;   /* interrupts masked or not, no LF */
        for (unsigned i = 0; i < 256; i++) { mem_write_p(d, i, next_rand() & DSP_MASK24); }
        mem_write_p(d, 256, 0x0C0000);                  /* JMP 0 */
        for (unsigned i = 0; i < 8; i++) {
            d->r[i] = next_rand() & 0xFFFF;
            d->n[i] = next_rand() & 0x1F;
            unsigned kind = next_rand() % 4;
            d->m[i] = kind == 0 ? 0 : kind == 1 ? (next_rand() & 0x3F) : DSP_MASK24;
        }
        d->a = ((uint64_t)next_rand() << 24 | next_rand()) & 0xFFFFFFFFFFFFFFull;
        d->b = ((uint64_t)next_rand() << 24 | next_rand()) & 0xFFFFFFFFFFFFFFull;
        d->x0 = next_rand() & DSP_MASK24; d->x1 = next_rand() & DSP_MASK24;
        d->y0 = next_rand() & DSP_MASK24; d->y1 = next_rand() & DSP_MASK24;
        for (unsigned i = 0; i < 1024; i++) {
            d->x[i] = next_rand() & DSP_MASK24;
            d->y[i] = next_rand() & DSP_MASK24;
        }
        d->pc = 0;
        for (unsigned s = 0; s < steps; s++) {
            dsp_run_cycles(d, 1 + next_rand() % 96);
            bool last = s + 1 == steps || d->halted || d->stop_mode || d->wait_mode;
            printf("%u %u %016" PRIx64 "\n", prog, s, digest(d, last || s % 64 == 63));
            if (last) { break; }
        }
        done(d);
    }
    return 0;
}

/* idle <seed> <slots>: the CDJ-850's idle loop (add x1,a / nop / move
 * a1,x:<$2c / jmp) with its default idle PC and slot budget, one ESAI slot
 * at a time. */
static int run_idle(uint64_t seed, unsigned slots)
{
    rng ^= seed * 0x2545F4914F6CDD1Dull;
    Dsp56300 *d = fresh();
    d->boot_state = BOOT_RUN;
    d->halted = false;
    d->ops.set_dspdreq = h_set_dreq;
    d->ops.get_dspdreq = h_get_dreq;
    d->slot_budget = 1024;
    d->idle_pc = 0x4d;
    d->audio_sink = (CdjHostAudio *)1;
    mem_write_p(d, 0x4c, 0x200060);                 /* add x1,a */
    mem_write_p(d, 0x4d, 0x000000);                 /* nop: the idle PC */
    mem_write_p(d, 0x4e, 0x542C00);                 /* move a1,x:<$2c */
    mem_write_p(d, 0x4f, 0x0C004C);                 /* jmp $4c */
    d->x1 = 0x000100 + (next_rand() & 0xFF);
    d->a = (uint64_t)0x800000 << 24;
    d->pc = 0x4c;
    for (unsigned slot = 0; slot < slots; slot++) {
        if (slot % 500 == 250) { d->r[3] = next_rand() & 0xFFFF; }          /* something other than the pass count changes */
        if (slot % 700 == 350) { mem_write_p(d, 0x60 + slot % 8, next_rand() & DSP_MASK24); }  /* P memory written, not under the loop */
        while (d->ssi_rx[0].count < 8) {
            dsp56300_esai_rx_push_pair(true, next_rand() & DSP_MASK24, true, next_rand() & DSP_MASK24);
        }
        dsp_run_slot(d);
        printf("slot %u %016" PRIx64 "\n", slot, digest(d, slot % 64 == 63));
    }
    printf("end %016" PRIx64 "\n", digest(d, true));
    done(d);
    return 0;
}

static void shi_frame(uint32_t w0, uint32_t w1)
{
    uint8_t b[6] = { w0 >> 16, w0 >> 8, w0, w1 >> 16, w1 >> 8, w1 };
    for (int i = 0; i < 6; i++) { dsp56300_shi_tx(b[i]); }
}

/* cdj400 <main_unpacked.bin> <base> <off:len>...: boot the four segments,
 * then clock slots through idle, play with a tone, pause, an effect, play. */
static int run_cdj400(const char *path, unsigned long base, int nseg, char **segs)
{
    FILE *f = fopen(path, "rb");
    if (!f) { return 2; }
    static uint8_t img[0x200000];
    size_t n = fread(img, 1, sizeof(img), f);
    fclose(f);

    Dsp56300 *d = fresh();
    d->ops.esai1_rx0_valid = true;
    d->ops.is_play_held = h_play;
    d->ops.set_dspdreq = h_set_dreq;
    d->ops.get_dspdreq = h_get_dreq;
    d->slot_budget = 384;
    d->idle_pc = 0x0c0d;
    d->audio_sink = (CdjHostAudio *)1;

    unsigned step = 0;
    for (int i = 0; i < nseg; i++) {
        unsigned long at = strtoul(segs[i], NULL, 0) - base;
        unsigned long len = strtoul(strchr(segs[i], ':') + 1, NULL, 0);
        if (at + len > n) { return 3; }
        for (unsigned long k = 0; k < len; k++) {
            dsp56300_shi_tx(img[at + k]);
            if (k % 3 == 2) { printf("boot %u %016" PRIx64 "\n", step, digest(d, step % 64 == 63)); step++; }
        }
    }
    printf("booted segs=%u pc=%06x\n", d->boot_segs, d->pc);

    /* phase: slots, play, speed word, effect word */
    static const struct { unsigned slots; bool play; uint32_t cmd, arg; } phases[] = {
        { 400, false, 0xC20000, 0x000000 },
        { 20000, true, 0xC28000, 0x080000 },
        { 3000, true, 0xC28000, 0x000000 },
        { 3000, true, 0xF20140, 0x080000 },
        { 6000, true, 0xC28000, 0x080000 },
    };
    unsigned slot = 0;
    for (unsigned ph = 0; ph < sizeof(phases) / sizeof(phases[0]); ph++) {
        play_held = phases[ph].play;
        for (unsigned s = 0; s < phases[ph].slots; s++, slot++) {
            if (s % 128 == 0) { shi_frame(phases[ph].cmd, phases[ph].arg); }
            while (d->ssi_rx[0].count < 8) {
                static uint32_t t;
                int32_t v = (int32_t)((t * 2654435761u) >> 8) - 0x800000;  /* varying input */
                t++;
                dsp56300_esai_rx_push_pair(true, (uint32_t)(v / 4) & DSP_MASK24,
                                           true, (uint32_t)(-v / 4) & DSP_MASK24);
            }
            dsp_run_slot(d);
            printf("slot %u %016" PRIx64 "\n", slot, digest(d, slot % 64 == 63));
        }
    }
    printf("end %016" PRIx64 "\n", digest(d, true));
    printf("frames %u tx %" PRIu64 "\n", audio_frames, d->esai_tx_words);
    done(d);
    return 0;
}

static int run(int argc, char **argv)
{
    if (argc >= 5 && !strcmp(argv[1], "random")) {
        return run_random(strtoull(argv[2], NULL, 0), atoi(argv[3]), atoi(argv[4]));
    }
    if (argc >= 4 && !strcmp(argv[1], "idle")) {
        return run_idle(strtoull(argv[2], NULL, 0), atoi(argv[3]));
    }
    if (argc >= 4 && !strcmp(argv[1], "cdj400")) {
        return run_cdj400(argv[2], strtoul(argv[3], NULL, 0), argc - 4, argv + 4);
    }
    return 1;
}

int main(int argc, char **argv)
{
    int rc = run(argc, argv);
    fprintf(stderr, "%zu\n", jit_bytes);
    return rc;
}
"""


@pytest.fixture(scope="module")
def harness(tmp_path_factory):
    cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not cc:
        pytest.skip("no C compiler")
    tmp = tmp_path_factory.mktemp("dsp-jit")
    (tmp / "cdj_common.h").write_text(COMMON)
    (tmp / "cdj_host_audio.h").write_text(AUDIO)
    (tmp / "qemu").mkdir()
    (tmp / "qemu/timer.h").write_text("")
    (tmp / "harness.c").write_text(HARNESS.replace("DSP_CORE", CORE.as_posix()).replace("DSP_SOURCE", SOURCE.as_posix()))
    exe = tmp / "dsp-jit-test"
    subprocess.run([cc, "-std=gnu11", "-O2", "-DDSP_TEST_COMMON", "-I", str(tmp), "-I", str(CORE.parent),
                    str(tmp / "harness.c"), "-o", str(exe)], check=True, capture_output=True, text=True)
    return exe


def _both(exe, args, timeout):
    """(interpreter, JIT) output lines for the same run."""
    runs = []
    for nojit in ("1", "0"):
        env = dict(os.environ, CDJ_DSP_NOJIT=nojit)
        r = subprocess.run([str(exe)] + args, capture_output=True, text=True, timeout=timeout, env=env)
        assert r.returncode == 0, r.stderr
        assert (int(r.stderr) > 0) == (nojit == "0"), "the JIT compiled %s bytes" % r.stderr.strip()
        runs.append(r.stdout.splitlines())
    return runs


def _first_difference(interp, jit):
    for i, (a, b) in enumerate(zip(interp, jit)):
        if a != b:
            return "step %d: interpreter %s, JIT %s" % (i, a, b)
    if len(interp) != len(jit):
        return "the interpreter ran %d steps, the JIT %d" % (len(interp), len(jit))
    return None


@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_the_jit_runs_random_programs_like_the_interpreter(harness, seed):
    interp, jit = _both(harness, ["random", str(seed), "40", "400"], timeout=120)
    assert len(interp) > 1000
    assert _first_difference(interp, jit) is None


@pytest.mark.parametrize("seed", [1, 2])
def test_the_jit_runs_the_cdj850_idle_loop_like_the_interpreter(harness, seed):
    interp, jit = _both(harness, ["idle", str(seed), "3000"], timeout=120)
    assert interp[-1].startswith("end")
    assert len(interp) > 3000
    assert _first_difference(interp, jit) is None


def test_the_jit_runs_the_cdj400_dsp_program_like_the_interpreter(harness):
    if not CDJ400_MAIN.is_file():
        pytest.skip("the CDJ-400 firmware is not installed (scripts/firmware/prepare_firmware.sh --model cdj400)")
    segs = ["0x%x:%d" % s for s in CDJ400_SEGMENTS]
    interp, jit = _both(harness, ["cdj400", str(CDJ400_MAIN), hex(CDJ400_MAIN_BASE)] + segs, timeout=600)
    assert any(line.startswith("booted segs=4") for line in interp), interp[-3:]
    frames = int(interp[-1].split()[1])
    assert frames > 10000, interp[-1]       # it played: the tone went through the ESAI
    assert _first_difference(interp, jit) is None
