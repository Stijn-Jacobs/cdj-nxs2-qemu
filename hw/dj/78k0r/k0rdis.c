/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Disassembler for a 78K0R flash image that starts at address 0.
 *
 *   k0rdis [-l] [-u] [-x lo:hi] [-e entry]... image.bin
 *
 * Follows the program from the reset vector, the interrupt vectors, the CALLT
 * table and every -e address (hex), so that data is not read as code. -l
 * prints the instructions it reached, -u the special function registers they
 * name (reads, writes, first places), -x the same for the addresses lo to hi
 * reached with ES:, as far as ES is a constant set just before. Where the
 * program goes on through a register is counted at the end; code reached only
 * that way needs an -e.
 */
#include "k0r_kx3.h"
#include <stdlib.h>
#include <string.h>

#define SPACE   0x100000u
#define ES_NONE 0xFF
#define PLACES  4

enum { SEEN = 1, ENTRY = 2, TARGET = 4 };

typedef struct use {
    unsigned reads, writes, size, nplace;
    uint32_t place[PLACES];
} use;

typedef struct todo {
    uint32_t pc;
    uint8_t  es;
} todo;

static uint8_t image[SPACE + K0R_MAX_INSN], mark[SPACE];
static use     uses[SPACE];
static todo    stack[SPACE];
static unsigned depth, insns, bad, reg_calls, reg_jumps;
static uint32_t length;

static void add(uint32_t pc, unsigned how, uint8_t es)
{
    if (pc >= length) {
        return;
    }
    if (!(mark[pc] & SEEN) && depth < SPACE) {
        stack[depth++] = (todo){ pc, es };
    }
    mark[pc] |= how;
}

static uint32_t word_at(uint32_t addr)
{
    return image[addr] | image[addr + 1] << 8;
}

static void note(uint32_t pc, const k0r_ref *r, uint8_t es)
{
    use *u;

    if (r->es && es == ES_NONE) {
        return;
    }
    u = &uses[r->es ? r->addr | (uint32_t)es << 16 : r->addr];
    u->reads += r->reads;
    u->writes += r->writes;
    u->size |= r->size;
    if (u->nplace < PLACES) {
        u->place[u->nplace] = pc;
    }
    u->nplace++;
}

/* One straight run, up to a jump, a return or known ground. */
static void follow(todo t)
{
    uint32_t pc = t.pc;
    uint8_t es = t.es;

    while (pc < length && !(mark[pc] & SEEN)) {
        char text[96];
        k0r_info info;
        unsigned value, len = k0r_disas(image + pc, pc, text, sizeof(text), &info, NULL);

        if (!len) {
            fprintf(stderr, "%05x: no instruction (%02x %02x)\n", pc, image[pc], image[pc + 1]);
            bad++;
            return;
        }
        mark[pc] |= SEEN;
        insns++;
        for (unsigned i = 0; i < info.nref; i++) {
            note(pc, &info.ref[i], es);
        }
        if (sscanf(text, "MOV ES, #%x", &value) == 1) {
            es = value & 0xF;
        } else if (!strncmp(text, "MOV ES,", 7)) {
            es = ES_NONE;
        }
        pc += len;
        switch (info.flow) {
        case K0R_FLOW_SKIP:
            add(pc + k0r_disas(image + pc, pc, NULL, 0, NULL, NULL), TARGET, es);
            break;
        case K0R_FLOW_BRANCH:
            add(info.target, TARGET, es);
            break;
        case K0R_FLOW_JUMP:
            add(info.target, TARGET, es);
            return;
        case K0R_FLOW_CALL:
            add(info.target, ENTRY, ES_NONE);
            es = ES_NONE;
            break;
        case K0R_FLOW_CALL_REG:
            reg_calls++;
            es = ES_NONE;
            break;
        case K0R_FLOW_CALL_TABLE:
            es = ES_NONE;
            break;
        case K0R_FLOW_JUMP_REG:
            reg_jumps++;
            return;
        case K0R_FLOW_RETURN:
            return;
        case K0R_FLOW_NEXT:
            break;
        }
    }
}

static void list(void)
{
    for (uint32_t pc = 0; pc < length; pc++) {
        char text[96];
        unsigned len;

        if (!(mark[pc] & SEEN)) {
            continue;
        }
        if (mark[pc] & ENTRY) {
            printf("\n%05x:\n", pc);
        } else if (mark[pc] & TARGET) {
            printf("%05x:\n", pc);
        }
        len = k0r_disas(image + pc, pc, text, sizeof(text), NULL, k0r_kx3_sfr_name);
        printf("  %05x ", pc);
        for (unsigned i = 0; i < K0R_MAX_INSN; i++) {
            if (i < len) {
                printf(" %02x", image[pc + i]);
            } else {
                printf("   ");
            }
        }
        printf("  %s\n", text);
    }
}

static void print_uses(uint32_t lo, uint32_t hi)
{
    for (uint32_t a = lo; a <= hi && a < SPACE; a++) {
        const use *u = &uses[a];
        const char *name = k0r_kx3_sfr_name(a);

        if (!u->nplace) {
            continue;
        }
        printf("%05x %-8s r%-4u w%-4u %s%s ", a, name ? name : "?", u->reads, u->writes,
               u->size & 1 ? "8" : "", u->size & 2 ? "16" : "");
        for (unsigned i = 0; i < u->nplace && i < PLACES; i++) {
            printf(" %05x", u->place[i]);
        }
        printf("%s\n", u->nplace > PLACES ? " ..." : "");
    }
}

int main(int argc, char **argv)
{
    unsigned long lo = 1, hi = 0;
    int do_list = 0, do_uses = 0;
    const char *path = NULL;
    uint32_t entries[256];
    unsigned nentry = 0;
    FILE *f;

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "-l")) {
            do_list = 1;
        } else if (!strcmp(argv[i], "-u")) {
            do_uses = 1;
        } else if (!strcmp(argv[i], "-x") && i + 1 < argc) {
            sscanf(argv[++i], "%lx:%lx", &lo, &hi);
        } else if (!strcmp(argv[i], "-e") && i + 1 < argc && nentry < 256) {
            entries[nentry++] = strtoul(argv[++i], NULL, 16);
        } else {
            path = argv[i];
        }
    }
    if (!path || !(f = fopen(path, "rb"))) {
        fprintf(stderr, "usage: %s [-l] [-u] [-x lo:hi] [-e entry]... image.bin\n", argv[0]);
        return 2;
    }
    length = fread(image, 1, 0xF0000, f);
    fclose(f);

    for (unsigned vec = 0; vec < 0xC0; vec += 2) {
        if (word_at(vec) != 0xFFFF && word_at(vec)) {
            add(word_at(vec), ENTRY, ES_NONE);
        }
    }
    for (unsigned i = 0; i < nentry; i++) {
        add(entries[i], ENTRY, ES_NONE);
    }
    while (depth) {
        follow(stack[--depth]);
    }
    if (do_list) {
        list();
    }
    if (do_uses) {
        print_uses(0xF0000, 0xF07FF);
        print_uses(0xFFF00, 0xFFFFF);
    }
    print_uses(lo, hi);
    fprintf(stderr, "%u instructions, %u undecodable, %u calls and %u jumps through a register\n",
            insns, bad, reg_calls, reg_jumps);
    return bad != 0;
}
