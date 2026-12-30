/* SPDX-License-Identifier: GPL-2.0-or-later */
/* C66x native kernels: the C6747 decks and mixers. */
#include "c66x_native_int.h"

/* ------------------------------------------------------------------------ */
/* C6747 decks, cubic interpolator, one call per pass (XDJ-1000: 0xC000FC50) */

/* The same Lagrange cubic as the NXS2's, scheduled differently: interp(t A4,
 * x0 B4, x1 A6, x2 B6, x3 A8) returns in A4, evaluated as
 *   0.5 (x0 t^2 + (x1 (t^3 - t - 2t^2 + 2) - x2 (t^3 - t^2 - 2t)))
 *     + (x3 (t^3 - t) - x0 (t^3 + 2t)) / 6
 * in the firmware's operation order. Registers only: entered at the call,
 * left through B3, 50 cycles on every call. These decks run their float
 * units rounding toward zero, which the pass reproduces on the host. */

static int float_mode(const native_state *s)
{
    uint32_t f = s->cr[CR_FADCR], m = s->cr[CR_FMCR];
    unsigned rm = f >> 9 & 3;

    if ((f >> 25 & 3) != rm || (m >> 9 & 3) != rm || (m >> 25 & 3) != rm)
        return -1;
    return (int)rm;
}

static int xdj_interp_pass(c66x_core *c, native_state *s)
{
    uint32_t *r = s->reg;
    int rm = float_mode(s);

    if (rm < 0)
        return 0;
    if (rm)
        host_round(rm);
    float t = u2f(r[A(4)]), x0 = u2f(r[B(4)]), x1 = u2f(r[A(6)]), x2 = u2f(r[B(6)]), x3 = u2f(r[A(8)]);
    float t2 = t * t, t3 = t * t2;
    float tt2 = t2 + t2, x0t2 = x0 * t2, t3mt = t3 - t, tt = t + t, t3mt2 = t3 - t2;
    float a16 = t3mt - tt2, a5 = tt + t3, a18 = t3mt2 - tt;
    float a9 = 2.0f + a16;
    float a4 = x1 * a9, a16b = a18 * x2, a6 = x3 * t3mt, b6 = x0 * a5;
    a4 = a4 - a16b;
    float b4 = a6 - b6;
    b6 = x0t2 + a4;
    float b5 = 0.5f * b6;
    b4 = u2f(0x3E2AAAABu) * b4;
    b4 = b5 + b4;
    if (rm)
        host_round(0);
    r[A(3)] = f2u(t2);
    r[A(4)] = f2u(b4);
    r[A(5)] = f2u(a5);
    r[A(6)] = f2u(a6);
    r[A(7)] = f2u(t3mt);
    r[A(9)] = f2u(a9);
    r[A(16)] = f2u(a16b);
    r[A(17)] = 0x40000000;
    r[A(18)] = f2u(a18);
    r[B(4)] = f2u(b4);
    r[B(5)] = f2u(b5);
    r[B(6)] = f2u(b6);
    r[B(7)] = 0x3E2AAAAB;
    s->last_pc = s->at + 0xA0;
    s->pc = r[B(3)];
    s->cycles = 50;
    s->packets = 36;
    s->insns = 36;
    return 1;
}

static const native_wild xdj_interp_wild[] = { };

const native_kernel native_xdj_interp = KERNEL("xdj_interp", 0x02004b7e, 0xC0, 0x513ea38b2578b325ull, 0x10, RETURNS, xdj_interp_wild, xdj_interp_pass);

/* ------------------------------------------------------------------------ */
/* the stopwatch of the DJM-450 (0x1181CE64) and DJM-750MK2 (0x1181B504)     */

/* elapsed(w A4) reads the 24 MHz timer, divides the ticks since w's start by
 * 24 through the compiler's unsigned division and returns the microseconds in
 * A4:
 *   w[1] = timer; w[2] = (w[1] - w[0]) / 24; if (w[2] > w[3]) w[3] = w[2]; w[4]++
 * These programs mix in interrupts and spend the rest of the time in loops of
 *   do nop 1; while (elapsed(w) < limit)
 * so most of the cycles they run are this function. A pass is one call, or,
 * where the return address is such a loop, as many rounds of it as fit in the
 * step: each round reads the timer at the cycle the program would and takes as
 * long as its division does; a round's stores are overwritten by the next
 * one's, so only the last round's are made.
 *
 * What bounds a pass is the end of the step (native_state.room): the runner
 * ends it before the next sample slot, DMA completion, timer interrupt or word
 * from outside, and nothing but the core's own cycles moves the timer until
 * then. A round that would cross the end, or whose timer read raised an
 * interrupt or cut the step short, is left to the program. */

enum { DIV_SIZE = 0xA8, MAX_WAIT_ROOM = 1 << 30, SHORTEST_CALL = 69 };
#define DIV_HASH 0x65a25f3f6637c5dbull

static uint64_t code_hash(const uint8_t *p, unsigned n)
{
    uint64_t h = 1469598103934665603ull;
    for (unsigned i = 0; i < n; i++)
        h = (h ^ p[i]) * 1099511628211ull;
    return h;
}

static uint32_t clz(uint32_t v) { return v ? (uint32_t)__builtin_clz(v) : 32; }
static uint32_t shl(uint32_t v, uint32_t n) { return (n & 63) > 31 ? 0 : v << (n & 63); }
static uint32_t shru(uint32_t v, uint32_t n) { return (n & 63) > 31 ? 0 : v >> (n & 63); }

/* n steps of SUBC by d. While d is a multiple of 2^n and v below 2d, each
 * step's compare sees only the remainder, and the steps are one division. */
static uint32_t subc_steps(uint32_t v, uint32_t d, uint32_t n)
{
    if (n && n < 32 && d && d < 0x80000000u && !(d & ((1u << n) - 1)) && v < 2 * d) {
        uint64_t x = (uint64_t)v << n;
        uint32_t q = (uint32_t)(x / (2 * d));
        return (uint32_t)(x - (uint64_t)q * (2 * d)) + q;
    }
    while (n--)
        v = v >= d ? ((v - d) << 1) + 1 : v << 1;
    return v;
}

/* The compiler's unsigned division A4 / B4, from the call's landing to the
 * return's: its cycles, with the stalls among them and the loop's turns. */
static uint32_t divide(uint32_t *r, uint32_t *stalls, uint32_t *turns)
{
    uint32_t a4 = r[A(4)], b4 = r[B(4)], a2 = 0, a0, a1, b0, b1, b2, t, st = 2;

    b1 = clz(a4);
    a1 = clz(b4);
    b0 = a1 - b1;                       /* stall: A1 through the cross path */
    a1 = a4 < b4;
    if (!b1)
        a2 = 1;
    r[A(6)] = b0;                       /* stall: B0 */
    b4 = shl(b4, b0);
    if (b1)
        b0++, st++;                     /* the next packet waits for this B0 */
    b2 = b4 > a4;
    a0 = 32 - b0;
    a2 = shl(a2, r[A(6)]);
    t = b2;
    if (b1)
        b2 = 0;
    if (t) {
        b1 = t;
        a2 >>= 1;
    }
    t = b4;
    if (b2)
        b4 >>= 1, st++;
    if (!b1)
        a4 -= t;
    t = b4;
    if (!b1)
        b4 >>= 1, st++;
    if (b2)
        a4 -= t;
    b2 = 7 > (int32_t)b0;
    b1 = b2 ? 0 : b0 - 7;
    /* one step before the loop, six turns behind the branches already taken
     * and one for each the loop takes itself */
    uint32_t n = 6 + b1, steps = b0 < n + 1 ? b0 : n + 1;
    a4 = subc_steps(a4, b4, steps);
    b0 -= steps;
    if (a1)
        a4 = 0;
    else
        a4 = a2 + shru(shl(a4, a0), a0);
    r[A(0)] = a0;
    r[A(1)] = a1;
    r[A(2)] = a2;
    r[A(4)] = a4;
    r[B(0)] = b0;
    r[B(1)] = 0;
    r[B(2)] = b2;
    r[B(4)] = b4;
    *stalls = st;
    *turns = n;
    return 8 + st + n + 6;
}

/* The loop around a call of the stopwatch, read from the packets at its return
 * address: CMPLTU A4, limit, A0; [A0] BNOP head, 0; NOP 5; and at the head
 * NOP 1; CALLP elapsed || A4 = register + constant. */
static int only_nops(c66x_insn *const *pk, unsigned n)
{
    for (unsigned i = 0; i < n; i++)
        if (pk[i]->handler != H_NOP)
            return 0;
    return 1;
}

static void find_wait(c66x_core *c, uint32_t ret, uint32_t entry)
{
    c66x_wait *w = &c->wait;
    c66x_insn *pk[MAX_PK], *in;
    unsigned n;
    uint32_t pc = ret, next, back;

    memset(w, 0, sizeof *w);
    w->ret = ret;
    /* The second look at a packet has its shape cached. */
#define PACKET(at) (!gather_packet(c, at, pk, &n, &next) && !gather_packet(c, at, pk, &n, &next) && pk[0]->pk_n == n)
    if (!PACKET(pc) || n != 1 || pk[0]->pk_xnops)
        goto done;
    in = pk[0];
    if (in->handler != H_CMPLTU || in->cond_reg >= 0 || in->op[0].kind != C66X_OPK_REG || in->op[0].reg != A(4)
        || in->op[1].kind != C66X_OPK_REG || in->op[2].reg != A(0))
        goto done;
    w->limit = in->op[1].reg;
    pc = next;
    if (!PACKET(pc) || n != 1 || pk[0]->pk_xnops)
        goto done;
    in = pk[0];
    if (in->handler != H_BNOP || in->cond_reg != A(0) || in->cond_z || in->op[0].kind != C66X_OPK_ADDR)
        goto done;
    back = (uint32_t)in->op[0].val;
    w->last_pc = pc = next;
    if (!PACKET(pc) || pk[0]->pk_xnops != 4 || !only_nops(pk, n))
        goto done;
    w->exit = next;
    w->insns = 2 + n;
    if (!PACKET(back) || pk[0]->pk_xnops || !only_nops(pk, n))
        goto done;
    w->head_insns = n + 2;
    w->insns += n + 2;
    w->call_pc = pc = next;
    if (!PACKET(pc) || n != 2 || next != ret)
        goto done;
    in = pk[0]->handler == H_CALLP ? pk[1] : pk[0];
    const c66x_insn *call = pk[0]->handler == H_CALLP ? pk[0] : pk[1];
    if (call->handler != H_CALLP || call->cond_reg >= 0 || (uint32_t)call->op[0].val != entry
        || call->op[1].reg != B(3) || in->cond_reg >= 0)
        goto done;
    if (in->handler == H_MV && in->op[0].kind == C66X_OPK_REG && in->op[1].reg == A(4)) {
        w->arg = in->op[0].reg;
    } else if (in->handler == H_ADD && in->op[0].kind == C66X_OPK_CONST && in->op[1].kind == C66X_OPK_REG
               && in->op[1].size == 4 && in->op[2].size == 4 && in->op[2].reg == A(4)) {
        w->arg = in->op[1].reg;
        w->add = in->op[0].val;
    } else {
        goto done;
    }
    w->loop = 1;
done:
#undef PACKET
    w->gen = c->code_gen + 1;
}

/* Whether the call in the function goes to the division this file does. */
static int find_divide(c66x_core *c, uint32_t at)
{
    c66x_insn *in = fetch_insn(c, at + 0x20);
    if (!in || in->handler != H_CALLP)
        return 0;
    uint32_t to = (uint32_t)in->op[0].val;
    const uint8_t *p = ram_ptr(c, to, DIV_SIZE);
    if (!p || code_hash(p, DIV_SIZE) != DIV_HASH)
        return 0;
    for (uint32_t a = to & ~31u; a < to + DIV_SIZE; a += 32)
        fetch_insn(c, a);
    return 1;
}

static int elapsed_pass(c66x_core *c, native_state *s)
{
    uint32_t *r = s->reg, entry = s->at + 4, ret = r[B(3)], sp = r[B(15)], w = r[A(4)];
    uint64_t at = c->cycle, room = s->room < MAX_WAIT_ROOM ? s->room : MAX_WAIT_ROOM;

    if (c->watch_fn || c->rec || c->idle_armed || c->idle_isr_disarmed)
        return 0;
    if (c->wait_gen != c->code_gen + 1) {
        int ok = find_divide(c, s->at);
        c->wait_gen = c->code_gen + 1;
        c->wait_ok = ok;
    }
    if (!c->wait_ok)
        return 0;
    if (c->wait.gen != c->code_gen + 1 || c->wait.ret != ret) {
        uint64_t gen = c->code_gen;
        find_wait(c, ret, entry);
        if (c->code_gen != gen)
            return 0;
    }
    const c66x_wait *l = &c->wait;
    if (((w | sp) & 3) || sp - w < 20 || ram_ptr(c, s->addr[0], 4))
        return 0;
    const uint8_t *stack = ram_ptr(c, sp, 4), *p = ram_ptr(c, w, 20);
    if (!stack || !p)
        return 0;

    uint32_t start = ld32(p), most = ld32(p + 12), count = ld32(p + 16);
    uint32_t used = 0, now = 0, rounds = 0, us = 0;
    s->pc = entry;
    while (used + SHORTEST_CALL <= room) {
        uint32_t next[C66X_NREGS], stalls, turns;

        c->cycle = at + used + 4;
        uint32_t t = mem_read(c, s->addr[0], 4);
        c->cycle = at;
        if (c->cut < at + room)
            room = c->cut > at ? c->cut - at : 0;
        if (c->ifr && pending_interrupt(c))
            break;
        memcpy(next, r, sizeof next);
        next[A(5)] = w;
        next[A(4)] = t - start;
        next[B(4)] = 24;
        uint32_t cycles = 21 + divide(next, &stalls, &turns) + 26;
        uint32_t left = next[A(4)], higher = left > most;
        next[A(0)] = count + 1;
        next[A(1)] = higher;
        next[B(3)] = ret;
        int again = l->loop && left < next[l->limit];
        uint32_t tail = again ? 14 : l->loop ? 7 : 0;
        if (used + cycles + tail > room)
            break;
        used += cycles + tail;
        now = t;
        us = left;
        if (higher)
            most = left;
        count++;
        memcpy(r, next, sizeof next);
        s->stalls += stalls;
        s->packets += 20 + 13 + turns;
        s->insns += 21 + 38 + 4 * turns;
        rounds++;
        if (!l->loop) {
            s->pc = ret;
            s->last_pc = s->at + 0x38;
            break;
        }
        r[A(0)] = again;
        s->insns += l->insns;
        if (!again) {
            s->packets += 3;
            s->insns -= l->head_insns;
            s->pc = l->exit;
            s->last_pc = l->last_pc;
            s->branch_block = 4;
            break;
        }
        s->packets += 5;
        s->last_pc = l->call_pc;
        r[A(4)] = r[l->arg] + (uint32_t)l->add;
        if (r[A(4)] != w)
            break;
    }
    if (!rounds)
        return 0;
    s->cycles = used;
    put_st(s, sp, ret, entry);
    put_st(s, w + 4, now, s->at + 0x14);
    put_st(s, w + 8, us, s->at + 0x26);
    put_st(s, w + 12, most, s->at + 0x2C);
    put_st(s, w + 16, count, s->at + 0x34);
    return 1;
}

static const native_wild elapsed_wild[] = { ADDR_LO(0x08, 0), ADDR_HI(0x0C, 0), WILD(0x20, 0x0FFFFF80) };

const native_kernel native_elapsed = KERNEL("elapsed", 0x008ca362, 0x40, 0x7970f914625a3769ull, 4, RETURNS, elapsed_wild, elapsed_pass);
