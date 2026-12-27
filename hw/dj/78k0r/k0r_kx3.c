/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 78K0R/KG3 chip model; see k0r_kx3.h. Section and figure numbers are those of
 * the hardware manual U17894EJ9V0UD.
 *
 * Not modelled: the watchdog's own time-out, the timers' other modes and
 * their pins, simplified I2C, serial errors other than overrun, and the clocks
 * a switch of the CPU clock takes.
 */
#include "k0r_kx3.h"
#include <stdlib.h>
#include <string.h>

#define SFR2_BASE   0xF0000u
#define SFR2_SIZE   0x800u
#define MIRROR_BASE 0xF1000u
#define SFR_BASE    0xFFF00u
#define FIH_HZ      8000000u
#define FSUB_HZ     32768u
#define NEVER       UINT64_MAX

enum {
    A_P0 = 0xFFF00, A_PM0 = 0xFFF20, A_EGP0 = 0xFFF38, A_EGN0 = 0xFFF39,
    A_CMC = 0xFFFA0, A_CSC = 0xFFFA1, A_OSTC = 0xFFFA2, A_OSTS = 0xFFFA3,
    A_ADCR = 0xFFF1E, A_ADM = 0xFFF30, A_ADS = 0xFFF31,
    A_DSA = 0xFFFB0, A_DRA = 0xFFFB2, A_DBC = 0xFFFB6, A_DMC = 0xFFFBA, A_DRC = 0xFFFBC,
    A_CKC = 0xFFFA4, A_RESF = 0xFFFA8, A_WDTE = 0xFFFAB,
    A_IF2 = 0xFFFD0, A_IF0 = 0xFFFE0,
    A_MULA = 0xFFFF0, A_MULB = 0xFFFF2, A_MULOH = 0xFFFF4, A_MULOL = 0xFFFF6,
    A_PMC = 0xFFFFE, A_MEM = 0xFFFFF,
    A_PER0 = 0xF00F0, A_PER1 = 0xF00F1,
    A_SAU = 0xF0100, A_TAU = 0xF0180, A_TAU_END = 0xF01C0,
};

/* Offsets in a serial unit's registers and the timer unit's. */
enum {
    S_SSR = 0x00, S_SIR = 0x08, S_SMR = 0x10, S_SCR = 0x18, S_SE = 0x20,
    S_SS = 0x22, S_ST = 0x24, S_SPS = 0x26,
    T_TCR = 0x00, T_TMR = 0x10, T_TE = 0x30, T_TS = 0x32, T_TT = 0x34,
    T_TPS = 0x36,
};

/* Interrupt requests by default priority: number n has the vector 4 + 2n and
 * bit n of IF, MK and PR (tables 17-1 and 17-2). */
enum { IRQ_DMA0 = 11, IRQ_AD = 24, IRQ_COUNT = 41 };
static const uint8_t irq_intp[12] = { 2, 3, 4, 5, 6, 7, 35, 36, 37, 38, 39, 40 };
static const uint8_t irq_serial[8] = { 13, 14, 16, 17, 28, 29, 8, 9 };
static const uint8_t irq_timer[8] = { 20, 21, 22, 23, 31, 32, 33, 34 };
/* The request that starts a DMA channel, by its mode register's lower half
 * (figure 16-4); 0: only the program does. */
static const uint8_t irq_dma_start[16] = { 0, 0, 20, 21, 31, 32, 13, 14, 16, 17, 8, 9, IRQ_AD };

typedef struct serial {
    uint8_t  tx, shift, rx;
    int      tx_full, rx_full, overrun;
    uint64_t done;              /* when the byte is out, NEVER if idle     */
} serial;

typedef struct timer {
    uint64_t next;              /* when it reaches the end, NEVER if idle  */
    uint16_t held;              /* TCR while stopped                       */
} timer;

struct k0r_kx3 {
    k0r_kx3_cfg cfg;
    k0r_core   *core;
    uint8_t    *flash, *ram;
    uint8_t     sfr[0x100], sfr2[SFR2_SIZE];
    serial      ser[8];
    timer       tim[8];
    uint64_t    ad_done;        /* when the conversion ends, NEVER if idle */
    int         dma_asked[2];   /* one start is kept, not more (16.5.6)    */
    unsigned    intp;           /* pin levels                              */
    int         cmc_written, reset_pending;
    unsigned    self_resets;
    uint32_t    fclk;
    uint64_t    base_clocks, base_ns;   /* where fclk last changed         */
    uint64_t    osc_start;      /* ns, NEVER while X1 stands still         */
};

static uint8_t *cell(k0r_kx3 *k, uint32_t addr)
{
    return addr >= SFR_BASE ? &k->sfr[addr - SFR_BASE] : &k->sfr2[addr - SFR2_BASE];
}

static uint16_t get16(k0r_kx3 *k, uint32_t addr)
{
    const uint8_t *p = cell(k, addr);

    return p[0] | p[1] << 8;
}

static void put(k0r_kx3 *k, uint32_t addr, uint32_t val, unsigned size)
{
    uint8_t *p = cell(k, addr);

    p[0] = val;
    if (size == 2) {
        p[1] = val >> 8;
    }
}

static void note(k0r_kx3 *k, uint32_t addr, uint32_t val, int is_write)
{
    if (k->cfg.note) {
        k->cfg.note(k->cfg.opaque, addr, val, is_write);
    }
}

/* n * mul / div without overflow for the values used here. */
static uint64_t scale(uint64_t n, uint32_t mul, uint32_t div)
{
    return n / div * mul + n % div * mul / div;
}

/* ---- interrupts (chapter 17) ---- */

/* The five register sets lie alike: numbers 0-31 at the first address, 32-40
 * at the second. */
static int flag(k0r_kx3 *k, uint32_t low, uint32_t high, unsigned n)
{
    uint32_t addr = n < 32 ? low + n / 8 : high + (n - 32) / 8;

    return *cell(k, addr) >> (n % 8) & 1;
}

static uint8_t *request_byte(k0r_kx3 *k, unsigned n)
{
    return cell(k, n < 32 ? A_IF0 + n / 8 : A_IF2 + (n - 32) / 8);
}

static void update_irq(k0r_kx3 *k)
{
    int best = -1;
    unsigned best_level = 4;

    for (unsigned n = 0; n < IRQ_COUNT; n++) {
        unsigned level;

        if (!flag(k, 0xFFFE0, 0xFFFD0, n) || flag(k, 0xFFFE4, 0xFFFD4, n)) {
            continue;
        }
        level = flag(k, 0xFFFE8, 0xFFFD8, n) | flag(k, 0xFFFEC, 0xFFFDC, n) << 1;
        if (level < best_level) {
            best = n;
            best_level = level;
        }
    }
    k0r_set_irq(k->core, best < 0 ? -1 : 4 + 2 * best, best_level);
}

static void request(k0r_kx3 *k, unsigned n)
{
    for (unsigned c = 0; c < 2; c++) {
        if (irq_dma_start[*cell(k, A_DMC + c) & 15] == n && (*cell(k, A_DRC + c) & 0x81) == 0x81) {
            k->dma_asked[c] = 1;
        }
    }
    *request_byte(k, n) |= 1u << (n % 8);
    update_irq(k);
}

static void acknowledge(void *opaque, unsigned vec)
{
    k0r_kx3 *k = opaque;
    unsigned n = (vec - 4) / 2;

    *request_byte(k, n) &= ~(1u << (n % 8));
    update_irq(k);
}

void k0r_kx3_intp(k0r_kx3 *k, unsigned n, int level)
{
    int was = k->intp >> n & 1;
    uint32_t edge = (level ? A_EGP0 : A_EGN0) + (n >= 8 ? 2 : 0);

    k->intp = (k->intp & ~(1u << n)) | (unsigned)!!level << n;
    if (was != !!level && (*cell(k, edge) >> (n % 8) & 1)) {
        request(k, irq_intp[n]);
    }
}

/* ---- clock generator (chapter 6) ---- */

uint32_t k0r_kx3_fclk(const k0r_kx3 *k)
{
    return k->fclk;
}

uint64_t k0r_kx3_ns(const k0r_kx3 *k)
{
    return k->base_ns + scale(k0r_clocks(k->core) - k->base_clocks, 1000000000, k->fclk);
}

static void set_fclk(k0r_kx3 *k)
{
    uint8_t ckc = *cell(k, A_CKC);
    uint32_t hz = FIH_HZ;

    if (ckc & 0x10 && k->cfg.fx) {
        hz = k->cfg.fx;
    }
    hz >>= (ckc & 7) > 5 ? 5 : ckc & 7;
    if (ckc & 0x40) {
        hz = FSUB_HZ / 2;
    }
    k->base_ns = k0r_kx3_ns(k);
    k->base_clocks = k0r_clocks(k->core);
    k->fclk = hz;
}

static void update_osc(k0r_kx3 *k)
{
    int on = (*cell(k, A_CMC) & 0xC0) == 0x40 && !(*cell(k, A_CSC) & 0x80) && k->cfg.fx;

    if (!on) {
        k->osc_start = NEVER;
    } else if (k->osc_start == NEVER) {
        k->osc_start = k0r_kx3_ns(k);
    }
}

/* One bit from the top for each time passed, up to the one OSTS selects. */
static uint8_t stabilization(k0r_kx3 *k)
{
    static const uint8_t power[8] = { 8, 9, 10, 11, 13, 15, 17, 18 };
    unsigned last = *cell(k, A_OSTS) & 7;
    uint8_t bits = 0;
    uint64_t ticks;

    if (k->osc_start == NEVER) {
        return 0;
    }
    ticks = scale(k0r_kx3_ns(k) - k->osc_start, k->cfg.fx, 1000000000);
    for (unsigned i = 0; i <= last; i++) {
        if (ticks >> power[i]) {
            bits |= 0x80 >> i;
        }
    }
    return bits;
}

/* ---- timer array unit (chapter 7) ---- */

static uint32_t tdr_addr(unsigned ch)
{
    return ch < 2 ? 0xFFF18 + 2 * ch : 0xFFF64 + 2 * (ch - 2);
}

static uint64_t timer_div(k0r_kx3 *k, unsigned ch)
{
    unsigned tps = get16(k, A_TAU + T_TPS);
    int ck1 = get16(k, A_TAU + T_TMR + 2 * ch) >> 15;

    return 1ull << (ck1 ? tps >> 4 & 15 : tps & 15);
}

static uint16_t timer_count(k0r_kx3 *k, unsigned ch)
{
    const timer *t = &k->tim[ch];
    uint64_t left, now = k0r_clocks(k->core);
    uint16_t top = get16(k, tdr_addr(ch));

    if (t->next == NEVER) {
        return t->held;
    }
    left = t->next > now ? (t->next - now - 1) / timer_div(k, ch) : 0;
    return left > top ? top : left;
}

/* The first count clock loads TDR, the ones behind it count down (7.3 (6)
 * (a)); the request comes TDR + 1 count clocks after the load. */
static void timer_start(k0r_kx3 *k, unsigned ch)
{
    uint32_t mode_addr = A_TAU + T_TMR + 2 * ch;
    uint16_t mode = get16(k, mode_addr);

    *cell(k, A_TAU + T_TE) |= 1u << ch;
    if (mode & 0x1F0E) {
        note(k, mode_addr, mode, 1);
        return;
    }
    k->tim[ch].next = k0r_clocks(k->core) +
                      (get16(k, tdr_addr(ch)) + 2ull) * timer_div(k, ch);
    if (mode & 1) {
        request(k, irq_timer[ch]);
    }
}

static void timer_stop(k0r_kx3 *k, unsigned ch)
{
    k->tim[ch].held = timer_count(k, ch);
    k->tim[ch].next = NEVER;
    *cell(k, A_TAU + T_TE) &= ~(1u << ch);
}

static void timer_end(k0r_kx3 *k, unsigned ch)
{
    k->tim[ch].next += (get16(k, tdr_addr(ch)) + 1ull) * timer_div(k, ch);
    request(k, irq_timer[ch]);
}

static uint32_t tau_read(k0r_kx3 *k, uint32_t addr)
{
    unsigned off = addr - A_TAU;

    return off < T_TMR ? timer_count(k, off / 2) : get16(k, addr);
}

static void tau_write(k0r_kx3 *k, uint32_t addr, uint32_t val, unsigned size)
{
    unsigned off = addr - A_TAU;

    if (off < T_TMR || off == T_TE) {
        return;
    }
    if (off != T_TS && off != T_TT) {
        put(k, addr, val, size);
        return;
    }
    for (unsigned ch = 0; ch < 8; ch++) {
        if (val >> ch & 1) {
            off == T_TS ? timer_start(k, ch) : timer_stop(k, ch);
        }
    }
    k0r_yield(k->core);
}

/* ---- serial array units (chapter 13) ---- */

static uint32_t sau_reg(unsigned ch, unsigned off)
{
    return A_SAU + (ch >> 2) * 0x40 + off;
}

static uint16_t channel_reg(k0r_kx3 *k, unsigned ch, unsigned off)
{
    return get16(k, sau_reg(ch, off + 2 * (ch & 3)));
}

static int serial_enabled(k0r_kx3 *k, unsigned ch)
{
    return *cell(k, sau_reg(ch, S_SE)) >> (ch & 3) & 1;
}

static uint32_t sdr_addr(unsigned ch)
{
    static const uint8_t at[8] = { 0x10, 0x12, 0x44, 0x46, 0x48, 0x4A, 0x14, 0x16 };

    return SFR_BASE + at[ch];
}

static int sdr_channel(uint32_t addr)
{
    for (int ch = 0; ch < 8; ch++) {
        if ((addr & ~1u) == sdr_addr(ch)) {
            return ch;
        }
    }
    return -1;
}

/* Clocks for one frame: bits times the operation clock's divisions. */
static uint64_t frame_clocks(k0r_kx3 *k, unsigned ch)
{
    uint16_t smr = channel_reg(k, ch, S_SMR), scr = channel_reg(k, ch, S_SCR);
    unsigned sps = *cell(k, sau_reg(ch, S_SPS));
    unsigned power = smr >> 15 ? sps >> 4 : sps & 15;
    unsigned bits = (scr & 7) + 1;

    if ((smr >> 1 & 3) == 1) {
        bits += 1 + (scr >> 8 & 3 ? 1 : 0) + (scr >> 4 & 3);
    }
    if (power > 11) {           /* clocked by a timer's request */
        note(k, sau_reg(ch, S_SPS), sps, 1);
        power = 11;
    }
    return (uint64_t)bits * 2 * ((get16(k, sdr_addr(ch)) >> 9) + 1) << power;
}

static void serial_shift(k0r_kx3 *k, unsigned ch)
{
    serial *s = &k->ser[ch];

    s->shift = s->tx;
    s->tx_full = 0;
    s->done = k0r_clocks(k->core) + frame_clocks(k, ch);
    if (channel_reg(k, ch, S_SMR) & 1) {
        request(k, irq_serial[ch]);     /* buffer empty */
    }
}

static void serial_receive(k0r_kx3 *k, unsigned ch, uint8_t val)
{
    serial *s = &k->ser[ch];

    s->overrun |= s->rx_full;
    s->rx = val;
    s->rx_full = 1;
}

static void serial_done(k0r_kx3 *k, unsigned ch)
{
    serial *s = &k->ser[ch];
    uint16_t smr = channel_reg(k, ch, S_SMR), scr = channel_reg(k, ch, S_SCR);
    uint8_t in = 0xFF;

    s->done = NEVER;
    if (k->cfg.serial) {
        in = k->cfg.serial(k->cfg.opaque, ch, s->shift);
    }
    if (!(smr & 6) && scr & 0x4000) {
        serial_receive(k, ch, in);
    }
    if (!(smr & 1)) {
        request(k, irq_serial[ch]);     /* transfer end */
    }
    if (s->tx_full) {
        serial_shift(k, ch);
    }
}

/* Stopped, SDR is the divisor's register and a byte clears it (13.3 (5)). In
 * operation its lower half is the buffer. */
static void sdr_write(k0r_kx3 *k, unsigned ch, uint32_t val, unsigned size)
{
    serial *s = &k->ser[ch];
    uint16_t smr = channel_reg(k, ch, S_SMR), scr = channel_reg(k, ch, S_SCR);

    if (!serial_enabled(k, ch)) {
        put(k, sdr_addr(ch), size == 2 ? val & 0xFE00 : 0, 2);
        return;
    }
    if (smr & 4 || !(scr & 0xC000)) {
        note(k, sdr_addr(ch), val, 1);
        return;
    }
    s->overrun |= s->tx_full;
    s->tx = val;
    s->tx_full = 1;
    if (!(smr & 0x4000) && s->done == NEVER) {
        serial_shift(k, ch);
    }
    k0r_yield(k->core);
}

static uint32_t sdr_read(k0r_kx3 *k, unsigned ch)
{
    if (!serial_enabled(k, ch)) {
        return get16(k, sdr_addr(ch));
    }
    k->ser[ch].rx_full = 0;
    return k->ser[ch].rx;
}

int k0r_kx3_serial_in(k0r_kx3 *k, unsigned ch, uint8_t val)
{
    serial *s = &k->ser[ch];
    uint16_t smr = channel_reg(k, ch, S_SMR), scr = channel_reg(k, ch, S_SCR);
    int out = -1;

    if (!serial_enabled(k, ch) || (!(smr & 0x4000) && (smr & 6) != 2)) {
        return -1;
    }
    if (smr & 0x4000 && scr & 0x8000) {
        s->overrun |= !s->tx_full;
        s->tx_full = 0;
        out = s->tx;
    }
    if (scr & 0x4000) {
        serial_receive(k, ch, val);
    }
    request(k, irq_serial[ch]);
    return out;
}

static void serial_enable(k0r_kx3 *k, unsigned ch, int on)
{
    serial *s = &k->ser[ch];
    uint8_t *se = cell(k, sau_reg(ch, S_SE));

    s->tx_full = s->rx_full = 0;
    s->done = NEVER;
    *se = (*se & ~(1u << (ch & 3))) | (unsigned)on << (ch & 3);
}

static uint32_t sau_read(k0r_kx3 *k, uint32_t addr)
{
    unsigned off = addr & 0x3E, ch = (addr >> 4 & 4) | (off >> 1 & 3);

    if (off < S_SIR) {
        const serial *s = &k->ser[ch];

        return (s->done != NEVER) << 6 | (s->tx_full || s->rx_full) << 5 | s->overrun;
    }
    return get16(k, addr & ~1u);
}

static void sau_write(k0r_kx3 *k, uint32_t addr, uint32_t val, unsigned size)
{
    unsigned off = addr & 0x3F, unit = addr >> 4 & 4;

    if (off < S_SIR || off == S_SE) {
        return;
    }
    if (off < S_SMR) {
        if (val & 1) {
            k->ser[unit | (off >> 1 & 3)].overrun = 0;
        }
        return;
    }
    if (off != S_SS && off != S_ST) {
        put(k, addr, val, size);
        return;
    }
    for (unsigned n = 0; n < 4; n++) {
        if (val >> n & 1) {
            serial_enable(k, unit | n, off == S_SS);
        }
    }
    k0r_yield(k->core);
}

/* ---- A/D converter (chapter 11) ---- */

/* Table 11-3; 0 for a setting it prohibits. */
static unsigned conversion_clocks(uint8_t adm)
{
    static const uint8_t div[8] = { 12, 8, 6, 4, 3, 2, 0, 1 };

    return adm & 4 ? 0 : div[adm >> 3 & 7] * (adm & 2 ? 40 : 22);
}

/* A write to ADM or ADS begins a new conversion, or none (figure 11-6). */
static void ad_start(k0r_kx3 *k)
{
    uint8_t adm = *cell(k, A_ADM);
    unsigned clocks = conversion_clocks(adm);

    k->ad_done = NEVER;
    if (adm & 0x80) {
        if (clocks) {
            k->ad_done = k0r_clocks(k->core) + clocks;
        } else {
            note(k, A_ADM, adm, 1);
        }
    }
    k0r_yield(k->core);
}

/* The result is there, and the next conversion of the same input begins. */
static void ad_end(k0r_kx3 *k)
{
    unsigned level = 0;

    if (k->cfg.analog) {
        level = k->cfg.analog(k->cfg.opaque, *cell(k, A_ADS) & 15) & 0x3FF;
    }
    put(k, A_ADCR, level << 6, 2);
    k->ad_done += conversion_clocks(*cell(k, A_ADM));
    request(k, IRQ_AD);
}

/* ---- DMA (chapter 16) ---- */

static uint32_t bus_read(void *opaque, uint32_t addr, unsigned size);
static void bus_write(void *opaque, uint32_t addr, uint32_t val, unsigned size);

/* One transfer between a register and the RAM, during which the CPU stands
 * still. */
static void dma_transfer(k0r_kx3 *k, unsigned c)
{
    uint8_t dmc = *cell(k, A_DMC + c);
    unsigned size = dmc & 0x20 ? 2 : 1;
    uint32_t sfr = SFR_BASE + (*cell(k, A_DSA + c) & ~(size - 1));
    uint16_t ram = get16(k, A_DRA + 2 * c) & ~(size - 1);
    uint16_t count = (get16(k, A_DBC + 2 * c) - 1) & 0x3FF;
    uint32_t at = 0xF0000u + ram - (SFR_BASE - k->cfg.ram_size);

    if (at + size > k->cfg.ram_size) {
        note(k, A_DRA + 2 * c, ram, 1);
    } else if (dmc & 0x40) {
        bus_write(k, sfr, k->ram[at] | (size == 2 ? k->ram[at + 1] << 8 : 0), size);
    } else {
        uint32_t val = bus_read(k, sfr, size);

        k->ram[at] = val;
        if (size == 2) {
            k->ram[at + 1] = val >> 8;
        }
    }
    put(k, A_DRA + 2 * c, ram + size, 2);
    put(k, A_DBC + 2 * c, count, 2);
    k0r_skip_clocks(k->core, 2);
    if (!count) {
        *cell(k, A_DRC + c) &= ~1u;
        request(k, IRQ_DMA0 + c);
    }
}

/* What was asked for, channel 0 first. */
static void dma_run(k0r_kx3 *k)
{
    for (unsigned c = 0; c < 2; c++) {
        if (k->dma_asked[c] && !(*cell(k, A_DMC + c) & 0x10)) {
            k->dma_asked[c] = 0;
            dma_transfer(k, c);
            c = -1;
        }
    }
}

static void dma_write(k0r_kx3 *k, uint32_t addr, uint8_t val)
{
    unsigned c = addr & 1;
    uint8_t *drc = cell(k, A_DRC + c);

    if (addr >= A_DRC) {
        *drc = val & (val & 0x80 ? 0x81 : 0x80);
        if (*drc != 0x81) {
            k->dma_asked[c] = 0;
        }
        return;
    }
    *cell(k, addr) = val & 0x7F;
    if (val & 0x80 && *drc == 0x81) {
        k->dma_asked[c] = 1;
    }
    k0r_yield(k->core);
}

/* ---- registers ---- */

/* Back to the values after reset; the registers from lo up to hi. */
static void reset_registers(k0r_kx3 *k, uint32_t lo, uint32_t hi)
{
    for (uint32_t a = lo; a < hi; a++) {
        *cell(k, a) = k0r_kx3_sfr_reset(a);
    }
}

static void reset_timers(k0r_kx3 *k)
{
    reset_registers(k, A_TAU, A_TAU_END);
    for (unsigned ch = 0; ch < 8; ch++) {
        k->tim[ch] = (timer){ NEVER, 0xFFFF };
        put(k, tdr_addr(ch), 0, 2);
    }
}

static void reset_serial(k0r_kx3 *k, unsigned unit)
{
    reset_registers(k, A_SAU + unit * 0x40, A_SAU + unit * 0x40 + 0x40);
    for (unsigned ch = unit * 4; ch < unit * 4 + 4; ch++) {
        k->ser[ch] = (serial){ .done = NEVER };
        put(k, sdr_addr(ch), 0, 2);
    }
}

/* PER0's bit for the unit a register belongs to, 0 for none: without its
 * clock the unit is in reset and takes no writes. */
static uint8_t clock_enable(uint32_t addr)
{
    int ch = sdr_channel(addr);

    if (ch >= 0) {
        return ch < 4 ? 0x04 : 0x08;
    }
    if (addr >= A_SAU && addr < A_TAU) {
        return addr < A_SAU + 0x40 ? 0x04 : 0x08;
    }
    if (addr == A_ADM || addr == A_ADS) {
        return 0x20;
    }
    if ((addr >= A_TAU && addr < A_TAU_END) || (addr >= 0xFFF18 && addr < 0xFFF1C) ||
        (addr >= 0xFFF64 && addr < 0xFFF70)) {
        return 0x01;
    }
    return 0;
}

/* Registers that only keep their value here, though the chip does something
 * with them that a program would notice. */
static int is_unmodelled(uint32_t addr)
{
    switch (addr) {
    case 0xFFF1C ... 0xFFF1D:   /* D/A output               */
    case 0xFFF32:               /* D/A control              */
    case 0xFFF37:               /* key interrupt            */
    case 0xFFF50 ... 0xFFF56:   /* IIC0                     */
    case 0xFFF90 ... 0xFFF9F:   /* real-time counter        */
    case 0xFFFA5 ... 0xFFFA6:   /* clock output, buzzer     */
    case 0xFFFA9 ... 0xFFFAA:   /* low-voltage detector     */
    case 0xFFFBE ... 0xFFFBF:   /* flash control            */
    case 0xFFFC0 ... 0xFFFC4:   /* flash self-programming   */
    case 0xF00FE:               /* BCD correction           */
        return 1;
    }
    return !k0r_kx3_sfr_name(addr);
}

static void map_mirror(k0r_kx3 *k)
{
    uint32_t from = *cell(k, A_PMC) & 1 && k->cfg.flash_size > 0x10000 ? 0x10000 : 0;

    k0r_map_rom(k->core, MIRROR_BASE, SFR_BASE - k->cfg.ram_size - MIRROR_BASE,
                k->flash + from + (MIRROR_BASE & 0xFFFF));
}

/* P121 to P124 are inputs only, P130 an output only (4.2.11, 4.2.12). */
static uint8_t port_mode(k0r_kx3 *k, unsigned port)
{
    uint8_t mode = *cell(k, A_PM0 + port);

    return port == 12 ? mode | 0x1E : port == 13 ? mode & ~1u : mode;
}

static uint8_t port_read(k0r_kx3 *k, unsigned port)
{
    uint8_t mode = port_mode(k, port), latch = *cell(k, A_P0 + port);
    uint8_t pins = k->cfg.port_in && mode ? k->cfg.port_in(k->cfg.opaque, port) : 0xFF;

    return (pins & mode) | (latch & ~mode);
}

static uint8_t byte_read(k0r_kx3 *k, uint32_t addr)
{
    if (addr >= A_P0 && addr < A_P0 + K0R_KX3_PORTS) {
        return port_read(k, addr - A_P0);
    }
    switch (addr) {
    case A_OSTC:
        return stabilization(k);
    case A_MULOH: case A_MULOH + 1: case A_MULOL: case A_MULOL + 1: {
        uint32_t product = (uint32_t)get16(k, A_MULA) * get16(k, A_MULB);

        return (addr < A_MULOL ? product >> 16 : product) >> (addr & 1 ? 8 : 0);
    }
    }
    if (is_unmodelled(addr)) {
        note(k, addr, 0, 0);
    }
    return *cell(k, addr);
}

static void byte_write(k0r_kx3 *k, uint32_t addr, uint8_t val)
{
    uint8_t *p = cell(k, addr), old = *p;

    if ((addr >= A_P0 && addr < A_P0 + K0R_KX3_PORTS) ||
        (addr >= A_PM0 && addr < A_PM0 + K0R_KX3_PORTS)) {
        unsigned port = addr & 0xF;

        *p = val;
        if (k->cfg.port_out) {
            k->cfg.port_out(k->cfg.opaque, port, *cell(k, A_P0 + port), port_mode(k, port));
        }
        return;
    }
    switch (addr) {
    case 0xFFFD0 ... 0xFFFDF: case 0xFFFE0 ... 0xFFFEF:
        *p = val;
        update_irq(k);
        k0r_hold_irq(k->core);
        return;
    case A_CMC:                 /* takes one write after reset */
        if (!k->cmc_written) {
            k->cmc_written = 1;
            *p = val;
            update_osc(k);
        }
        return;
    case A_CSC:
        *p = val;
        update_osc(k);
        return;
    case A_ADM: case A_ADS:
        *p = val;
        ad_start(k);
        return;
    case A_DMC: case A_DMC + 1: case A_DRC: case A_DRC + 1:
        dma_write(k, addr, val);
        return;
    case A_ADCR: case A_ADCR + 1:
    case A_OSTC: case A_RESF:
    case A_MULOH: case A_MULOH + 1: case A_MULOL: case A_MULOL + 1:
        return;
    case A_CKC:                 /* CLS and MCS follow CSS and MCM0 */
        *p = (val & 0x5F) | (val & 0x50) << 1;
        set_fclk(k);
        return;
    case A_WDTE:
        if (val != 0xAC) {
            k->reset_pending = 1;
            k0r_yield(k->core);
        }
        return;
    case A_PER0:
        *p = val;
        if (old & ~val & 0x01) {
            reset_timers(k);
        }
        if (old & ~val & 0x04) {
            reset_serial(k, 0);
        }
        if (old & ~val & 0x08) {
            reset_serial(k, 1);
        }
        if (old & ~val & 0x20) {
            reset_registers(k, A_ADM, A_ADS + 1);
            put(k, A_ADCR, 0, 2);
            k->ad_done = NEVER;
        }
        return;
    case A_PER1:
        *p = val;
        if (!(val & 1)) {
            *cell(k, A_MEM) = 0;
        }
        return;
    case A_MEM:
        if (*cell(k, A_PER1) & 1) {
            *p = val;
        }
        return;
    case A_PMC:
        *p = val & 1;
        map_mirror(k);
        return;
    }
    if (is_unmodelled(addr)) {
        note(k, addr, val, 1);
    }
    *p = val;
}

/* ---- the core's bus ---- */

/* Behind the flash, as far as MEM's address pins go (figure 5-1); an access
 * takes at least so many clocks more (5.4). */
static int external(k0r_kx3 *k, uint32_t addr)
{
    static const uint32_t reach[4] = { 0x100, 0x1000, 0x10000, 0xEE000 };
    static const uint8_t waits[4] = { 3, 5, 7, 9 };
    uint8_t mem = *cell(k, A_MEM);

    if (!(mem & 0x80) || addr < k->cfg.flash_size || addr >= 0xEE000 ||
        addr - k->cfg.flash_size >= reach[mem & 3]) {
        return 0;
    }
    k0r_skip_clocks(k->core, waits[mem >> 4 & 3]);
    return 1;
}

static int is_register(uint32_t addr)
{
    return addr >= SFR_BASE || (addr >= SFR2_BASE && addr < SFR2_BASE + SFR2_SIZE);
}

static uint32_t bus_read(void *opaque, uint32_t addr, unsigned size)
{
    k0r_kx3 *k = opaque;
    int ch = sdr_channel(addr);

    if (!is_register(addr)) {
        if (external(k, addr) && k->cfg.ext_read) {
            return k->cfg.ext_read(k->cfg.opaque, addr, size);
        }
        note(k, addr, 0, 0);
        return size == 2 ? 0xFFFF : 0xFF;
    }
    if (ch >= 0 || (addr >= A_SAU && addr < A_TAU_END)) {
        uint32_t val = ch >= 0 ? sdr_read(k, ch) :
                       addr < A_TAU ? sau_read(k, addr) : tau_read(k, addr & ~1u);

        return size == 1 && addr & 1 ? val >> 8 : val;
    }
    return size == 1 ? byte_read(k, addr) :
           byte_read(k, addr) | (uint32_t)byte_read(k, addr + 1) << 8;
}

static void bus_write(void *opaque, uint32_t addr, uint32_t val, unsigned size)
{
    k0r_kx3 *k = opaque;
    int ch = sdr_channel(addr);
    uint8_t enable;

    if (!is_register(addr)) {
        if (external(k, addr) && k->cfg.ext_write) {
            k->cfg.ext_write(k->cfg.opaque, addr, val, size);
        } else {
            note(k, addr, val, 1);
        }
        return;
    }
    enable = clock_enable(addr);
    if (enable && !(*cell(k, A_PER0) & enable)) {
        note(k, addr, val, 1);
    } else if (ch >= 0) {
        sdr_write(k, ch, val, size);
    } else if (addr >= A_SAU && addr < A_TAU) {
        sau_write(k, addr, val, size);
    } else if (addr >= A_TAU && addr < A_TAU_END) {
        tau_write(k, addr, val, size);
    } else {
        byte_write(k, addr, val);
        if (size == 2) {
            byte_write(k, addr + 1, val >> 8);
        }
    }
}

/* ---- running ---- */

static void reset_chip(k0r_kx3 *k, uint8_t cause)
{
    reset_registers(k, SFR2_BASE, SFR2_BASE + SFR2_SIZE);
    reset_registers(k, SFR_BASE, SFR_BASE + 0x100);
    reset_timers(k);
    reset_serial(k, 0);
    reset_serial(k, 1);
    *cell(k, A_RESF) = cause;
    k->cmc_written = 0;
    k->reset_pending = 0;
    k->osc_start = k->ad_done = NEVER;
    k->dma_asked[0] = k->dma_asked[1] = 0;
    set_fclk(k);
    map_mirror(k);
    k0r_reset(k->core);
}

void k0r_kx3_reset(k0r_kx3 *k)
{
    reset_chip(k, 0);
    k->base_ns = 0;
    k->self_resets = 0;
}

unsigned k0r_kx3_self_resets(const k0r_kx3 *k)
{
    return k->self_resets;
}

static uint64_t next_event(const k0r_kx3 *k)
{
    uint64_t t = k->ad_done;

    for (unsigned i = 0; i < 8; i++) {
        t = k->tim[i].next < t ? k->tim[i].next : t;
        t = k->ser[i].done < t ? k->ser[i].done : t;
    }
    return t;
}

static void do_events(k0r_kx3 *k)
{
    uint64_t now = k0r_clocks(k->core);

    for (unsigned i = 0; i < 8; i++) {
        while (k->tim[i].next <= now) {
            timer_end(k, i);
        }
        if (k->ser[i].done <= now) {
            serial_done(k, i);
        }
    }
    if (k->ad_done <= now) {
        ad_end(k);
    }
}

k0r_stop k0r_kx3_run(k0r_kx3 *k, uint64_t until)
{
    while (k0r_clocks(k->core) < until) {
        uint64_t event, now;
        k0r_stop why;

        dma_run(k);
        event = next_event(k);
        event = event < until ? event : until;
        k0r_set_deadline(k->core, event);
        why = k0r_step(k->core, UINT64_MAX, NULL);
        if (k->reset_pending) {
            k->self_resets++;
            reset_chip(k, 0x10);
            continue;
        }
        now = k0r_clocks(k->core);
        if (why == K0R_STOP_HALT && now < event) {
            k0r_skip_clocks(k->core, event - now);
        } else if (why != K0R_STOP_BUDGET && why != K0R_STOP_HALT) {
            return why;
        }
        do_events(k);
    }
    return K0R_STOP_BUDGET;
}

k0r_core *k0r_kx3_core(k0r_kx3 *k)
{
    return k->core;
}

k0r_kx3 *k0r_kx3_new(const k0r_kx3_cfg *cfg)
{
    k0r_kx3 *k = calloc(1, sizeof(*k));
    k0r_bus bus = { k, bus_read, bus_write, acknowledge };
    uint32_t len = cfg->flash_len < cfg->flash_size ? cfg->flash_len : cfg->flash_size;

    k->cfg = *cfg;
    k->core = k0r_new(&bus);
    k->flash = malloc(cfg->flash_size);
    memset(k->flash, 0xFF, cfg->flash_size);
    memcpy(k->flash, cfg->flash, len);
    k->ram = calloc(1, cfg->ram_size);
    k->fclk = FIH_HZ / 2;
    k->intp = 0xFFF;
    k0r_map_rom(k->core, 0, cfg->flash_size, k->flash);
    k0r_map_ram(k->core, SFR_BASE - cfg->ram_size, cfg->ram_size, k->ram);
    k0r_kx3_reset(k);
    return k;
}

void k0r_kx3_free(k0r_kx3 *k)
{
    k0r_free(k->core);
    free(k->flash);
    free(k->ram);
    free(k);
}
