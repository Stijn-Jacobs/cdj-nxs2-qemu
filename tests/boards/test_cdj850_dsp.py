# SPDX-License-Identifier: GPL-2.0-or-later
"""Execute the real DSP interpreter (hw/dj/dsp56300/, shared by the CDJ-850 and
the CDJ-400) with synthetic instructions and stub I/O."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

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
static unsigned audio_frames;
static CdjHostAudio *cdj_host_audio_open(const CdjHostAudioCfg *cfg) { return NULL; }
static void cdj_host_audio_put(CdjHostAudio *a, int16_t l, int16_t r) { audio_frames++; }
"""
HARNESS = r"""
#include "DSP_CORE"
#include "DSP_SOURCE"
static Dsp56300 *fresh(void)
{
    Dsp56300 *d = calloc(1, sizeof(*d));
    for (int i = 0; i < 8; i++) { d->m[i] = DSP_MASK24; }
    dsp = d;
    d->boot_state = BOOT_RUN;
    return d;
}

int main(int argc, char **argv)
{
    Dsp56300 *d = fresh();
    /* MOVEP reads HRX rather than R4, and writes HTX rather than a control register. */
    d->r[4] = 0x123;
    fifo_push(&d->shi_rx, 0xc28000);
    d->p[0] = 0x044494;
    step_one(d);
    assert(d->x0 == 0xc28000 && !d->shi_rx.count);
    d->p[1] = 0x04c493;
    step_one(d);
    assert(dsp56300_shi_rx() == 0xc2);
    assert(dsp56300_shi_rx() == 0x80);
    assert(dsp56300_shi_rx() == 0x00);
    assert(io_read_x(d, 0xffff91) & (1u << 15));
    assert(!(io_read_x(d, 0xffff91) & (1u << 19)));
    /* MOVEC transfers in both directions, including control-to-control. */
    d->p[2] = 0x0461a0; /* M0 -> M1 */
    step_one(d);
    assert(d->m[1] == DSP_MASK24);
    d->r[0] = 0x42;
    d->p[3] = 0x04d0a0; /* R0 -> M0 */
    step_one(d);
    assert(d->m[0] == 0x42);
    /* ESAI control mapping and documented status bit positions. */
    io_write_x(d, 0xffffb5, 0x400001);
    assert(d->x_io[XIO_ESAI_TCR] == 0x400001);
    io_write_x(d, 0xffffb7, 3);
    assert(d->x_io[XIO_ESAI_RCR] == 3);
    assert(io_read_x(d, 0xffffb3) & (1u << 15));
    assert(!(io_read_x(d, 0xffffb3) & (1u << 14)));
    /* A vector JSR stacks the interrupted PC exactly once. */
    d->pc = 0x100;
    d->p[0x38] = 0x0bf080;
    d->p[0x39] = 0x200;
    d->p[0x200] = 0x000004; /* RTI */
    d->p[0x100] = 0x0c0100; /* park */
    d->sr = SR_LF | SR_S0;
    dsp_fire_irq(d, 0x38);
    assert(d->pc == 0x100 && d->sp == 0 && d->sr == (SR_LF | SR_S0));
    free(d);
    d = fresh();
    /* Short fractional immediates differ from integer register portions. */
    d->p[0] = 0x248000; /* #$80 -> X0 */
    d->p[1] = 0x2c0400; /* #4 -> A1 */
    step_one(d); step_one(d);
    assert(d->x0 == 0x800000 && d->a == 0x4000000);
    d->p[2] = 0x020040; /* TCC X0,A */
    d->sr &= ~SR_C;
    step_one(d);
    assert(d->a == pack_acc24(0x800000));
    /* Signed short branch bits are split; $57 encodes +$37. */
    d->pc = 0x100;
    d->sr = SR_N;
    d->p[0x100] = 0x059457;
    step_one(d);
    assert(d->pc == 0x137);
    /* A peripheral bit branch preserves the incoming carry. */
    d->pc = 0;
    d->sr = SR_C;
    d->p[0] = 0x019191; d->p[1] = 4;
    step_one(d);
    assert(d->pc == 4 && (d->sr & SR_C));
    /* Main's PLAY GPIO (PF16 = PFDRH bit 0) is wired to DSP PF10. */
    assert(!(io_read_y(d, 0xfffff5) & 0x400));
    dsp56300_set_pf(1, 0);
    assert(io_read_y(d, 0xfffff5) & 0x400);
    /* A dual write takes ALU source values before the arithmetic operation. */
    d->r[0] = 100; d->r[4] = 200; d->x0 = 0x123; d->y0 = 0x456;
    d->pc = 0; d->p[0] = 0xb01813;
    step_one(d);
    assert(d->x[100] == 0x123 && d->y[200] == 0x456);
    assert(d->r[0] == 101 && d->r[4] == 201);
    /* Seven-bit displacement addressing is linear and leaves Rn unchanged. */
    d->r[1] = 100; d->b = pack_acc24(0x123456);
    d->pc = 0; d->p[0] = 0x03f9ef;
    step_one(d);
    assert(d->y[99] == 0x123456 && d->r[1] == 100);
    /* Arithmetic shifts independently select source and destination. */
    d->b = pack_acc24(8); d->a = 0;
    d->pc = 0; d->p[0] = 0x0c1c82;
    step_one(d);
    assert(d->a == pack_acc24(4) && d->b == pack_acc24(8));
    /* REP #0 performs 65536 iterations without recursive execution. */
    d->pc = 0; d->p[0] = 0x0600a0; d->p[1] = 0x000008;
    d->a = 0; d->lc = 77;
    step_one(d);
    for (unsigned i = 0; i < 65536; i++) { step_one(d); }
    assert(d->a == 65536 && d->pc == 2 && d->lc == 77);
    /* DO ends on the last word, even when it is an extension word. */
    d->pc = 0; d->p[0] = 0x060280; d->p[1] = 3;
    d->p[2] = 0x44f400; d->p[3] = 0x123456;
    d->sr = 0; d->la = 10; d->lc = 20;
    step_one(d); step_one(d); step_one(d);
    assert(d->pc == 4 && d->sp == 0 && d->la == 10 && d->lc == 20);
    /* No enabled IRQ, no firmware TX0 writes: host frame count remains zero. */
    d->audio_sink = (CdjHostAudio *)1;
    d->boot_state = BOOT_RUN;
    d->x_io[XIO_ESAI_TCR] = 1;
    d->pc = 0; d->p[0] = 0x0c0000;
    dsp_audio_tick(d);
    assert(audio_frames == 0);
    free(d);

    /* Opcodes below are taken from the CDJ-850 DSP application (segment 4). */
    d = fresh();
    /* Long-displacement MOVE (FM: 0000 101S 0111 0RRR 1WDD DDDD + disp):
     * P:045c 0x0b7197 = MOVE R7,Y:(R1+9) -- not JSCLR. */
    d->r[1] = 100; d->r[7] = 0xabcdef;
    d->pc = 0; d->p[0] = 0x0b7197; d->p[1] = 9;
    step_one(d);
    assert(d->y[109] == 0xabcdef && d->r[1] == 100 && d->pc == 2 && d->sp == 0);
    /* P:0dd2 0x0b72d4 = MOVE Y:(R2+2),R4 */
    d->r[2] = 50; d->y[52] = 0x000123;
    d->pc = 0; d->p[0] = 0x0b72d4; d->p[1] = 2;
    step_one(d);
    assert(d->r[4] == 0x000123 && d->r[2] == 50 && d->pc == 2);
    /* X space twin, negative displacement. */
    d->r[1] = 100; d->r[7] = 0x00beef;
    d->pc = 0; d->p[0] = 0x0a7197; d->p[1] = 0xfffffe;
    step_one(d);
    assert(d->x[98] == 0x00beef && d->pc == 2);

    /* Tcc: CCCC is bits 15:12, the address-only form is bit 11.
     * P:02d5 0x028060 = TCS X1,A */
    d->a = 0; d->x1 = 0x400000; d->sr = SR_C;
    d->pc = 0; d->p[0] = 0x028060;
    step_one(d);
    assert(d->a == pack_acc24(0x400000));
    d->a = 0; d->sr = 0;
    d->pc = 0; step_one(d);
    assert(d->a == 0);
    /* P:063d 0x022902 = TNE R1,R2 (address registers only) */
    d->a = pack_acc24(7); d->b = pack_acc24(9); d->r[1] = 0x55; d->r[2] = 0; d->sr = 0;
    d->pc = 0; d->p[0] = 0x022902;
    step_one(d);
    assert(d->r[2] == 0x55 && d->a == pack_acc24(7));
    /* 0x038742 = TCS X0,A R7,R2 (both transfers) */
    d->x0 = 0x123456; d->r[7] = 0x777; d->r[2] = 0; d->a = 0; d->sr = SR_C;
    d->pc = 0; d->p[0] = 0x038742;
    step_one(d);
    assert(d->a == pack_acc24(0x123456) && d->r[2] == 0x777);

    /* Bit operations with an <ea> (mid 0x40..0x7f is MMMRRR, not aa).
     * P:037d 0x0a6140 = BCLR #0,Y:(R1) */
    d->r[1] = 200; d->y[200] = 0xf; d->y[1] = 0xf;
    d->pc = 0; d->p[0] = 0x0a6140;
    step_one(d);
    assert(d->y[200] == 0xe && d->y[1] == 0xf && d->r[1] == 200 && (d->sr & SR_C));
    /* P:047f 0x0a5961 = BSET #1,Y:(R1)+ post-increments R1 */
    d->y[200] = 0;
    d->pc = 0; d->p[0] = 0x0a5961;
    step_one(d);
    assert(d->y[200] == 2 && d->r[1] == 201 && d->pc == 1);
    /* P:047c 0x0a79c0 = JCLR #0,Y:-(R1),$481 pre-decrements and branches */
    d->y[200] = 2;
    d->pc = 0; d->p[0] = 0x0a79c0; d->p[1] = 0x481;
    step_one(d);
    assert(d->r[1] == 200 && d->pc == 0x481);
    /* P:0bd1 0x0a62f7 = JSET #23,Y:(R2),$bd5 falls through when clear */
    d->r[2] = 300; d->y[300] = 0;
    d->pc = 0; d->p[0] = 0x0a62f7; d->p[1] = 0xbd5;
    step_one(d);
    assert(d->pc == 2);
    /* Absolute form: 0x0a7023 = BSET #3,X:$30 with the address as extension */
    d->x[0x30] = 0;
    d->pc = 0; d->p[0] = 0x0a7023; d->p[1] = 0x30;
    step_one(d);
    assert(d->x[0x30] == 8 && d->pc == 2);

    /* ROL/ROR rotate A1/B1 through the carry; P:044c 0x202a37 has ROL A. */
    d->a = pack_acc24(0x800001); d->sr = 0;
    d->pc = 0; d->p[0] = 0x200037;
    step_one(d);
    assert(((d->a >> 24) & DSP_MASK24) == 0x000002 && (d->sr & SR_C));
    d->pc = 0; step_one(d);
    assert(((d->a >> 24) & DSP_MASK24) == 0x000005 && !(d->sr & SR_C));
    d->b = pack_acc24(0x000001); d->sr = 0;
    d->pc = 0; d->p[0] = 0x20002f; /* ROR B */
    step_one(d);
    assert(((d->b >> 24) & DSP_MASK24) == 0 && (d->sr & SR_C) && (d->sr & SR_Z));
    d->pc = 0; step_one(d);
    assert(((d->b >> 24) & DSP_MASK24) == 0x800000 && !(d->sr & SR_C) &&
           (d->sr & SR_N));

    /* MPY/MAC S,#n,D (0000 0001 000s ssss 11QQ dkxx): multiply by 2^-n.
     * P:07ec 0x0108e0 = MPY Y0,#8,A feeds the JMP (R4) table at P:07fc. */
    d->y0 = 0x620000; d->a = pack_acc24(0x7fffff);
    d->pc = 0; d->p[0] = 0x0108e0;
    step_one(d);
    assert(d->a == (pack_acc24(0x620000) >> 8) && d->pc == 1);
    d->y0 = 0xe20000;
    d->pc = 0; step_one(d);
    assert(d->a == ((uint64_t)(sext56(pack_acc24(0xe20000)) >> 8) & DSP_MASK56));
    /* P:065e 0x0101da = MAC X0,#1,B */
    d->x0 = 0x400000; d->b = pack_acc24(0x100000);
    d->pc = 0; d->p[0] = 0x0101da;
    step_one(d);
    assert(d->b == pack_acc24(0x300000));

    /* P:077c 0x0127a6 = MPYSU X1,Y0,B: X1 signed, Y0 unsigned, so
     * 0.5 * $800000 is +0.5 (signed it would be -0.5). */
    d->x1 = 0x400000; d->y0 = 0x800000; d->b = 0;
    d->pc = 0; d->p[0] = 0x0127a6;
    step_one(d);
    assert(d->b == pack_acc24(0x400000));
    /* P:077d 0x0124a3 = DMACSS Y1,Y0,B: B = (B >> 24) + Y1*Y0. */
    d->y1 = 0x400000; d->y0 = 0x400000; d->b = pack_acc24(0x000001);
    d->pc = 0; d->p[0] = 0x0124a3;
    step_one(d);
    assert(d->b == (pack_acc24(0x200000) | 1));

    /* LUA (0000 0100 010M MRRR 0001 dddd) computes the updated address only.
     * P:0634 0x045b14 = LUA (R3)+,R4; P:0704 0x044a13 = LUA (R2)+N2,R3. */
    d->r[3] = 0x100; d->r[4] = 0;
    d->pc = 0; d->p[0] = 0x045b14;
    step_one(d);
    assert(d->r[4] == 0x101 && d->r[3] == 0x100);
    d->r[2] = 0x10; d->n[2] = 5;
    d->pc = 0; d->p[0] = 0x044a13;
    step_one(d);
    assert(d->r[3] == 0x15 && d->r[2] == 0x10);

    /* MPYI #xxxx,S,D (0000 0001 0100 0001 11qq dkxx + immediate) is not
     * ADD #xxxx,D. P:0d69 0x0141c8 0x195cc5 = MPYI #$195cc5,X0,B */
    d->x0 = 0x400000; d->b = pack_acc24(0x111111);
    d->pc = 0; d->p[0] = 0x0141c8; d->p[1] = 0x195cc5;
    step_one(d);
    assert(d->b == (pack_acc24(0x195cc5) >> 1) && d->pc == 2);
    /* 0x0141c6 = MACI -#$400000,X0,A */
    d->a = pack_acc24(0x400000);
    d->pc = 0; d->p[0] = 0x0141c6; d->p[1] = 0x400000;
    step_one(d);
    assert(d->a == pack_acc24(0x200000) && d->pc == 2);

    /* A TX interrupt that comes due while ORI #3,MR masks it is taken once
     * the mask drops, and the next slot's interrupt still arrives. */
    d->x_io[XIO_ESAI_TCR] = 0x400001;
    d->slot_budget = 2;
    d->p[0x38] = 0x0bf080; d->p[0x39] = 0x200;
    d->p[0x200] = 0x000008; /* INC A */
    d->p[0x201] = 0x000004; /* RTI */
    d->p[0x100] = 0x0003f8; /* ORI #3,MR */
    d->p[0x101] = 0x000000;
    d->p[0x102] = 0x00fcb8; /* ANDI #$FC,MR */
    d->p[0x103] = 0x0c0103; /* park */
    d->pc = 0x100; d->sr = 0; d->a = 0;
    dsp_run_slot(d);
    assert(d->a == 0 && d->pc == 0x102);
    dsp_run_slot(d);
    assert(d->a == 2 && d->pc == 0x103 && d->sp == 0);
    /* The same inside a REP: it is taken when the repeat ends. */
    d->p[0x100] = 0x0604a0; /* REP #4 */
    d->p[0x101] = 0x000009; /* INC B */
    d->p[0x102] = 0x0c0102; /* park */
    d->pc = 0x100; d->a = 0; d->b = 0;
    dsp_run_slot(d);
    assert(d->a == 0 && d->b == 1);
    dsp_run_slot(d);
    assert(d->a == 0 && d->b == 3);
    dsp_run_slot(d);
    assert(d->a == 2 && d->b == 4 && d->pc == 0x102);
    d->x_io[XIO_ESAI_TCR] = 0;

    /* Idle skip: whole passes only, the signed pass count in A never taken
     * past $7FFFFF, and the same state as running the passes. */
    d->x1 = 0x030000;
    d->a = 0xFF800000000000ULL;
    assert(dsp_idle_skip(d, 65, 6) == 60 && d->a == 0xFF9E0000000000ULL);
    assert(dsp_idle_skip(d, 605, 6) == 450 && d->a == 0x007F0000000000ULL);
    d->a = 0x007A0000000000ULL;
    assert(dsp_idle_skip(d, 600, 6) == 6 && d->a == 0x007D0000000000ULL);
    d->a = 0x00800000000000ULL;
    assert(dsp_idle_skip(d, 600, 6) == 0);
    d->p[0xc4a] = 0x56ac00; /* MOVE X:<$2C,A */
    d->p[0xc4b] = 0x250300; /* MOVE #$3,X1 */
    d->p[0xc4c] = 0x200060; /* ADD X1,A */
    d->p[0xc4d] = 0x000000;
    d->p[0xc4e] = 0x542c00; /* MOVE A1,X:<$2C */
    d->p[0xc4f] = 0x0c0c4a;
    {
        uint64_t a[2];
        uint32_t count[2], pc[2];
        int skip;

        for (skip = 0; skip < 2; skip++) {
            d->idle_pc = skip ? 0xc4d : 0;
            d->idle_seen = false;
            d->pc = 0xc4a; d->x[0x2c] = 0xf00000; d->sr = 0;
            dsp_run_cycles(d, 301);
            a[skip] = d->a; count[skip] = d->x[0x2c]; pc[skip] = d->pc;
        }
        assert(a[0] == a[1] && count[0] == count[1] && pc[0] == pc[1]);
        assert(count[1] == 0x860000);
    }
    d->idle_pc = 0;

    /* WAIT is $000086 and STOP is $000087. */
    d->pc = 0; d->p[0] = 0x000086;
    step_one(d);
    assert(d->wait_mode && !d->stop_mode);
    d->wait_mode = false;

    /* Instruction cache invalidation on P-RAM overwrite:
     * 1) Overwriting an already-executed 1-word opcode via mem_write_p(). */
    d->pc = 0x40; d->x0 = 0x111111; d->y0 = 0x222222; d->a = 0;
    mem_write_p(d, 0x40, 0x200041); /* TFR X0,A */
    step_one(d);
    assert(d->a == pack_acc24(0x111111));
    mem_write_p(d, 0x40, 0x200051); /* TFR Y0,A */
    d->pc = 0x40;
    step_one(d);
    assert(d->a == pack_acc24(0x222222));

    /* 2) Overwriting only the extension word of a cached 2-word instruction. */
    d->r[1] = 0x50; d->r[7] = 0x334455;
    mem_write_p(d, 0x42, 0x0b7197); /* MOVE R7,Y:(R1+disp) */
    mem_write_p(d, 0x43, 4);
    d->pc = 0x42;
    step_one(d);
    assert(d->y[0x54] == 0x334455 && d->pc == 0x44);
    mem_write_p(d, 0x43, 7);
    d->r[7] = 0x667788;
    d->pc = 0x42;
    step_one(d);
    assert(d->y[0x57] == 0x667788 && d->pc == 0x44);

    /* 3) Re-entering boot ROM via JMP $FF0000 and reloading the same P-RAM via SHI. */
    mem_write_p(d, 0x50, 0x0af080); /* JMP >$FF0000 */
    mem_write_p(d, 0x51, DSP_BOOT_ROM);
    d->pc = 0x50;
    assert(!step_one(d) && d->halted && d->boot_state == BOOT_COUNT);
    /* Upload 2 words @P:0x40: TFR X0,A (0x200041), STOP (0x000087). */
    const uint8_t seg[] = {
        0x00, 0x00, 0x02,  /* count = 2 */
        0x00, 0x00, 0x40,  /* addr/entry = 0x40 */
        0x20, 0x00, 0x41,  /* TFR X0,A */
        0x00, 0x00, 0x87,  /* STOP */
    };
    for (size_t i = 0; i < sizeof(seg); i++) {
        dsp56300_shi_tx(seg[i]);
    }
    assert(d->boot_state == BOOT_RUN && d->stop_mode);
    assert(d->a == pack_acc24(0x111111));

    /* The DSPDREQ / VALID pause handshake in dsp_run_slot(), for a board whose
     * ops set esai1_rx0_valid (the CDJ-400): when paused (dspdreq_pin == 1)
     * with REIE armed and ESAI RX empty, clock a dummy slot with
     * YIO_ESAI1_RX0 = 0; when resumed with a frame pair, drive it high. */
    d->stop_mode = false;
    d->ops.esai1_rx0_valid = true;
    d->dspdreq_pin = 1;
    d->x_io[XIO_ESAI_RCR] = (1u << 22) | 1u;
    d->y_io[YIO_ESAI1_RCR] = 1u;
    d->y_io[YIO_ESAI1_RX0] = 0xFFFFFFu;
    d->ssi_rx[0].count = 0;
    d->p[0x10] = 0x0c0010; /* JMP >$0010 */
    d->p[0x3c] = 0x000004; /* RTI (ESAI0 RX ISR) */
    d->pc = 0x10;
    dsp_run_slot(d);
    assert(d->y_io[YIO_ESAI1_RX0] == 0);
    d->dspdreq_pin = 0;
    dsp56300_esai_rx_push_pair(true, 0x112233u, true, 0x445566u);
    dsp_run_slot(d);
    assert(d->y_io[YIO_ESAI1_RX0] == 0xFFFFFFu && d->ssi_rx[0].count == 0);
    free(d);
    return 0;
}
"""


def test_dsp_instruction_and_peripheral_paths(tmp_path):
    cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    if not cc:
        pytest.skip("no C compiler")
    (tmp_path / "cdj_common.h").write_text(COMMON)
    (tmp_path / "cdj_host_audio.h").write_text(AUDIO)
    (tmp_path / "qemu").mkdir()
    (tmp_path / "qemu/timer.h").write_text("")
    core = ROOT / "hw/dj/dsp56300/dsp56300_core.c"
    source = ROOT / "hw/dj/dsp56300/dsp56300.c"
    (tmp_path / "harness.c").write_text(HARNESS.replace("DSP_CORE", core.as_posix()).replace("DSP_SOURCE", source.as_posix()))
    exe = tmp_path / "dsp-test"
    subprocess.run([cc, "-std=gnu11", "-O1", "-DDSP_TEST_COMMON", "-I", str(tmp_path),
                    "-I", str(source.parent),
                    str(tmp_path / "harness.c"), "-o", str(exe)], check=True,
                   capture_output=True, text=True)
    result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
