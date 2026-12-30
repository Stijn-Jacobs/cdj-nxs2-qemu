/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The native stopwatch and the loops that wait on it, against the interpreter:
 * two cores run a mixer program's own wait loops side by side, one natively,
 * and must agree in every register, count and byte of RAM after every step.
 * Steps end at random cycles, as they do for a sample slot or a DMA's end;
 * in between an interrupt is raised, or the words the loop reads are changed
 * as another chip would; and a timer read now and then cuts the step short
 * or raises an interrupt itself, as a runner that catches up there may.
 *   make -C hw/dj/c6x O=~/build/c6x wait-test WAIT_RAM="<ram> <address> <loop>..."
 * usage: wait_test <RAM bytes of the running program> <their address> <loop>...
 * where a loop is <its head>:<the address behind it>:<A register with its limit>
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../c66x_priv.h"

#define SIDE 0x10000000u            /* vectors, the loops' words and stack */
#define WORDS (SIDE + 0x2100)
#define ROUNDS 20000

typedef struct side {
    c66x_core *c;
    uint8_t *ram, page[0x4000];
    uint64_t reads;
} side;

static uint32_t rnd_state = 1;
static uint32_t rnd(void)
{
    rnd_state ^= rnd_state << 13;
    rnd_state ^= rnd_state >> 17;
    return rnd_state ^= rnd_state << 5;
}

/* 24 MHz against the core's 300; what else a read does depends on its cycle only. */
static uint64_t cut_every, irq_every, timer_base;
static uint32_t bus_read(void *opaque, uint32_t a, unsigned n)
{
    side *s = opaque;
    uint64_t at = c66x_get_cycle(s->c), h = (at * 0x9E3779B97F4A7C15ull) >> 40;

    (void)a, (void)n;
    s->reads++;
    if (cut_every && !(h % cut_every))
        c66x_cut(s->c, at + h % 97);
    if (irq_every && !(h % irq_every)) {
        c66x_set_irq(s->c, 5, 1);
        c66x_set_irq(s->c, 5, 0);
    }
    return (uint32_t)(timer_base + at * 2 / 25);
}

static void put32(side *s, uint32_t a, uint32_t v)
{
    memcpy(s->page + (a - SIDE), &v, 4);
    c66x_invalidate(s->c, a, 4);
}

static void no_trace(c66x_core *c, void *opaque, uint32_t pc)
{
    (void)c, (void)opaque, (void)pc;
}

/* The second core from where the first one is, for the start of a case. */
static void follow(side *to, const side *from, size_t size)
{
    memcpy(to->page, from->page, sizeof to->page);
    memcpy(to->ram, from->ram, size);
    c66x_invalidate(to->c, SIDE, sizeof to->page);
    to->c->cycle = from->c->cycle;
    to->c->st = from->c->st;
    to->c->wq_base = from->c->wq_base;
}

static int at_exit(c66x_core *c, void *opaque)
{
    (void)c, (void)opaque;
    return 1;
}

static void start(side *s, uint32_t head, const uint32_t *w, unsigned reg, uint32_t limit)
{
    c66x_reset(s->c, head);
    for (unsigned i = 0; i < 5; i++)
        put32(s, WORDS + 4 * i, w[i]);
    for (unsigned r = 0; r < C66X_NREGS; r++)
        c66x_set_reg(s->c, r, r * 0x01010101u);
    /* one loop has its words' address in A10, the other has them on the stack */
    c66x_set_reg(s->c, C66X_B(15), WORDS - 4);
    c66x_set_reg(s->c, C66X_A(10), WORDS);
    c66x_set_reg(s->c, C66X_A(reg), limit);
    s->c->cr[CR_ISTP] = SIDE;
    s->c->cr[CR_IER] |= IER_NMIE | 1u << 4 | 1u << 5;
    s->c->cr[CR_TSR] |= TSR_GIE;
}

static int differ(const side *a, const side *b, size_t size)
{
    const c66x_core *x = a->c, *y = b->c;

    if (x->cycle != y->cycle || x->pc != y->pc)
        return 1;
    if (memcmp(x->reg, y->reg, sizeof x->reg) || memcmp(x->cr, y->cr, sizeof x->cr) || x->ifr != y->ifr)
        return 2;
    if (c66x_state_hash(x) != c66x_state_hash(y) || x->mcnop != y->mcnop || x->nbr != y->nbr
        || x->branch_block != y->branch_block || x->exec_pc != y->exec_pc || x->wq_base != y->wq_base)
        return 3;
    if (x->st.packets != y->st.packets || x->st.insns != y->st.insns || x->st.stalls != y->st.stalls
        || x->st.interrupts != y->st.interrupts)
        return 4;
    if (memcmp(a->page, b->page, sizeof a->page) || (!(rnd() & 255) && memcmp(a->ram, b->ram, size)))
        return 5;
    return 0;
}

int main(int argc, char **argv)
{
    static side s[3];              /* interpreter; natively; interpreter, its general loop only */
    static const char *const what[] = { "", "cycle or pc", "registers", "pipeline", "counts", "RAM" };
    static const char *const kinds[] = { "steps end anywhere", "interrupts between steps", "words changed between steps",
                                         "a read cuts the step short", "a read raises an interrupt", "all of these",
                                         "general loop, no native form", "general loop, reads cut" };
    if (argc < 4) {
        fprintf(stderr, "usage: %s <ram> <address> <loop>...\n", argv[0]);
        return 2;
    }
    FILE *f = fopen(argv[1], "rb");
    uint32_t base = strtoul(argv[2], NULL, 0);
    int bad = 0;
    if (!f || fseek(f, 0, SEEK_END))
        return perror(argv[1]), 2;
    size_t size = ftell(f);
    for (int i = 0; i < 3; i++) {
        c66x_bus bus = { .opaque = &s[i], .read = bus_read };
        s[i].ram = malloc(size);
        rewind(f);
        if (fread(s[i].ram, 1, size, f) != size)
            return perror(argv[1]), 2;
#ifdef _WIN32
        _putenv(i == 1 ? "C66X_NATIVE=1" : "C66X_NATIVE=0");
#else
        setenv("C66X_NATIVE", i == 1 ? "1" : "0", 1);
#endif
        s[i].c = c66x_new(&bus);
        c66x_map_ram(s[i].c, base, size, s[i].ram);
        c66x_map_ram(s[i].c, SIDE, sizeof s[i].page, s[i].page);
        if (i == 2)
            c66x_set_trace(s[i].c, no_trace, NULL);
        for (int v = 4; v < 6; v++) {       /* the handler: count, return */
            uint32_t *p = (uint32_t *)(s[i].page + 0x20 * v);
            p[0] = 20u << 23 | 20u << 18 | 1 << 13 | 2 << 5 | 0x18;     /* add 1, a20, a20 */
            p[1] = 0x001800E2;                                          /* b irp */
            p[2] = 4 << 13;                                             /* nop 5 */
        }
    }
    for (int a = 3; a < argc; a++)
        for (int kind = 0; kind < 8; kind++) {
            uint32_t head, behind;
            unsigned reg;
            if (sscanf(argv[a], "%x:%x:%u", &head, &behind, &reg) != 3)
                return 2;
            for (int i = 0; i < 3 && !kind; i++)
                c66x_hook_pc(s[i].c, behind, at_exit, NULL);
            uint64_t native, from, ends = 0, irqs = 0, caught = 0;
            int why = 0, n = 0, fresh = 1;
            /* The last two kinds are the control: the interpreter against its own general loop. */
            int o = kind < 6 ? 1 : 2;
            follow(&s[o], &s[0], size);
            native = s[o].c->native_cycles;
            from = s[0].c->cycle;
            cut_every = kind == 3 || kind == 5 || kind == 7 ? 50 : 0;
            irq_every = kind == 4 || kind == 5 ? 50 : 0;
            for (; n < ROUNDS && !why; n++) {
                uint64_t budget = rnd() % 8 ? 1 + rnd() % 6000 : 1 + rnd() % 200, ran;
                if (fresh) {
                    /* from no time at all to a timer that wrapped */
                    uint32_t us = rnd() >> rnd() % 32, more = rnd() % 200, w[5];
                    timer_base = rnd();
                    uint32_t now = (uint32_t)(timer_base + s[0].c->cycle * 2 / 25);
                    w[0] = now - us;
                    w[1] = w[2] = 0;
                    w[3] = rnd() % 2 ? 0 : us / 24 + rnd() % 100;
                    w[4] = rnd();
                    for (int i = 0; i <= o; i += o)
                        start(&s[i], head, w, reg, us / 24 + more);
                    fresh = 0;
                }
                if ((kind == 1 || kind == 5) && !(rnd() % 4))
                    for (int i = 0; i <= o; i += o) {
                        c66x_set_irq(s[i].c, 4, 1);
                        c66x_set_irq(s[i].c, 4, 0);
                    }
                if ((kind == 2 || kind == 5) && !(rnd() % 4)) {
                    uint32_t at = WORDS + 4 * (rnd() % 5), v = rnd() >> rnd() % 32;
                    for (int i = 0; i <= o; i += o)
                        put32(&s[i], at, v);
                }
                c66x_stop stop = c66x_step(s[0].c, budget, &ran);
                int same = c66x_step(s[o].c, budget, &ran) == stop;
                /* A cut that falls in a run of NOPs ends the step at the cut in the
                 * general loop and after the NOPs in the fast one: the core that
                 * is behind catches up before anything else happens. */
                for (int k = 0; k < 8 && cut_every && same && stop == C66X_STOP_BUDGET
                     && s[0].c->cycle != s[o].c->cycle; k++) {
                    side *late = s[o].c->cycle < s[0].c->cycle ? &s[o] : &s[0];
                    uint64_t gap = s[0].c->cycle > s[o].c->cycle ? s[0].c->cycle - s[o].c->cycle
                                                                 : s[o].c->cycle - s[0].c->cycle;
                    same = gap < 10 && c66x_step(late->c, gap, &ran) == C66X_STOP_BUDGET;
                    caught++;
                }
                why = same ? differ(&s[0], &s[o], size) : 1;
                if (stop == C66X_STOP_HOOK)
                    ends++, fresh = 1;
                else if (stop != C66X_STOP_BUDGET)
                    why = 1;
                else if (!(rnd() % 64))
                    fresh = 1;
            }
            irqs = s[0].c->st.interrupts;
            double share = (double)(s[o].c->native_cycles - native) / (double)(s[o].c->cycle - from);
            int ok = !why && (o == 2 || share > 0.5);
            bad += !ok;
            printf("  %s 0x%08x %-28s %d steps, %.0f %% native, %llu ended, %llu interrupts, %llu caught up%s%s\n", ok ? "ok  " : "FAIL",
                   head, kinds[kind], n, 100 * share, (unsigned long long)ends, (unsigned long long)irqs, (unsigned long long)caught,
                   why ? ": differ in " : "", what[why]);
            if (why) {
                for (int i = 0; i <= o; i += o)
                    printf("       %s cycle %llu pc 0x%08x packets %llu insns %llu stalls %llu\n", i ? "second" : "interp",
                           (unsigned long long)s[i].c->cycle, s[i].c->pc, (unsigned long long)s[i].c->st.packets,
                           (unsigned long long)s[i].c->st.insns, (unsigned long long)s[i].c->st.stalls);
                for (unsigned r = 0; r < C66X_NREGS; r++)
                    if (s[0].c->reg[r] != s[o].c->reg[r])
                        printf("       reg %u 0x%08x 0x%08x\n", r, s[0].c->reg[r], s[o].c->reg[r]);
            }
        }
    printf("%s\n", bad ? "FAILED" : "all ok");
    return bad != 0;
}
