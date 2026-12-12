/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Offline runner for the M16C/63 and M16C/65 models with a flash image, run
 * from reset: the CDJ-900 GUI processor (/63) with no MAIN behind it, or an
 * i.MX6 player's panel MCU (/65, -X) with no player.
 *
 *   m16crun [-c cycles] [-t from:to] [-b pc] [-p port=hex]... [-l frames]
 *           [-w cycles] [-i cycles] [-P cycles] [-u unit] [-S port:bit]
 *           [-a channel[/sel]=level]... [-m port:bit]... [-K port:bit,port:bit]
 *           [-k row:port:bit=0|1]... [-x port -F bytes] [-X xin_hz]
 *           [-d addr:len]... [-s] image.flat base | image.mot
 *
 * The flash image is a flat file loaded at base, or Motorola S-records (an
 * update's .mot), mapped from their lowest address to the top.
 *
 * -X makes the chip an M16C/65 on a main clock of xin_hz, whose f1 follows
 * the PLL its firmware sets up; without it, an M16C/63 with f1 at 20 MHz.
 *
 * -c is the run length in f1 cycles; -t traces every instruction whose
 * cycle lies in [from, to); -b stops at a PC; -p sets the
 * pin levels read on a port (0-10) and -a the level (0-1023) the A/D converter
 * reads on an analogue input (0-31, numbered as in m16c63.h; inputs not given
 * read 0); -d dumps memory (hex addr:len) at the end.
 *
 * Panels put more knobs on an input behind an analogue multiplexer and their
 * keys in a matrix. Each -m names an output pin that selects the multiplexer,
 * the first the lowest bit of sel; -a channel/sel=level gives one knob, and
 * without /sel the level holds for every sel. -K names the matrix's row
 * counter: a rising edge on the first pin steps it, to row 0 while the second
 * is high. -k presses (=1) or releases (=0) the key that pulls port:bit low
 * while its row (0-7) is driven.
 * -l gives the host's link frames, one line of hex bytes each, clocked into
 * UART unit -u (m16c63.h; default 0, the CDJ-900's link) one byte every -i
 * cycles from cycle -w on, the next frame -P cycles after the last one
 * started, or once the reply to it has ended. The chip select, port 6 bit 4
 * unless -S names another pin, reads low from 1000 cycles before a frame to
 * its end. Everything the UARTs on their own clock shift out and the reply on
 * the link are printed, one line per burst. -s adds the first access to
 * every SFR nothing models and the addresses the program counter sampled
 * most.
 *
 * -x connects to a TCP port on loopback instead (the far end of a
 * virtio-serial port of the player's QEMU; it retries until that listens)
 * and runs in real time for as long as the link stays open: every -F bytes
 * read from it are a frame, clocked in as above, and the bytes the chip
 * shifted out meanwhile are written back. Lines of -p, -a and -k on stdin
 * change the inputs meanwhile.
 */
#include "m16c65.h"
#include <poll.h>
#include <stdlib.h>
#include <string.h>
#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#define SLICE_CYCLES 64
#define TX_BURST     128
#define MAX_FRAMES   64
#define FRAME_BYTES  4096
#define CS_LEAD      1000
#define NUM_PORT     11
#define MUX_SEL      8
#define MATRIX_ROWS  8

typedef struct runner {
    m16c63 *chip;
    uint8_t port_pins[NUM_PORT], port_latch[NUM_PORT];
    uint16_t adc[32][MUX_SEL];
    unsigned mux_port[3], nmux;
    uint8_t mux_mask[3];
    unsigned row_clock_port, row_reset_port, row;
    uint8_t row_clock_mask, row_reset_mask;
    uint8_t keys[MATRIX_ROWS][NUM_PORT];
    uint32_t dump_addr[8], dump_len[8];
    unsigned ndump;
    int show_sfr;
    uint32_t hits[0x100000];
    uint64_t last_tx[M16C63_NUM_UART], tx_start[M16C63_NUM_UART];
    unsigned tx_len[M16C63_NUM_UART];
    uint8_t tx[M16C63_NUM_UART][TX_BURST];
    uint8_t frames[MAX_FRAMES][FRAME_BYTES];
    unsigned frame_len[MAX_FRAMES], nframes, next_frame;
    unsigned link_unit, cs_port;
    uint8_t cs_mask;
    int link_selected, serving;
    uint64_t byte_gap;
} runner;

static uint64_t cycles_now(runner *r)
{
    return m16c_cycles(m16c63_cpu(r->chip));
}

static void flush_burst(runner *r, unsigned unit)
{
    if (r->tx_len[unit]) {
        printf("uart%u %llu:", unit, (unsigned long long)r->tx_start[unit]);
        for (unsigned i = 0; i < r->tx_len[unit]; i++) {
            printf(" %02x", r->tx[unit][i]);
        }
        printf("\n");
        r->tx_len[unit] = 0;
    }
}

static void flush_bursts(runner *r)
{
    for (unsigned unit = 0; unit < M16C63_NUM_UART; unit++) {
        flush_burst(r, unit);
    }
}

/* One line per burst: a new one once the UART has been quiet a while. A run
 * on the link prints none. */
static void uart_tx(void *opaque, unsigned unit, uint8_t byte)
{
    runner *r = opaque;
    uint64_t t = cycles_now(r);

    if (r->serving) {
        return;
    }
    if (r->tx_len[unit] && (t - r->last_tx[unit] > 2000 || r->tx_len[unit] == TX_BURST)) {
        flush_burst(r, unit);
    }
    if (!r->tx_len[unit]) {
        r->tx_start[unit] = t;
    }
    r->tx[unit][r->tx_len[unit]++] = byte;
    r->last_tx[unit] = t;
}

static uint8_t port_in(void *opaque, unsigned port)
{
    runner *r = opaque;
    uint8_t pins = r->port_pins[port] & ~r->keys[r->row][port];

    if (port == r->cs_port && r->link_selected) {
        return pins & ~r->cs_mask;
    }
    return pins;
}

static void port_out(void *opaque, unsigned port, uint8_t latch, uint8_t dir)
{
    runner *r = opaque;
    uint8_t rising = latch & ~r->port_latch[port];

    r->port_latch[port] = latch;
    if (r->row_clock_mask && port == r->row_clock_port && (rising & r->row_clock_mask)) {
        r->row = r->port_latch[r->row_reset_port] & r->row_reset_mask ? 0 : (r->row + 1) % MATRIX_ROWS;
    }
}

/* port:bit, as the options name a pin. */
static uint8_t pin_mask(const char *arg, unsigned *port)
{
    const char *colon = strchr(arg, ':');

    *port = strtoul(arg, NULL, 0) % NUM_PORT;
    return colon ? 1u << (strtoul(colon + 1, NULL, 0) & 7) : 0;
}

/* -p, -a and -k, from the command line or a line on stdin while serving;
 * 0 for any other option. */
static int set_input(runner *r, const char *opt, const char *arg)
{
    const char *eq = strchr(arg, '=');
    unsigned port;

    if (!eq) {
        return 0;
    }
    if (!strcmp(opt, "-p")) {
        port = strtoul(arg, NULL, 0);
        if (port < NUM_PORT) {
            r->port_pins[port] = strtoul(eq + 1, NULL, 16);
        }
    } else if (!strcmp(opt, "-a")) {
        unsigned channel = strtoul(arg, NULL, 0) % 32;
        const char *slash = strchr(arg, '/');

        for (unsigned sel = 0; sel < MUX_SEL; sel++) {
            if (!slash || sel == strtoul(slash + 1, NULL, 0)) {
                r->adc[channel][sel] = strtoul(eq + 1, NULL, 0);
            }
        }
    } else if (!strcmp(opt, "-k") && strchr(arg, ':')) {
        unsigned row = strtoul(arg, NULL, 0) % MATRIX_ROWS;
        uint8_t mask = pin_mask(strchr(arg, ':') + 1, &port);

        if (strtoul(eq + 1, NULL, 0)) {
            r->keys[row][port] |= mask;
        } else {
            r->keys[row][port] &= ~mask;
        }
    } else {
        return 0;
    }
    return 1;
}

/* An input line from stdin: "-a 20=0x3ff". */
static void input_line(runner *r, char *line)
{
    char *arg = strchr(line, ' ');

    if (arg) {
        *arg++ = 0;
        set_input(r, line, arg);
    }
}

/* S1-S3 records into flash; returns the lowest address loaded, or the size
 * of flash when there was none. */
static uint32_t load_srec(FILE *f, uint8_t *flash, uint32_t size)
{
    char line[600];
    uint32_t low = size;

    while (fgets(line, sizeof(line), f)) {
        unsigned type = line[1] - '0', count, addr_len, byte;
        uint32_t addr = 0;

        if (line[0] != 'S' || type < 1 || type > 3 || sscanf(line + 2, "%2x", &count) != 1) {
            continue;
        }
        addr_len = type + 1;
        for (unsigned i = 0; i < addr_len; i++) {
            sscanf(line + 4 + 2 * i, "%2x", &byte);
            addr = addr << 8 | byte;
        }
        for (unsigned i = 0; i + addr_len + 1 < count && addr + i < size; i++) {
            sscanf(line + 4 + 2 * (addr_len + i), "%2x", &byte);
            flash[addr + i] = byte;
        }
        if (addr < low) {
            low = addr;
        }
    }
    return low;
}

static uint16_t adc_in(void *opaque, unsigned channel)
{
    runner *r = opaque;
    unsigned sel = 0;

    for (unsigned i = 0; i < r->nmux; i++) {
        if (r->port_latch[r->mux_port[i]] & r->mux_mask[i]) {
            sel |= 1u << i;
        }
    }
    return r->adc[channel][sel];
}

static void unmodelled(void *opaque, uint32_t addr, int write, uint32_t val,
                       uint32_t pc)
{
    runner *r = opaque;

    if (r->show_sfr) {
        flush_bursts(r);
        printf("%s %05x %s %04x at pc %05x cycle %llu\n", addr < 0x400 ? "sfr" : "mem", addr,
               write ? "w" : "r", val, pc, (unsigned long long)cycles_now(r));
    }
}

static void top_pcs(runner *r)
{
    for (int rank = 0; rank < 12; rank++) {
        uint32_t best = 0;

        for (uint32_t pc = 1; pc < 0x100000; pc++) {
            if (r->hits[pc] > r->hits[best]) {
                best = pc;
            }
        }
        if (!r->hits[best]) {
            break;
        }
        printf("hot pc %05x %u\n", best, r->hits[best]);
        r->hits[best] = 0;
    }
}

static void load_frames(runner *r, const char *path)
{
    char line[2 * FRAME_BYTES + 8];
    FILE *f = fopen(path, "r");

    while (f && r->nframes < MAX_FRAMES && fgets(line, sizeof(line), f)) {
        unsigned n = 0, v;
        char *p = line;

        while (sscanf(p, " %2x", &v) == 1 && n < FRAME_BYTES) {
            r->frames[r->nframes][n++] = v;
            p += strspn(p, " ") + 2;
        }
        if (n) {
            r->frame_len[r->nframes++] = n;
        }
    }
    if (f) {
        fclose(f);
    }
}

static m16c_stop run_slice(runner *r, uint64_t cycles)
{
    m16c_stop why = m16c63_run(r->chip, cycles);

    r->hits[m16c_get_reg(m16c63_cpu(r->chip), M16C_PC)]++;
    return why;
}

/* The host selects the chip, clocks a frame in and the reply out, and
 * deselects it. */
static void clock_frame(runner *r, const uint8_t *in, uint8_t *out, unsigned len)
{
    r->link_selected = 1;
    run_slice(r, CS_LEAD);
    for (unsigned i = 0; i < len; i++) {
        out[i] = m16c63_uart_clock(r->chip, r->link_unit, in[i]);
        run_slice(r, r->byte_gap);
    }
    r->link_selected = 0;
}

/* The next of the -l frames, once its time has come. */
static void feed_link(runner *r, uint64_t period, uint64_t *next_frame)
{
    uint8_t reply[FRAME_BYTES];
    unsigned len;
    uint64_t start;

    if (r->next_frame >= r->nframes || cycles_now(r) + CS_LEAD < *next_frame) {
        return;
    }
    start = cycles_now(r);
    len = r->frame_len[r->next_frame];
    clock_frame(r, r->frames[r->next_frame++], reply, len);
    flush_bursts(r);
    printf("reply %llu:", (unsigned long long)cycles_now(r));
    for (unsigned i = 0; i < len; i++) {
        printf(" %02x", reply[i]);
    }
    printf("\n");
    *next_frame = period ? start + period : cycles_now(r) + 20 * r->byte_gap;
}

static uint64_t wall_us(void)
{
    struct timespec ts;

    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000000ull + ts.tv_nsec / 1000;
}

static int connect_link(unsigned port)
{
    struct sockaddr_in addr = { .sin_family = AF_INET, .sin_port = htons(port),
                                .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };

    for (;;) {
        int fd = socket(AF_INET, SOCK_STREAM, 0);

        int one = 1;

        if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) == 0) {
            /* An answer held back for the host's delayed ACK misses its
             * frame. */
            setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
            return fd;
        }
        close(fd);
        usleep(200000);
    }
}

/* Real time against the host on the link, until it closes. A chip that
 * falls behind the clock still looks at the link every millisecond: the host
 * waits for each answer, so a late chip slows only its own time. */
static m16c_stop serve(runner *r, unsigned port, unsigned frame_bytes)
{
    uint8_t in[FRAME_BYTES], out[FRAME_BYTES];
    char lines[256];
    unsigned have = 0, frames = 0, line_len = 0;
    uint64_t start, start_cycles = 0, due = 0;
    uint32_t f1_hz = m16c63_f1_hz(r->chip);
    int fd, input = 0;

    if (frame_bytes == 0 || frame_bytes > FRAME_BYTES) {
        fprintf(stderr, "m16crun: frames of %u bytes do not fit\n", frame_bytes);
        return M16C_STOP_BUDGET;
    }
    r->serving = 1;
    fd = connect_link(port);
    start = wall_us();
    for (;;) {
        struct pollfd p[2] = { { .fd = fd, .events = POLLIN }, { .fd = input, .events = POLLIN } };
        uint64_t now = wall_us();
        ssize_t n;

        /* The firmware switching its PLL on changes the rate from here. */
        if (m16c63_f1_hz(r->chip) != f1_hz) {
            f1_hz = m16c63_f1_hz(r->chip);
            start = now;
            start_cycles = due;
        }
        due = start_cycles + (now - start) * f1_hz / 1000000;

        while (cycles_now(r) < due && wall_us() < now + 1000) {
            m16c_stop why = run_slice(r, SLICE_CYCLES);

            if (why != M16C_STOP_BUDGET) {
                return why;
            }
        }
        if (poll(p, 2, cycles_now(r) < due ? 0 : 1) < 1) {
            continue;
        }
        if (p[1].revents) {
            char *end;

            n = read(input, lines + line_len, sizeof(lines) - 1 - line_len);
            if (n <= 0) {
                input = -1;
                continue;
            }
            line_len += n;
            lines[line_len] = 0;
            while ((end = strchr(lines, '\n'))) {
                *end = 0;
                input_line(r, lines);
                line_len -= end + 1 - lines;
                memmove(lines, end + 1, line_len + 1);
            }
            if (line_len == sizeof(lines) - 1) {
                line_len = 0;
            }
        }
        if (!p[0].revents) {
            continue;
        }
        n = read(fd, in + have, frame_bytes - have);
        if (n <= 0) {
            break;
        }
        have += n;
        if (have == frame_bytes) {
            clock_frame(r, in, out, frame_bytes);
            if (write(fd, out, frame_bytes) != (ssize_t)frame_bytes) {
                break;
            }
            if (frames++ < 4) {
                printf("frame %u at %llu answered\n", frames, (unsigned long long)cycles_now(r));
                fflush(stdout);
            }
            have = 0;
        }
    }
    printf("link closed after %u frames\n", frames);
    return M16C_STOP_BUDGET;
}

int main(int argc, char **argv)
{
    static uint8_t flash[0x100000];
    static runner r = { .link_unit = M16C63_UART1, .cs_port = 6, .cs_mask = 0x10, .byte_gap = 640 };
    m16c63_ops ops = { &r, uart_tx, port_in, port_out, unmodelled, adc_in };
    uint64_t budget = 20000000, from = 1, to = 0, next_frame = 2000000, period = 0;
    uint32_t brk = 0, base;
    unsigned frame_bytes = 0;
    unsigned link_port = 0;
    uint32_t xin_hz = 0;
    FILE *f, *trace = NULL;
    size_t len;
    int opt = 1;
    m16c_stop why = M16C_STOP_BUDGET;

    for (; opt < argc && argv[opt][0] == '-'; opt++) {
        if (!strcmp(argv[opt], "-c") && opt + 1 < argc) {
            budget = strtoull(argv[++opt], NULL, 0);
        } else if (!strcmp(argv[opt], "-t") && opt + 1 < argc) {
            from = strtoull(argv[++opt], NULL, 0);
            to = strtoull(strchr(argv[opt], ':') + 1, NULL, 0);
            trace = stdout;
        } else if (!strcmp(argv[opt], "-b") && opt + 1 < argc) {
            brk = strtoul(argv[++opt], NULL, 16);
        } else if (opt + 1 < argc && set_input(&r, argv[opt], argv[opt + 1])) {
            opt++;
        } else if (!strcmp(argv[opt], "-m") && opt + 1 < argc && r.nmux < 3) {
            r.mux_mask[r.nmux] = pin_mask(argv[++opt], &r.mux_port[r.nmux]);
            r.nmux++;
        } else if (!strcmp(argv[opt], "-K") && opt + 1 < argc && strchr(argv[opt + 1], ',')) {
            r.row_clock_mask = pin_mask(argv[++opt], &r.row_clock_port);
            r.row_reset_mask = pin_mask(strchr(argv[opt], ',') + 1, &r.row_reset_port);
        } else if (!strcmp(argv[opt], "-l") && opt + 1 < argc) {
            load_frames(&r, argv[++opt]);
        } else if (!strcmp(argv[opt], "-w") && opt + 1 < argc) {
            next_frame = strtoull(argv[++opt], NULL, 0);
        } else if (!strcmp(argv[opt], "-i") && opt + 1 < argc) {
            r.byte_gap = strtoull(argv[++opt], NULL, 0);
        } else if (!strcmp(argv[opt], "-P") && opt + 1 < argc) {
            period = strtoull(argv[++opt], NULL, 0);
        } else if (!strcmp(argv[opt], "-u") && opt + 1 < argc) {
            r.link_unit = strtoul(argv[++opt], NULL, 0) % M16C63_NUM_UART;
        } else if (!strcmp(argv[opt], "-S") && opt + 1 < argc) {
            r.cs_port = strtoul(argv[++opt], NULL, 0);
            r.cs_mask = 1u << (strtoul(strchr(argv[opt], ':') + 1, NULL, 0) & 7);
        } else if (!strcmp(argv[opt], "-x") && opt + 1 < argc) {
            link_port = strtoul(argv[++opt], NULL, 0);
        } else if (!strcmp(argv[opt], "-X") && opt + 1 < argc) {
            xin_hz = strtoul(argv[++opt], NULL, 0);
        } else if (!strcmp(argv[opt], "-F") && opt + 1 < argc) {
            frame_bytes = strtoul(argv[++opt], NULL, 0);
        } else if (!strcmp(argv[opt], "-d") && opt + 1 < argc && r.ndump < 8) {
            r.dump_addr[r.ndump] = strtoul(argv[++opt], NULL, 16);
            r.dump_len[r.ndump++] = strtoul(strchr(argv[opt], ':') + 1, NULL, 16);
        } else if (!strcmp(argv[opt], "-s")) {
            r.show_sfr = 1;
        }
    }
    if (argc - opt < 1 || argc - opt > 2 || !(f = fopen(argv[opt], "rb"))) {
        fprintf(stderr, "usage: %s [-c cycles] [-t from:to] [-b pc] [-p port=hex] "
                "[-l frames] [-w cycles] [-i cycles] [-P cycles] [-u unit] [-S port:bit] "
                "[-a channel[/sel]=level] [-m port:bit] [-K port:bit,port:bit] "
                "[-k row:port:bit=0|1] [-x port -F bytes] [-X xin_hz] [-d addr:len] [-s] "
                "image.flat base | image.mot\n", argv[0]);
        return 2;
    }
    if (argc - opt == 2) {
        base = strtoul(argv[opt + 1], NULL, 0);
        len = fread(flash + base, 1, sizeof(flash) - base, f);
    } else {
        memset(flash, 0xFF, sizeof(flash));
        base = load_srec(f, flash, sizeof(flash)) & ~0x3FFu;
        len = sizeof(flash) - base;
    }
    fclose(f);

    r.chip = xin_hz ? m16c65_new(flash + base, base, len, xin_hz, &ops)
                    : m16c63_new(flash + base, base, len, &ops);
    m16c_set_trace(m16c63_cpu(r.chip), trace, from, to);
    m16c_set_break(m16c63_cpu(r.chip), brk);
    if (link_port) {
        why = serve(&r, link_port, frame_bytes);
    }
    while (!link_port && cycles_now(&r) < budget) {
        why = run_slice(&r, SLICE_CYCLES);
        feed_link(&r, period, &next_frame);
        if (why != M16C_STOP_BUDGET) {
            break;
        }
    }
    flush_bursts(&r);
    printf("%llu cycles, stopped: %s\n", (unsigned long long)cycles_now(&r),
           why == M16C_STOP_BUDGET ? "budget" : why == M16C_STOP_WAIT ? "wait" :
           why == M16C_STOP_UNDEF ? "undefined instruction" : "break");
    if (why == M16C_STOP_UNDEF) {
        printf("undefined at %05x\n", m16c_trap_pc(m16c63_cpu(r.chip)));
    }
    printf("pc %05x flg %04x sp %04x r0 %04x r1 %04x r2 %04x r3 %04x a0 %04x "
           "a1 %04x fb %04x sb %04x\n",
           m16c_get_reg(m16c63_cpu(r.chip), M16C_PC),
           m16c_get_reg(m16c63_cpu(r.chip), M16C_FLG),
           m16c_get_reg(m16c63_cpu(r.chip), M16C_SP),
           m16c_get_reg(m16c63_cpu(r.chip), M16C_R0),
           m16c_get_reg(m16c63_cpu(r.chip), M16C_R1),
           m16c_get_reg(m16c63_cpu(r.chip), M16C_R2),
           m16c_get_reg(m16c63_cpu(r.chip), M16C_R3),
           m16c_get_reg(m16c63_cpu(r.chip), M16C_A0),
           m16c_get_reg(m16c63_cpu(r.chip), M16C_A1),
           m16c_get_reg(m16c63_cpu(r.chip), M16C_FB),
           m16c_get_reg(m16c63_cpu(r.chip), M16C_SB));
    for (unsigned d = 0; d < r.ndump; d++) {
        for (uint32_t i = 0; i < r.dump_len[d]; i++) {
            if (i % 16 == 0) {
                printf("%s%05x:", i ? "\n" : "", r.dump_addr[d] + i);
            }
            printf(" %02x", m16c_read(m16c63_cpu(r.chip), r.dump_addr[d] + i, 1));
        }
        printf("\n");
    }
    if (r.show_sfr) {
        top_pcs(&r);
    }
    return 0;
}
