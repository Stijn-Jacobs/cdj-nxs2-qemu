/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Offline runner for a 78K0R/KG3 with a flash image, run from reset with
 * nothing around it but what the options give.
 *
 *   k0rrun [-n ms] [-X hz] [-R ram] [-b pc] [-t from:to] [-p port=hex]...
 *          [-x addr=hex]... [-S ch=hex]... [-w ms:port=hex]... [-d addr:len]...
 *          [-A input=hex]... [-W file [-L]] [-F flash] [-v] [-s]
 *          [--usb-standin version] image.bin
 *
 * -n is the run length (default 1000 ms), -X the crystal (default 20 MHz), -R
 * the RAM size in hex (default 6000, the uPD78F1167's). The flash is as large
 * as the image.
 * -p sets the level of a port's pins (default FF), -w changes it later.
 * -x fixes what a word of the external bus reads; the others read back what
 * was written to them, 0 before that. -S gives the byte a serial channel (0-7,
 * k0r_kx3.h) always answers as a CSI master (default FF).
 * -W gives the FPGA's registers at 0x60000 to a file shared with the chips on
 * its other sides (fpga_window.h) and runs in step with them. With -L the
 * image is the DJM-850's sub chip, which reaches them over CSI01 with P12.0 as
 * the chip select. Its P4.2 then starts low: it sends nothing while that pin is
 * high, and nothing but the FPGA is known to be there (inferred).
 * -F puts a serial flash with that content on CSI10 with P0.1 as its select, as
 * in the DJM-850.
 * --usb-standin answers for the DJM-850's USB chip with a stand-in that runs
 * nothing of that chip's program (usb_standin.h) and gives this version (hex).
 * What comes out of such a run is not what the mixer's own chips did.
 * -A sets the voltage at an A/D input, 0 to 3ff (default 200, half way).
 * -b stops at a PC, -t traces the instructions between two clock counts, -d
 * dumps memory at the end, -v prints output pins as they change. -s sums up at
 * the end: external words, serial channels, registers nothing models and the
 * places the program spent its time at.
 */
#include "k0r_kx3.h"
#include "usb_standin.h"
#include "../common/fpga_window.h"
#include "../common/serial_flash.h"
#include <stdlib.h>
#include <string.h>

#define SPACE     0x100000u
#define FPGA_AT   0x60000u      /* the DJM-850's; the DJM-900NXS has it at 0x40000 */
/* The one register found so far that the FPGA itself changes: the program
 * writes 3 and waits for 0 (0x57FEB in the DJM-850). Inferred. */
#define FPGA_CLEARS 0x1000u
#define USB_TX    6             /* UART3, to the DJM-850's USB chip */
#define USB_RX    7
#define MAX_LATER 32
#define MAX_DUMP  16
#define SAMPLE    997           /* clocks between two looks at the PC */

typedef struct word_use {
    uint32_t reads, writes, first_pc, last;
    uint8_t  fixed;
} word_use;

typedef struct later {
    uint64_t ns;
    unsigned port, level;
} later;

typedef struct runner {
    k0r_kx3  *chip;
    int       verbose;
    uint8_t   pins[K0R_KX3_PORTS], shown[K0R_KX3_PORTS], answer[8];
    word_use *ext;              /* by address / 2 */
    word_use *notes;            /* by address     */
    unsigned  sent[8];
    uint8_t   first[8][16];
    uint16_t  volts[16];
    int       is_sub;           /* the FPGA's registers are on CSI01 */
    fpga_serial line;
    serial_flash flash;         /* -F */
    usb_standin usb;            /* --usb-standin */
    uint32_t *samples;
    fpga_window *window;
} runner;

static uint32_t pc_now(runner *r)
{
    return r->chip ? k0r_insn_pc(k0r_kx3_core(r->chip)) : 0;
}

static double ms_now(runner *r)
{
    return r->chip ? k0r_kx3_ns(r->chip) / 1e6 : 0;
}

static uint8_t port_in(void *opaque, unsigned port)
{
    runner *r = opaque;

    return port == 1 && r->usb.on ? usb_standin_pins(&r->usb, r->pins[1]) : r->pins[port];
}

static void port_out(void *opaque, unsigned port, uint8_t latch, uint8_t mode)
{
    runner *r = opaque;
    uint8_t now = latch | mode;     /* an input counts as high */

    if (r->verbose && now != r->shown[port]) {
        printf("%10.3f ms  P%u %02x -> %02x  at %05x\n", ms_now(r), port, r->shown[port],
               now, pc_now(r));
    }
    if (port == 12 && (now ^ r->shown[port]) & 1) {
        fpga_serial_select(&r->line);
    }
    if (port == 0 && r->flash.image && (now ^ r->shown[port]) & 2) {
        serial_flash_select(&r->flash, !(now & 2));
    }
    if (port == 1 && !(now & 2)) {
        usb_standin_reset(&r->usb);
    }
    r->shown[port] = now;
}

static void count(runner *r, word_use *u, int is_write)
{
    if (!u->reads && !u->writes) {
        u->first_pc = pc_now(r);
    }
    is_write ? u->writes++ : u->reads++;
}

/* The shared register an address is, or NULL. */
static uint16_t *shared(runner *r, uint32_t addr)
{
    return r->window && !r->is_sub && addr - FPGA_AT < FPGA_WINDOW_SIZE && !r->ext[addr / 2].fixed ?
           &r->window->word[(addr - FPGA_AT) / 2] : NULL;
}

static uint32_t ext_read(void *opaque, uint32_t addr, unsigned size)
{
    runner *r = opaque;
    word_use *u = &r->ext[addr / 2];

    count(r, u, 0);
    if (shared(r, addr)) {
        u->last = __atomic_load_n(shared(r, addr), __ATOMIC_ACQUIRE);
    }
    return size == 1 && addr & 1 ? u->last >> 8 : u->last;
}

static void ext_write(void *opaque, uint32_t addr, uint32_t val, unsigned size)
{
    runner *r = opaque;
    word_use *u = &r->ext[addr / 2];

    count(r, u, 1);
    if (u->fixed) {
        return;
    }
    if (size == 2) {
        u->last = val;
    } else {
        u->last = addr & 1 ? (u->last & 0xFF) | val << 8 : (u->last & 0xFF00) | val;
    }
    if (r->window && addr == FPGA_AT + FPGA_CLEARS) {
        u->last = 0;
    }
    if (shared(r, addr)) {
        __atomic_store_n(shared(r, addr), u->last, __ATOMIC_RELEASE);
    }
}

static uint8_t serial_out(void *opaque, unsigned ch, uint8_t val)
{
    runner *r = opaque;

    if (r->sent[ch] < sizeof(r->first[ch])) {
        r->first[ch][r->sent[ch]] = val;
    }
    r->sent[ch]++;
    if (r->is_sub && ch == K0R_KX3_CSI01 && !(r->shown[12] & 1)) {
        return fpga_serial_byte(&r->line, r->window, val);
    }
    if (r->usb.on && ch == K0R_KX3_CSI01) {
        usb_standin_boot(&r->usb, val);
    } else if (r->usb.on && ch == USB_TX) {
        usb_standin_byte(&r->usb, val);
    }
    if (r->flash.image && ch == K0R_KX3_CSI10 && !(r->shown[0] & 2)) {
        return serial_flash_byte(&r->flash, val);
    }
    return r->answer[ch];
}

static unsigned analog(void *opaque, unsigned input)
{
    return ((runner *)opaque)->volts[input];
}

static void on_note(void *opaque, uint32_t addr, uint32_t val, int is_write)
{
    runner *r = opaque;

    count(r, &r->notes[addr], is_write);
    r->notes[addr].last = val;
}

static void print_hot(runner *r)
{
    uint64_t total = 0;

    for (uint32_t a = 0; a < SPACE; a++) {
        total += r->samples[a];
    }
    printf("program counter:\n");
    for (unsigned i = 0; i < 12 && total; i++) {
        uint32_t best = 0;

        for (uint32_t a = 0; a < SPACE; a++) {
            best = r->samples[a] > r->samples[best] ? a : best;
        }
        if (!r->samples[best]) {
            break;
        }
        printf("  %05x %5.1f %%\n", best, 100.0 * r->samples[best] / total);
        r->samples[best] = 0;
    }
}

static void print_summary(runner *r)
{
    printf("external bus:\n");
    for (uint32_t a = 0; a < SPACE / 2; a++) {
        const word_use *u = &r->ext[a];

        if (u->reads || u->writes) {
            printf("  %05x r%-6u w%-6u last %04x%s, first at %05x\n", a * 2, u->reads,
                   u->writes, u->last, u->fixed ? " (fixed)" : "", u->first_pc);
        }
    }
    printf("serial channels:\n");
    for (unsigned ch = 0; ch < 8; ch++) {
        if (!r->sent[ch]) {
            continue;
        }
        printf("  unit %u channel %u sent %u:", ch / 4, ch % 4, r->sent[ch]);
        for (unsigned i = 0; i < r->sent[ch] && i < sizeof(r->first[ch]); i++) {
            printf(" %02x", r->first[ch][i]);
        }
        printf("\n");
    }
    printf("not modelled:\n");
    for (uint32_t a = 0; a < SPACE; a++) {
        const word_use *u = &r->notes[a];
        const char *name = k0r_kx3_sfr_name(a);

        if (u->reads || u->writes) {
            printf("  %05x %-8s r%-6u w%-6u last %04x, first at %05x\n", a,
                   name ? name : "?", u->reads, u->writes, u->last, u->first_pc);
        }
    }
    print_hot(r);
}

static void dump(k0r_core *c, uint32_t addr, uint32_t len)
{
    for (uint32_t i = 0; i < len; i++) {
        if (i % 16 == 0) {
            printf("%s%05x:", i ? "\n" : "", addr + i);
        }
        printf(" %02x", k0r_read(c, addr + i, 1));
    }
    printf("\n");
}

/* 0 if there is no such file or its size is no flash's. */
static int read_flash(serial_flash *flash, const char *path)
{
    FILE *f = fopen(path, "rb");
    long size;

    if (!f) {
        return 0;
    }
    fseek(f, 0, SEEK_END);
    size = ftell(f);
    rewind(f);
    if (size >= 0x10000 && !(size & (size - 1)) && (flash->image = malloc(size))) {
        flash->size = fread(flash->image, 1, size, f);
    }
    fclose(f);
    return flash->size == (uint32_t)size;
}

static int usage(const char *name)
{
    fprintf(stderr, "usage: %s [-n ms] [-X hz] [-R ram] [-b pc] [-t from:to] [-p port=hex]...\n"
            "       [-x addr=hex]... [-S ch=hex]... [-w ms:port=hex]... [-d addr:len]...\n"
            "       [-A input=hex]... [-W file [-L]] [-F flash] [-v] [-s]\n"
            "       [--usb-standin version] image.bin\n", name);
    return 2;
}

int main(int argc, char **argv)
{
    static const char *const why_text[] = {
        "end of the run", "HALT", "STOP", "no such instruction", "no program memory", "break",
    };
    static uint8_t image[0x80000];
    runner r = { 0 };
    k0r_kx3_cfg cfg = {
        .flash = image, .ram_size = 0x6000, .fx = 20000000, .opaque = &r,
        .port_in = port_in, .port_out = port_out, .ext_read = ext_read,
        .ext_write = ext_write, .serial = serial_out, .analog = analog,
        .note = on_note,
    };
    double run_ms = 1000;
    unsigned side;
    unsigned long long from = 0, to = 0;
    uint32_t brk = 0, dumps[MAX_DUMP][2];
    unsigned ndump = 0, nlater = 0, summary = 0;
    later changes[MAX_LATER];
    const char *path = NULL;
    k0r_stop why = K0R_STOP_BUDGET;
    k0r_core *c;
    FILE *f;

    r.ext = calloc(SPACE / 2, sizeof(*r.ext));
    r.notes = calloc(SPACE, sizeof(*r.notes));
    r.samples = calloc(SPACE, sizeof(*r.samples));
    memset(r.pins, 0xFF, sizeof(r.pins));
    memset(r.shown, 0xFF, sizeof(r.shown));
    memset(r.answer, 0xFF, sizeof(r.answer));
    for (unsigned i = 0; i < 16; i++) {
        r.volts[i] = 0x200;
    }
    for (int i = 1; i < argc; i++) {
        const char *arg = i + 1 < argc ? argv[i + 1] : "";
        unsigned a, b;
        double ms;

        if (argv[i][0] != '-') {
            path = argv[i];
            continue;
        }
        if (!strcmp(argv[i], "--usb-standin")) {
            r.usb.on = 1;
            r.usb.version = strtoul(arg, NULL, 16);
            i++;
            continue;
        }
        if (argv[i][1] == 'v') {
            r.verbose = 1;
            continue;
        }
        if (argv[i][1] == 'L') {
            r.is_sub = 1;
            r.pins[4] &= ~4;
            continue;
        }
        if (argv[i][1] == 's') {
            summary = 1;
            continue;
        }
        i++;
        switch (argv[i - 1][1]) {
        case 'n': run_ms = atof(arg); continue;
        case 'W':
            if (!(r.window = fpga_window_open(arg))) {
                return 1;
            }
            continue;
        case 'F':
            if (!read_flash(&r.flash, arg)) {
                fprintf(stderr, "%s: no serial flash image\n", arg);
                return 1;
            }
            continue;
        case 'X': cfg.fx = atoi(arg); continue;
        case 'R': cfg.ram_size = strtoul(arg, NULL, 16); continue;
        case 'b': brk = strtoul(arg, NULL, 16); continue;
        case 't':
            if (sscanf(arg, "%llu:%llu", &from, &to) == 2) {
                continue;
            }
            break;
        case 'p':
            if (sscanf(arg, "%u=%x", &a, &b) == 2 && a < K0R_KX3_PORTS) {
                r.pins[a] = b;
                continue;
            }
            break;
        case 'A':
            if (sscanf(arg, "%u=%x", &a, &b) == 2 && a < 16 && b < 0x400) {
                r.volts[a] = b;
                continue;
            }
            break;
        case 'S':
            if (sscanf(arg, "%u=%x", &a, &b) == 2 && a < 8) {
                r.answer[a] = b;
                continue;
            }
            break;
        case 'x':
            if (sscanf(arg, "%x=%x", &a, &b) == 2 && a < SPACE) {
                r.ext[a / 2].last = b;
                r.ext[a / 2].fixed = 1;
                continue;
            }
            break;
        case 'w':
            if (sscanf(arg, "%lf:%u=%x", &ms, &a, &b) == 3 && a < K0R_KX3_PORTS &&
                nlater < MAX_LATER) {
                changes[nlater++] = (later){ ms * 1e6, a, b };
                continue;
            }
            break;
        case 'd':
            if (sscanf(arg, "%x:%x", &a, &b) == 2 && ndump < MAX_DUMP) {
                dumps[ndump][0] = a;
                dumps[ndump++][1] = b;
                continue;
            }
            break;
        }
        return usage(argv[0]);
    }
    if (r.is_sub && !r.window) {
        return usage(argv[0]);
    }
    side = r.is_sub ? FPGA_SIDE_SUB : FPGA_SIDE_MAIN;
    if (!path || !(f = fopen(path, "rb"))) {
        return usage(argv[0]);
    }
    cfg.flash_len = cfg.flash_size = fread(image, 1, sizeof(image), f);
    fclose(f);
    if (cfg.flash_size < 0x10000 || cfg.flash_size & 0xFFFF || cfg.ram_size & 0xFF ||
        cfg.ram_size < 0x1000 || cfg.ram_size > 0x7800) {
        fprintf(stderr, "%s: no flash or RAM size of this family\n", path);
        return 2;
    }

    r.chip = k0r_kx3_new(&cfg);
    c = k0r_kx3_core(r.chip);
    if (to) {
        k0r_set_trace(c, stdout, from, to, k0r_kx3_sfr_name);
    }
    k0r_set_break(c, brk);
    while (why == K0R_STOP_BUDGET && ms_now(&r) < run_ms) {
        for (unsigned i = 0; i < nlater; i++) {
            if (changes[i].ns <= k0r_kx3_ns(r.chip)) {
                r.pins[changes[i].port] = changes[i].level;
            }
        }
        why = k0r_kx3_run(r.chip, k0r_clocks(c) + SAMPLE);
        if (r.usb.on) {
            int val = usb_standin_next(&r.usb, r.shown[1] >> 5 & 1);

            if (val >= 0) {
                k0r_kx3_serial_in(r.chip, USB_RX, val);
            }
        }
        if (r.window) {
            fpga_window_meet(r.window, side, k0r_kx3_ns(r.chip));
        }
        r.samples[k0r_get_reg(c, K0R_PC)]++;
    }

    if (r.window) {
        fpga_window_meet(r.window, side, FPGA_WINDOW_GONE);
    }

    printf("%s at %05x after %.3f ms, %llu clocks, %u self resets\n", why_text[why],
           k0r_get_reg(c, K0R_PC), ms_now(&r), (unsigned long long)k0r_clocks(c),
           k0r_kx3_self_resets(r.chip));
    printf("ax=%04x bc=%04x de=%04x hl=%04x sp=%04x psw=%02x es=%x\n", k0r_get_reg(c, K0R_AX),
           k0r_get_reg(c, K0R_BC), k0r_get_reg(c, K0R_DE), k0r_get_reg(c, K0R_HL),
           k0r_get_reg(c, K0R_SP), k0r_get_reg(c, K0R_PSW), k0r_get_reg(c, K0R_ES));
    if (r.usb.on) {
        printf("WITH A STAND-IN FOR THE USB CHIP: %s, %u questions answered, %u messages only "
               "taken (last %02x), %u refused\n", r.usb.booted ? "boot stream whole" :
               "boot stream not whole", r.usb.questions, r.usb.taken, r.usb.last,
               r.usb.refused);
    }
    for (unsigned i = 0; i < ndump; i++) {
        dump(c, dumps[i][0], dumps[i][1]);
    }
    if (summary) {
        print_summary(&r);
    }
    k0r_kx3_free(r.chip);
    free(r.flash.image);
    free(r.ext);
    free(r.notes);
    free(r.samples);
    return 0;
}
