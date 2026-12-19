/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "dsp_host.h"
#include "cdj_getenv.h"
#include "dsp_edma3.h"
#include "dsp_audio_out.h"
/*
 * The CDJ-2000NXS's DSP: a C674x (C6747 class) that MAIN boots and feeds
 * through its host port (UHPI). The C674x instruction set is a subset of the
 * C66x's, so the project's C66x core runs it; this file is the chip around
 * that core as far as the boot needs it.
 *
 * MAIN's side, its area 3: four 32-bit registers 256 KiB apart --
 *   +0x00000 HPIC  control (HWOB, DSPINT, HINT, HRDY)
 *   +0x40000 HPIA  the DSP address the next data access goes to
 *   +0x80000 HPID  data, HPIA advancing by 4 after each access
 *   +0xC0000 HPID  data, HPIA left alone
 * The HPI bus is 16 bits wide, so each 32-bit access is two half-word cycles
 * and a register write carries the same half-word twice (HPIC 0x00010001).
 *
 * The boot, as the firmware does it: MAIN writes the first image into L2 at
 * 0x11801DA0 and its entry into the boot word at 0x11800000, then sets
 * DSPINT, which starts the DSP there. That image is a resident loader: it
 * clears a mailbox at 0x1183FFF0/F4, then takes the second image in 32 KiB
 * chunks through a window at 0x11837800, copying each to SDRAM at 0xC0000000.
 * The loader takes its orders on two GPIO pins (bank 4/5 bits 5 and 2, read
 * by 0x118027EC) and answers each by raising HINT (0x11802918); it never
 * writes a GPIO output. The handshake itself is in dsp_host.c.
 *
 * Unmodelled DSP bus addresses read 0; the busiest are listed at exit.
 *
 *   CDJ_C6747_MHZ=<n>       DSP clock (default 300)
 *   CDJ_C6747=0             no core: the host port is plain memory
 *   CDJ_C6X_RECORD=<path>   record what the core receives, for c6xreplay
 *   CDJ_NXS_DSP_EVENTS=<path> append the NXS host-port JSON-lines transcript
 *   CDJ_C6747_IDLE=<head>:<stack_lo>:<stack_hi>[:<reads>]  the busy-wait
 *                           loop the core skips (c66x_set_idle_loop); it
 *                           is in the firmware's DSP program, so the
 *                           launcher finds it there and the board has none
 *   CDJ_C6747_STALL_MS=<n>  freeze the core, its EDMA and its timer once the
 *                           virtual clock passes n ms (dsp_host.c), as a
 *                           crashed DSP program: a test hook
 *   CDJ_C6747_SDRAM_MIB=<n> the SDRAM's size in MiB, 32 or 64, in place
 *                           of the board's (cdj_c6747_set_sdram_size)
 *   CDJ_HPI_DUMP=<dir>      at exit, save each run of host-port writes as
 *                           <dir>/hpi_<addr>.bin, and L2 and the first MiB
 *                           of SDRAM as <dir>/l2.bin and <dir>/sdram.bin
 */

#define L2_BASE         0x11800000u
#define L2_ALIAS        0x00800000u
#define L2_SIZE         (256 * KiB)
#define L1P_BASE        0x11E00000u
#define L1D_BASE        0x11F00000u
#define L1_SIZE         (32 * KiB)
#define SHRAM_BASE      0x80000000u
#define SHRAM_SIZE      (128 * KiB)
/* EMIFB's SDRAM: 64 MiB on the CDJ-2000NXS and the XDJ-1000MK2, 32 MiB on the
 * XDJ-700 (stock 1.15 sets SDCR 0x00814621 and clears exactly 32 MiB). The
 * chip decodes the window's address bits above the part's size to nothing,
 * so a smaller part shows again above itself: on the XDJ-700, 0xC2000000 is
 * 0xC0000000. Modelled over the first 64 MiB of the window. */
#define SDRAM_BASE      0xC0000000u
#define SDRAM_WINDOW    (64 * MiB)
#define SDRAM_SIZE      (64 * MiB)

/* MAIN's DSPINT is INT15: the application maps event 0x22 there (INTMUX3 =
 * 0x220E0D0C) and enables INT4, INT8 and INT15. With the line left unwired
 * MAIN's mailbox poll never gets an answer and the deck shows E-8302. */
#define DSPINT_IRQ      15
#define EDMA_IRQ        8

/* MAIN's data accesses to the core's RAM never wait for a slice (see
 * cdj_dsp_host_write_word), so slices can be long: the compiled module pays a
 * fixed cost to enter and leave each one. */
#define C6747_SLICE_CYCLES 8000

#define BOOT_WORD       0x11800000u
#define UHPI_BASE       0x01E10000u
#define UHPI_HPIC       (UHPI_BASE + 0x30)

/* GPIO: five bank pairs, 0x28 apart from +0x10. */
#define GPIO_BASE       0x01E26000u
#define GPIO_PAIRS      5
#define GPIO_DIR        0x00            /* 1 = input */
#define GPIO_OUT        0x04
#define GPIO_SET        0x08
#define GPIO_CLR        0x0C
#define GPIO_IN         0x10
#define GPIO_CMD_PAIR   2               /* banks 4/5 */
#define GPIO_CMD_BIT0   (1u << 5)       /* MAIN's command bit 0 */
#define GPIO_CMD_BIT1   (1u << 2)       /* MAIN's command bit 1 */

#define MCASP_BASE      0x01D00000u
#define MCASP_STRIDE    0x4000
#define MCASP_DATA_PORT 0x2000      /* from the McASP's base: the DMA data port */

#define SPI1_SPIBUF     0x01E12040u

/* Timer64P0, the low half as one 32-bit timer. The application runs it only
 * while SLIP is on, as the clock of the background position that goes on
 * under a loop: one period is one 294-frame block at the play rate (PRD12 =
 * 0x1B90000000 / rate, rate 1.0 = 0x100000; XDJ-700 fw 1.15 0xC0046650) and
 * its interrupt, TINT12 = event 4 on INT4 as INTMUX1 leaves it at reset
 * (vector 0xC0000080 -> 0xC004EAC0), runs that block. Read as 0 and never
 * interrupting, it held the slip position where the loop began. The count
 * resets to 0 on the tick after PRD12; ENAMODE12 3 reloads PRD12 from REL12.
 * Its clock, AUXCLK, follows from those constants: 0x1B900 ticks per 294
 * frames is 384 per frame of 44.1 kHz. */
#define TIMER0_BASE     0x01C20000u
#define TIMER0_SIZE     0x80u
#define TIMER0_IRQ      4
#define TIMER0_HZ       (384 * 44100)
#define TIM_TIM12       0x10
#define TIM_PRD12       0x18
#define TIM_TCR         0x20
#define TIM_TGCR        0x24
#define TIM_REL12       0x34
#define TIM_INTCTLSTAT  0x44
#define TCR_ENAMODE12(tcr) (((tcr) >> 6) & 3)
#define PRDINTEN12      1u
#define PRDINTSTAT12    2u

#define MAX_RUNS        64
#define MAX_POLLS       16

typedef struct HpiRun {
    uint32_t start, end;        /* [start, end) in DSP bytes */
} HpiRun;

typedef struct DspTimer64 {
    int64_t cnt, ns;            /* the count was @cnt at DSP time @ns */
    uint32_t prd, rel, tcr, tgcr, intctl;
    uint32_t hz;
} DspTimer64;

typedef struct CdjC6747 {
    MemoryRegion iomem;
    /* QEMU RAM, so a snapshot carries them */
    MemoryRegion l2_ram, l1p_ram, l1d_ram, shram_ram, sdram_ram;
    uint8_t *l2, *l1p, *l1d, *shram, *sdram;
    uint32_t sdram_size;        /* 32 or 64 MiB */
    CdjDspHost host;

    uint32_t hpia;
    uint64_t writes, reads, dspints, dropped;
    HpiRun runs[MAX_RUNS];
    unsigned nruns;
    bool runs_overflowed;
    DspAddrTable polls;

    uint32_t gpio_dir[GPIO_PAIRS], gpio_out[GPIO_PAIRS], gpio_ext[GPIO_PAIRS];
    DspMcasps mcasps;
    CdjEdma3 edma;
    DspTimer64 timer0;

    Notifier exit;
} CdjC6747;

static CdjC6747 c6747 = { .timer0.hz = TIMER0_HZ, .sdram_size = SDRAM_SIZE };

/* The host pointer behind a DSP address, NULL for anything that is not RAM. */
static uint8_t *dsp_ram(CdjC6747 *s, uint32_t addr)
{
    if (addr - L2_BASE < L2_SIZE) {
        return s->l2 + (addr - L2_BASE);
    }
    if (addr - L2_ALIAS < L2_SIZE) {
        return s->l2 + (addr - L2_ALIAS);
    }
    if (addr - SDRAM_BASE < SDRAM_WINDOW) {
        return s->sdram + ((addr - SDRAM_BASE) & (s->sdram_size - 1));
    }
    if (addr - SHRAM_BASE < SHRAM_SIZE) {
        return s->shram + (addr - SHRAM_BASE);
    }
    if (addr - L1P_BASE < L1_SIZE) {
        return s->l1p + (addr - L1P_BASE);
    }
    if (addr - L1D_BASE < L1_SIZE) {
        return s->l1d + (addr - L1D_BASE);
    }
    return NULL;
}

static bool gpio_reg(uint32_t addr, unsigned *pair, unsigned *reg)
{
    uint32_t off = addr - GPIO_BASE - 0x10;

    if (addr < GPIO_BASE + 0x10 || off >= GPIO_PAIRS * 0x28) {
        return false;
    }
    *pair = off / 0x28;
    *reg = off % 0x28;
    return true;
}

static uint32_t gpio_in(CdjC6747 *s, unsigned pair)
{
    return (s->gpio_ext[pair] & s->gpio_dir[pair])
         | (s->gpio_out[pair] & ~s->gpio_dir[pair]);
}

static void gpio_write(CdjC6747 *s, unsigned pair, unsigned reg, uint32_t val)
{
    switch (reg) {
    case GPIO_DIR:
        s->gpio_dir[pair] = val;
        break;
    case GPIO_OUT:
        s->gpio_out[pair] = val;
        break;
    case GPIO_SET:
        s->gpio_out[pair] |= val;
        break;
    case GPIO_CLR:
        s->gpio_out[pair] &= ~val;
        break;
    }
}

static int64_t timer0_count(const DspTimer64 *t, int64_t now)
{
    if (!TCR_ENAMODE12(t->tcr)) {
        return t->cnt;
    }
    return t->cnt + muldiv64(now - t->ns, t->hz, NANOSECONDS_PER_SECOND);
}

/* Takes every period that has ended by @now. */
static void timer0_run(CdjC6747 *s, int64_t now)
{
    DspTimer64 *t = &s->timer0;

    while (TCR_ENAMODE12(t->tcr) && timer0_count(t, now) > t->prd) {
        t->cnt -= (int64_t)t->prd + 1;
        t->intctl |= PRDINTSTAT12;
        if (t->intctl & PRDINTEN12) {
            c66x_set_irq(s->host.core, TIMER0_IRQ, 1);
            c66x_set_irq(s->host.core, TIMER0_IRQ, 0);
        }
        switch (TCR_ENAMODE12(t->tcr)) {
        case 1:
            t->cnt = 0;
            t->ns = now;
            t->tcr &= ~(3u << 6);
            break;
        case 3:
            t->prd = t->rel;
            break;
        }
    }
}

static uint32_t timer0_read(CdjC6747 *s, uint32_t off)
{
    DspTimer64 *t = &s->timer0;

    timer0_run(s, s->host.dsp_ns);
    switch (off) {
    case TIM_TIM12:
        return timer0_count(t, s->host.dsp_ns);
    case TIM_PRD12:
        return t->prd;
    case TIM_TCR:
        return t->tcr;
    case TIM_TGCR:
        return t->tgcr;
    case TIM_REL12:
        return t->rel;
    case TIM_INTCTLSTAT:
        return t->intctl;
    }
    return 0;
}

static void timer0_write(CdjC6747 *s, uint32_t off, uint32_t val)
{
    DspTimer64 *t = &s->timer0;
    int64_t now = s->host.dsp_ns;

    timer0_run(s, now);
    t->cnt = timer0_count(t, now);
    t->ns = now;
    switch (off) {
    case TIM_TIM12:
        t->cnt = val;
        break;
    case TIM_PRD12:
        t->prd = val;
        break;
    case TIM_TCR:
        t->tcr = val;
        break;
    case TIM_TGCR:
        t->tgcr = val;
        break;
    case TIM_REL12:
        t->rel = val;
        break;
    case TIM_INTCTLSTAT:
        t->intctl = (val & PRDINTEN12) | (t->intctl & ~val & PRDINTSTAT12);
        break;
    }
}

static uint8_t *edma_ram(void *opaque, uint32_t addr)
{
    return dsp_ram(opaque, addr);
}

/* The core keeps predecoded code and records every store it did not make
 * itself, so it has to hear about each transfer into its RAM. */
static void edma_stored(void *opaque, uint32_t addr, uint32_t len)
{
    CdjC6747 *s = opaque;

    c66x_invalidate(s->host.core, addr, len);
}

static void edma_write_word(void *opaque, uint32_t addr, uint32_t val)
{
    CdjC6747 *s = opaque;

    if ((addr - MCASP_BASE) % MCASP_STRIDE == MCASP_DATA_PORT) {
        cdj_dsp_audio_word((addr - MCASP_BASE) / MCASP_STRIDE, val);
        return;
    }
    cdj_dsp_mcasp_write(&s->mcasps, addr, val);
}

static void edma_set_irq(void *opaque, int level)
{
    CdjC6747 *s = opaque;

    c66x_set_irq(s->host.core, EDMA_IRQ, level);
}

static void paced_after_chunk(void *opaque, int64_t dsp_ns)
{
    CdjC6747 *s = opaque;

    cdj_edma3_paced(&s->edma, dsp_ns);
    timer0_run(s, dsp_ns);
}

static void set_command_pins(void *opaque, unsigned bits)
{
    CdjC6747 *s = opaque;
    uint32_t *ext = &s->gpio_ext[GPIO_CMD_PAIR];

    *ext &= ~(GPIO_CMD_BIT0 | GPIO_CMD_BIT1);
    *ext |= (bits & 1 ? GPIO_CMD_BIT0 : 0) | (bits & 2 ? GPIO_CMD_BIT1 : 0);
}

static uint32_t dsp_bus_read(void *opaque, uint32_t addr, unsigned size)
{
    CdjC6747 *s = opaque;
    unsigned pair, reg;
    uint32_t val = 0;

    if (addr == UHPI_HPIC) {
        val = cdj_dsp_host_hpic(&s->host);
    } else if (addr == SPI1_SPIBUF) {
        val = SPIBUF_RXEMPTY;
    } else if (addr - EDMA3_BASE < EDMA3_SIZE) {
        val = cdj_edma3_read(&s->edma, addr);
    } else if (addr - TIMER0_BASE < TIMER0_SIZE) {
        val = timer0_read(s, addr - TIMER0_BASE);
    } else if (gpio_reg(addr, &pair, &reg)) {
        val = reg == GPIO_DIR ? s->gpio_dir[pair]
            : reg == GPIO_OUT ? s->gpio_out[pair]
            : reg == GPIO_IN  ? gpio_in(s, pair) : 0;
        if (pair == GPIO_CMD_PAIR && reg == GPIO_IN) {
            s->host.pin_reads++;
        }
    } else {
        val = cdj_dsp_mcasp_read(&s->mcasps, addr);
    }
    cdj_dsp_count(&s->host.busr, addr, val);
    return val;
}

static void dsp_bus_write(void *opaque, uint32_t addr, uint32_t val,
                          unsigned size)
{
    CdjC6747 *s = opaque;
    unsigned pair, reg;

    if (addr == UHPI_HPIC) {
        cdj_dsp_host_dsp_hpic(&s->host, val);
        cdj_dsp_host_event(&s->host, "dsp_hpic_write", 0, addr, val, size);
    } else if (addr - EDMA3_BASE < EDMA3_SIZE) {
        cdj_edma3_write(&s->edma, addr, val);
    } else if (addr - TIMER0_BASE < TIMER0_SIZE) {
        timer0_write(s, addr - TIMER0_BASE, val);
    } else if (gpio_reg(addr, &pair, &reg)) {
        gpio_write(s, pair, reg, val);
    } else {
        cdj_dsp_mcasp_write(&s->mcasps, addr, val);
    }
    cdj_dsp_count(&s->host.busw, addr, val);
}

static void dsp_map_ram(c66x_core *core, uint32_t base, uint32_t size,
                        uint8_t *host)
{
    if (!c66x_map_ram(core, base, size, host)) {
        error_report("c6747: the core holds 8 RAM regions, none left for "
                     "0x%08x", base);
        abort();
    }
}

/* A core on the chip's RAM, as the boot leaves it before the first cycle. */
static void dsp_attach(CdjC6747 *s)
{
    c66x_bus bus = { s, dsp_bus_read, dsp_bus_write };
    c66x_core *core = cdj_dsp_host_core(&s->host, &bus);

    dsp_map_ram(core, L2_BASE, L2_SIZE, s->l2);
    dsp_map_ram(core, L2_ALIAS, L2_SIZE, s->l2);
    /* A smaller SDRAM once for each time it shows in the window: the core's
     * stores and fetches through either address see the same bytes, and a
     * store through one drops the code decoded through the other. */
    for (uint32_t at = 0; at < SDRAM_WINDOW; at += s->sdram_size) {
        dsp_map_ram(core, SDRAM_BASE + at, s->sdram_size, s->sdram);
    }
    dsp_map_ram(core, SHRAM_BASE, SHRAM_SIZE, s->shram);
    dsp_map_ram(core, L1P_BASE, L1_SIZE, s->l1p);
    dsp_map_ram(core, L1D_BASE, L1_SIZE, s->l1d);
}

/* A fresh core at the boot word's entry, as the chip does on the first
 * DSPINT after the host has loaded it. */
static void dsp_start(CdjC6747 *s)
{
    dsp_attach(s);
    cdj_dsp_host_run(&s->host, ldl_le_p(s->l2 + (BOOT_WORD - L2_BASE)));
}

static void hpi_note_write(CdjC6747 *s, uint32_t addr)
{
    unsigned i;

    for (i = 0; i < s->nruns; i++) {
        HpiRun *r = &s->runs[i];

        if (addr == r->end) {
            r->end += 4;
            return;
        }
        if (addr >= r->start && addr < r->end) {
            return;
        }
    }
    if (s->nruns < MAX_RUNS) {
        s->runs[s->nruns++] = (HpiRun){ addr, addr + 4 };
    } else {
        s->runs_overflowed = true;
    }
}

static CdjHpiWatch *hpi_watch;

void cdj_c6747_watch_hpi(CdjHpiWatch *watch)
{
    hpi_watch = watch;
}

static uint64_t hpi_read(void *opaque, hwaddr off, unsigned size)
{
    CdjC6747 *s = opaque;
    uint32_t val;
    uint32_t address = s->hpia;
    CDJ_DSP_HOST_EVENT_GUARD(&s->host);

    switch (off >> 18) {
    case 0: {
        /* UHPI HPIC as the C6747 reads it back (SPRUFL8): reserved bits 6:5=2
         * and 3=1, HWOB also in HWOBSTAT (bit 8), the half-word mirrored to
         * both halves. MAIN writes it back, so the transcript shows it.
         * HPIRST, DUALHPIA and HPIASEL are not modelled: MAIN never sets
         * them. */
        uint32_t hpic = cdj_dsp_host_hpic(&s->host);
        uint32_t v = 0x48 | (hpic & HPIC_HWOB ? 0x101 : 0) |
                     (hpic & (HPIC_HINT | HPIC_DSPINT));
        return v | v << 16;
    }
    case 1:
        return s->hpia;
    default:
        val = cdj_dsp_host_read_word(&s->host, s->hpia);
        if (hpi_watch) {
            hpi_watch('R', s->hpia, val);
        }
        s->reads++;
        cdj_dsp_count(&s->polls, s->hpia, val);
        if ((off >> 18) == 2) {
            s->hpia += 4;
        }
        if (s->host.event_log && dsp_ram(s, address & ~3u)) {
            cdj_dsp_host_event(&s->host, "hpi_host_data_read", off,
                               address, val, size);
        }
        return val;
    }
}

static void hpi_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    CdjC6747 *s = opaque;
    uint32_t address = s->hpia;

    switch (off >> 18) {
    case 0: {
        bool dspint;

        cdj_dsp_host_lock(&s->host);
        dspint = cdj_dsp_host_main_hpic(&s->host, val);
        cdj_dsp_host_event(&s->host, "hpi_host_control_write", off,
                           address, val, size);
        if (dspint) {
            s->dspints++;
            if (s->host.enabled && !s->host.core) {
                dsp_start(s);
            }
        }
        cdj_dsp_host_unlock(&s->host);
        break;
    }
    case 1: {
        CDJ_DSP_HOST_EVENT_GUARD(&s->host);

        s->hpia = val;
        cdj_dsp_host_event(&s->host, "hpi_host_address_write", off,
                           address, val, size);
        break;
    }
    default: {
        CDJ_DSP_HOST_EVENT_GUARD(&s->host);
        bool written;

        if (hpi_watch) {
            hpi_watch('W', address, val);
        }
        /* Under the lock the store cannot be posted: it lands in order with
         * the event. */
        written = s->host.event_log ?
            cdj_dsp_host_write_word_locked(&s->host, address, val) :
            cdj_dsp_host_write_word(&s->host, address, val);

        if (!written) {
            s->dropped++;
        }
        s->writes++;
        hpi_note_write(s, s->hpia);
        if ((off >> 18) == 2) {
            s->hpia += 4;
        }
        if (written) {
            cdj_dsp_host_event(&s->host,
                               (off >> 18) == 2 ?
                               "hpi_host_data_autoincrement_write" :
                               "hpi_host_data_fixed_write", off, address, val, size);
        }
        break;
    }
    }
}

static const MemoryRegionOps hpi_ops = {
    .read = hpi_read,
    .write = hpi_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void hpi_dump_run(CdjC6747 *s, const char *dir, const HpiRun *r)
{
    g_autofree char *path = g_strdup_printf("%s/hpi_%08x.bin", dir, r->start);
    FILE *f = fopen(path, "wb");
    uint32_t a;

    if (!f) {
        warn_report("hpi: cannot write %s", path);
        return;
    }
    for (a = r->start; a < r->end; a += 4) {
        uint8_t *p = dsp_ram(s, a);
        uint8_t zero[4] = { 0 };

        fwrite(p ? p : zero, 1, 4, f);
    }
    fclose(f);
}

static void c6747_exit_report(Notifier *n, void *data)
{
    CdjC6747 *s = container_of(n, CdjC6747, exit);
    const char *dir = getenv("CDJ_HPI_DUMP");
    unsigned i;

    info_report("hpi: %" PRIu64 " data writes (%" PRIu64 " outside RAM), "
                "%" PRIu64 " data reads, %" PRIu64 " DSPINT, HPIC 0x%08x",
                s->writes, s->dropped, s->reads, s->dspints, s->host.hpic);
    for (i = 0; i < s->nruns; i++) {
        info_report("hpi: run 0x%08x..0x%08x (%u bytes)", s->runs[i].start,
                    s->runs[i].end, s->runs[i].end - s->runs[i].start);
        if (dir && *dir) {
            hpi_dump_run(s, dir, &s->runs[i]);
        }
    }
    if (dir && *dir) {
        cdj_dsp_dump_mem(dir, "l2.bin", s->l2, L2_SIZE);
        cdj_dsp_dump_mem(dir, "sdram.bin", s->sdram, MiB);
    }
    if (s->runs_overflowed) {
        info_report("hpi: more than %d runs; later ones not listed", MAX_RUNS);
    }
    for (i = 0; i < s->polls.n; i++) {
        info_report("hpi: host read 0x%08x x%" PRIu64 ", last 0x%08x",
                    s->polls.e[i].addr, s->polls.e[i].count,
                    s->polls.e[i].last);
    }
    if (s->host.core) {
        c66x_stats st;
        unsigned line;

        c66x_get_stats(s->host.core, &st);
        info_report("c6747: IER 0x%08x ISTP 0x%08x CSR 0x%08x, %" PRIu64
                    " interrupts taken", c66x_get_creg(s->host.core, 4),
                    c66x_get_creg(s->host.core, 5),
                    c66x_get_creg(s->host.core, 1), st.interrupts);
        info_report("c6747: edma %" PRIu64 " events, %" PRIu64
                    " transfers complete", s->edma.events,
                    s->edma.completions);
        for (line = C66X_INT_FIRST; line <= C66X_INT_LAST; line++) {
            if (st.irq_edges[line]) {
                info_report("c6747: INT%u %u edges", line, st.irq_edges[line]);
            }
        }
    }
    cdj_dsp_host_report(&s->host);
    if (s->host.core) {
        cdj_dsp_host_lock(&s->host);
        c66x_record_close(s->host.core);
        cdj_dsp_host_unlock(&s->host);
    }
    cdj_dsp_host_lock(&s->host);
    if (s->host.event_log) {
        fclose(s->host.event_log);
        s->host.event_log = NULL;
    }
    cdj_dsp_host_unlock(&s->host);
}

void cdj_c6747_set_sdram_size(uint32_t bytes)
{
    assert(!c6747.sdram);
    c6747.sdram_size = bytes;
}

void cdj_c6747_set_timer_clock(uint32_t hz)
{
    c6747.timer0.hz = hz;
}

static int c6747_post_load(void *opaque, int version_id)
{
    CdjC6747 *s = opaque;

    if (s->host.snap->len) {
        dsp_attach(s);
        cdj_dsp_host_resume(&s->host);
    }
    return 0;
}

static const VMStateDescription vmstate_c6747 = {
    .name = "cdj-c6747",
    .version_id = 1,
    .minimum_version_id = 1,
    .post_load = c6747_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_STRUCT(host, CdjC6747, 1, vmstate_cdj_dsp_host, CdjDspHost),
        VMSTATE_UINT32(hpia, CdjC6747),
        VMSTATE_UINT32_ARRAY(gpio_dir, CdjC6747, GPIO_PAIRS),
        VMSTATE_UINT32_ARRAY(gpio_out, CdjC6747, GPIO_PAIRS),
        VMSTATE_UINT32_ARRAY(gpio_ext, CdjC6747, GPIO_PAIRS),
        VMSTATE_UINT32_ARRAY(mcasps.gblctl, CdjC6747, 3),
        VMSTATE_UINT32_ARRAY(edma.w, CdjC6747, EDMA3_SIZE / 4),
        CDJ_VMSTATE_SPAN(CdjC6747, edma.deadline_ns, edma.completions),
        CDJ_VMSTATE_SPAN(CdjC6747, timer0.cnt, timer0.intctl),
        VMSTATE_END_OF_LIST()
    }
};

const CdjDspWires *cdj_c6747_init(MemoryRegion *sysmem, hwaddr hpi_base)
{
    CdjC6747 *s = &c6747;
    unsigned i;

    s->l2 = cdj_dsp_ram(&s->l2_ram, "c6747.l2", L2_SIZE);
    s->l1p = cdj_dsp_ram(&s->l1p_ram, "c6747.l1p", L1_SIZE);
    s->l1d = cdj_dsp_ram(&s->l1d_ram, "c6747.l1d", L1_SIZE);
    s->shram = cdj_dsp_ram(&s->shram_ram, "c6747.shram", SHRAM_SIZE);
    {
        const char *mib = getenv("CDJ_C6747_SDRAM_MIB");

        if (mib) {
            s->sdram_size = strtoul(mib, NULL, 0) * MiB;
        }
        /* The core maps at most 8 regions: 5 besides the SDRAM's copies. */
        if (s->sdram_size != 32 * MiB && s->sdram_size != SDRAM_WINDOW) {
            error_report("c6747: SDRAM of %u bytes: 32 or 64 MiB",
                         s->sdram_size);
            exit(1);
        }
    }
    s->sdram = cdj_dsp_ram(&s->sdram_ram, "c6747.sdram", s->sdram_size);
    cdj_dsp_host_events_init(&s->host, getenv("CDJ_NXS_DSP_EVENTS"));
    cdj_dsp_host_init(&s->host, "c6747", "C6747", 300, set_command_pins, s);
    cdj_dsp_audio_arm();
    s->mcasps = (DspMcasps){ MCASP_BASE, MCASP_STRIDE };
    s->host.dspint_line = DSPINT_IRQ;
    s->edma.ram = edma_ram;
    s->edma.stored = edma_stored;
    s->edma.write_word = edma_write_word;
    s->edma.set_irq = edma_set_irq;
    s->edma.chip = s;
    s->host.after_chunk = paced_after_chunk;
    s->host.ram = edma_ram;
    s->host.slice_cycles = C6747_SLICE_CYCLES;

    memory_region_init_io(&s->iomem, NULL, &hpi_ops, s, "c6747.hpi", 0x100000);
    memory_region_add_subregion(sysmem, hpi_base, &s->iomem);
    s->exit.notify = c6747_exit_report;
    cdj_add_exit_report(&s->exit);

    for (i = 0; i < GPIO_PAIRS; i++) {
        s->gpio_dir[i] = 0xFFFFFFFF;            /* every pin an input at reset */
    }
    vmstate_register_any(NULL, &vmstate_c6747, s);
    return &s->host.wires;
}
