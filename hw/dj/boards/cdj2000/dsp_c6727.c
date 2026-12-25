/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "dsp_host.h"
#include "dsp_dmax.h"
#include "dsp_audio_out.h"
#include "cdj_getenv.h"
/*
 * The CDJ-2000's DSP: a C6727 (C67x+) that MAIN boots and feeds through its
 * host port (UHPI) in full-address mode. The C67x+ instruction set is a
 * subset of the C66x's, so the project's C66x core runs it; this file is the
 * chip around that core as far as the boot needs it.
 *
 * MAIN's side, its area 3:
 *   +0x00000         HPIC
 *   +0xC0000..CFFFF  a 64 KiB window onto DSP memory. Its base is the HPI
 *                    page the DSP sets in CFGHPIAMSB/CFGHPIAUMB (0x4000000C,
 *                    0x40000010: address bits 31:24 and 23:16).
 * MAIN never writes an address register: its DMA goes to the window address
 * directly (0x041C747A).
 *
 * The boot, as the firmware does it (0x041C77DC): MAIN copies the first image
 * (0xD3B0 bytes) to window +0x1DA0, writes its entry to +0x714 and 1 to
 * +0x718, and clears HINT; the ROM loader, whose words those are, starts it.
 * That image is a resident loader: it moves the page to 0x10030000 on its
 * first command, then takes the second image in 32 KiB chunks through window
 * +0x7800 (0x10037800) and copies each to SDRAM at 0x80000000. MAIN polls
 * the mailbox at +0xFFF0. The loader takes its orders on two SPI0 pins used
 * as GPIO (SPIPC2 0x4700001C bits 11 and 9; 0x800 = copy a chunk, 0x200 =
 * next page, 0xA00 = last chunk) and answers each by raising HINT; the
 * handshake itself is in dsp_host.c. The ROM loader is not modelled: a
 * write of the start word is taken as its signal.
 *
 * MAIN's DSPINT is the core's INT6: the application enables INT6 in IER, and
 * the INT6 handler (vector at 0x100000C0, ISTP 0x10000000) is the one that
 * takes MAIN's command block and then writes 1 to HPIC.DSPINT to clear it.
 *
 * Image B has a function that moves A4 into control register 9 (an mvc),
 * which the core does not decode; a hook stands in for that function and
 * counts the values. Its entry is in the firmware's DSP program, so the
 * launcher finds it there (CDJ_C6727_CREG9=<entry>) and the board has none.
 *
 * Unmodelled DSP bus addresses read 0; the busiest are listed at exit.
 *
 *   CDJ_C6727_MHZ=<n>       DSP clock (default 300)
 *   CDJ_C6727=0             no core: the window is plain memory
 *   CDJ_C6X_RECORD=<path>   record what the core receives, for c6xreplay
 *   CDJ_C6727_IDLE=<head>:<stack_lo>:<stack_hi>[:<reads>]  the busy-wait
 *                           loop the core skips (c66x_set_idle_loop); it
 *                           is in the firmware's DSP program, so the
 *                           launcher finds it there and the board has none
 *   CDJ_C6727_CREG9=<entry> the function the creg9 hook stands in for (below)
 *   CDJ_HPI_DUMP=<dir>      at exit, save internal RAM and the first MiB of
 *                           SDRAM as <dir>/iram.bin and <dir>/sdram.bin
 */

#define IRAM_BASE       0x10000000u
#define IRAM_SIZE       (256 * KiB)
#define SDRAM_BASE      0x80000000u
#define SDRAM_SIZE      (64 * MiB)

#define ROM_ENTRY       (IRAM_BASE + 0x714)
#define ROM_START       (IRAM_BASE + 0x718)

#define CFG_BASE        0x40000000u
#define CFG_SIZE        0x40
#define CFG_HPIAMSB     0x0C
#define CFG_HPIAUMB     0x10
#define UHPI_HPIC       0x43000030u
#define SPI0_PC2        0x4700001Cu     /* pin data in */
#define SPI1_SPIBUF     0x48000040u
#define MCASP_BASE      0x44000000u
#define MCASP_STRIDE    0x01000000
#define SPI_CMD_BIT0    (1u << 9)       /* MAIN's command bit 0 */
#define SPI_CMD_BIT1    (1u << 11)      /* MAIN's command bit 1 */

#define DSPINT_IRQ      6

/* The real-time interrupt module, counter block 0 and compare 0, as TI's
 * SPRU717 has them: RTICLK steps an up counter, which at CPUC0 starts again
 * from 0 and steps the free-running counter FRC0. When FRC0 reaches COMP0 the
 * flag in INTFLAG is set (cleared by writing 1), the interrupt is raised if
 * SETINT enabled it, and UDCP0 is added to COMP0 for the next one. CNT0EN in
 * GCTRL runs the block; stopped, it keeps its count. Compare 0 is the CPU's
 * INT4.
 *
 * The CDJ-900 runs it only while SLIP is on, as the clock of the background
 * position that goes on under a loop: INT4 (handler 0x8004A198) ends each
 * 294-frame block, and FRC0 gives the time since the last one. Read as 0 and
 * never interrupting, it held the slip position where the loop began. The
 * program sets CPUC0 to 1355 and takes 666 counts for a block at the play
 * rate (0x800445A4), so RTICLK is 3072 per frame of 44.1 kHz. It enables no
 * other compare. */
#define RTI_BASE        0x42000000u
#define RTI_SIZE        0x100u
#define RTI_IRQ         4
#define RTI_HZ          (3072 * 44100)
#define RTI_GCTRL       0x00
#define RTI_FRC0        0x10
#define RTI_CPUC0       0x18
#define RTI_COMP0       0x50
#define RTI_UDCP0       0x54
#define RTI_SETINT      0x80
#define RTI_CLEARINT    0x84
#define RTI_INTFLAG     0x88
#define GCTRL_CNT0EN    1u
#define RTI_INT0        1u

/* MAIN's window accesses never wait for a slice, so slices can be long. */
#define C6727_SLICE_CYCLES 8000

#define WIN_OFF         0xC0000
#define WIN_SIZE        0x10000

#define MCASP_TX_UP     0x1F00u         /* XCLKRST..XFRST all released */
#define REG_A4          4
#define REG_B3          (32 + 3)

typedef struct DspRti {
    int64_t ns;                 /* FRC0 was @frc at DSP time @ns */
    uint32_t frc, cpuc, gctrl;
    uint32_t comp, udcp;
    uint32_t seen;              /* the last count compared with @comp */
    uint32_t inten, intflag;
} DspRti;

typedef struct CdjC6727 {
    MemoryRegion iomem;
    MemoryRegion iram_ram, sdram_ram;   /* QEMU RAM, so a snapshot carries them */
    uint8_t *iram, *sdram;
    CdjDspHost host;

    uint32_t cfg[CFG_SIZE / 4];
    uint32_t spi_in;
    CdjDmax dmax;
    DspMcasps mcasps;
    DspRti rti;
    uint64_t win_writes, win_reads, dropped;
    uint64_t outside;           /* MAIN accesses beyond HPIC and the window */
    hwaddr outside_last;
    uint64_t creg9_writes;
    uint64_t dspint_writes;     /* MAIN raising HPIC.DSPINT */
    uint32_t creg9_last;
    DspAddrTable polls;

    Notifier exit;
} CdjC6727;

static CdjC6727 c6727;

static uint8_t *dsp_ram(CdjC6727 *s, uint32_t addr)
{
    if (addr - IRAM_BASE < IRAM_SIZE) {
        return s->iram + (addr - IRAM_BASE);
    }
    if (addr - SDRAM_BASE < SDRAM_SIZE) {
        return s->sdram + (addr - SDRAM_BASE);
    }
    return NULL;
}

static uint32_t hpi_page(CdjC6727 *s)
{
    return (s->cfg[CFG_HPIAMSB / 4] & 0xFF) << 24
         | (s->cfg[CFG_HPIAUMB / 4] & 0xFF) << 16;
}

static uint8_t *host_ram(void *opaque, uint32_t addr)
{
    return dsp_ram(opaque, addr);
}

static void set_command_pins(void *opaque, unsigned bits)
{
    CdjC6727 *s = opaque;

    s->spi_in = (bits & 1 ? SPI_CMD_BIT0 : 0) | (bits & 2 ? SPI_CMD_BIT1 : 0);
}

static uint32_t rti_count(const DspRti *r, int64_t now)
{
    if (!(r->gctrl & GCTRL_CNT0EN)) {
        return r->frc;
    }
    return r->frc + muldiv64(now - r->ns, RTI_HZ, NANOSECONDS_PER_SECOND)
                    / ((uint64_t)r->cpuc + 1);
}

/* Takes every compare match up to @now. */
static void rti_run(CdjC6727 *s, int64_t now)
{
    DspRti *r = &s->rti;
    uint32_t count = rti_count(r, now);

    while (r->comp - r->seen - 1 < count - r->seen) {
        r->seen = r->comp;
        r->comp += r->udcp;
        r->intflag |= RTI_INT0;
        if (r->inten & RTI_INT0) {
            c66x_set_irq(s->host.core, RTI_IRQ, 1);
            c66x_set_irq(s->host.core, RTI_IRQ, 0);
        }
    }
    r->seen = count;
}

static uint32_t rti_read(CdjC6727 *s, uint32_t off)
{
    DspRti *r = &s->rti;

    rti_run(s, s->host.dsp_ns);
    switch (off) {
    case RTI_GCTRL:
        return r->gctrl;
    case RTI_FRC0:
        return r->seen;
    case RTI_CPUC0:
        return r->cpuc;
    case RTI_COMP0:
        return r->comp;
    case RTI_UDCP0:
        return r->udcp;
    case RTI_SETINT:
    case RTI_CLEARINT:
        return r->inten;
    case RTI_INTFLAG:
        return r->intflag;
    }
    return 0;
}

static void rti_write(CdjC6727 *s, uint32_t off, uint32_t val)
{
    DspRti *r = &s->rti;

    rti_run(s, s->host.dsp_ns);
    switch (off) {
    case RTI_GCTRL:
    case RTI_FRC0:
    case RTI_CPUC0:
        r->frc = r->seen;
        r->ns = s->host.dsp_ns;
        if (off == RTI_GCTRL) {
            r->gctrl = val;
        } else if (off == RTI_CPUC0) {
            r->cpuc = val;
        } else {
            r->frc = r->seen = val;
        }
        break;
    case RTI_COMP0:
        r->comp = val;
        break;
    case RTI_UDCP0:
        r->udcp = val;
        break;
    case RTI_SETINT:
        r->inten |= val;
        break;
    case RTI_CLEARINT:
        r->inten &= ~val;
        break;
    case RTI_INTFLAG:
        r->intflag &= ~val;
        break;
    }
}

static uint32_t dsp_bus_read(void *opaque, uint32_t addr, unsigned size)
{
    CdjC6727 *s = opaque;
    uint32_t val = 0;

    if (addr == UHPI_HPIC) {
        val = cdj_dsp_host_hpic(&s->host);
    } else if (addr == SPI0_PC2) {
        val = s->spi_in;
        s->host.pin_reads++;
    } else if (addr == SPI1_SPIBUF) {
        val = SPIBUF_RXEMPTY;
    } else if (addr - CFG_BASE < CFG_SIZE) {
        val = s->cfg[(addr - CFG_BASE) / 4];
    } else if (addr - DMAX_BASE < DMAX_SIZE) {
        val = cdj_dmax_read(&s->dmax, addr);
    } else if (addr - RTI_BASE < RTI_SIZE) {
        val = rti_read(s, addr - RTI_BASE);
    } else {
        val = cdj_dsp_mcasp_read(&s->mcasps, addr);
    }
    cdj_dsp_count(&s->host.busr, addr, val);
    return val;
}

static void dsp_bus_write(void *opaque, uint32_t addr, uint32_t val,
                          unsigned size)
{
    CdjC6727 *s = opaque;

    if (addr == UHPI_HPIC) {
        cdj_dsp_host_dsp_hpic(&s->host, val);
    } else if (addr - CFG_BASE < CFG_SIZE) {
        s->cfg[(addr - CFG_BASE) / 4] = val;
    } else if (addr - DMAX_BASE < DMAX_SIZE) {
        cdj_dmax_write(&s->dmax, addr, val);
    } else if (addr - RTI_BASE < RTI_SIZE) {
        rti_write(s, addr - RTI_BASE, val);
    } else {
        cdj_dsp_mcasp_write(&s->mcasps, addr, val);
        cdj_dmax_audio_tx(&s->dmax,
                          (s->mcasps.gblctl[1] & s->mcasps.gblctl[2] &
                           MCASP_TX_UP) == MCASP_TX_UP);
    }
    cdj_dsp_count(&s->host.busw, addr, val);
}

static int creg9_hook(c66x_core *core, void *opaque)
{
    CdjC6727 *s = opaque;

    s->creg9_last = c66x_get_reg(core, REG_A4);
    if (!s->creg9_writes++) {
        info_report("c6727: control register 9 <- 0x%08x", s->creg9_last);
    }
    cdj_dmax_detr(&s->dmax, s->creg9_last);
    c66x_set_pc(core, c66x_get_reg(core, REG_B3));
    return 0;
}

static uint8_t *dmax_ram(void *opaque, uint32_t addr)
{
    return dsp_ram(opaque, addr);
}

/* Through the core, so its decoded code, its idle tracking and a recording
 * see the store. */
static void dmax_stored(void *opaque, uint32_t addr, uint32_t len)
{
    CdjC6727 *s = opaque;

    c66x_invalidate(s->host.core, addr, len);
}

static void dmax_set_irq(void *opaque, int line, int level)
{
    CdjC6727 *s = opaque;

    c66x_set_irq(s->host.core, line, level);
}

static void dmax_audio_frame(void *opaque, unsigned mcasp, uint32_t left,
                             uint32_t right)
{
    /* The dMAX counts its audio events from 0: McASP1, then McASP2. */
    cdj_dsp_audio_frame(mcasp + 1, left, right);
}

static void dmax_after_chunk(void *opaque, int64_t dsp_ns)
{
    CdjC6727 *s = opaque;

    rti_run(s, dsp_ns);
    cdj_dmax_audio_run(&s->dmax, dsp_ns);
}

/* A core on the chip's RAM, as the boot leaves it before the first cycle. */
static void dsp_attach(CdjC6727 *s)
{
    c66x_bus bus = { s, dsp_bus_read, dsp_bus_write };
    c66x_core *core = cdj_dsp_host_core(&s->host, &bus);
    const char *creg9 = getenv("CDJ_C6727_CREG9");

    c66x_map_ram(core, IRAM_BASE, IRAM_SIZE, s->iram);
    c66x_map_ram(core, SDRAM_BASE, SDRAM_SIZE, s->sdram);
    if (creg9 && *creg9) {
        c66x_hook_pc(core, strtoul(creg9, NULL, 0), creg9_hook, s);
    }
}

static void dsp_start(CdjC6727 *s)
{
    dsp_attach(s);
    cdj_dsp_host_run(&s->host, ldl_le_p(s->iram + (ROM_ENTRY - IRAM_BASE)));
}

/* MAIN has code that reaches mailbox +16 and +24 through a pointer, past the
 * window. The boot does not get there; counted, not modelled. */
static void note_outside(CdjC6727 *s, hwaddr off, const char *what)
{
    s->outside++;
    s->outside_last = off;
    qemu_log_mask(LOG_UNIMP, "c6727.hpi: %s at +0x%05" HWADDR_PRIx "\n",
                  what, off);
}

/* The window reaches the core's RAM through MAIN's posted accesses, so the
 * core keeps running; narrower accesses are done on the word they sit in. */
static uint64_t hpi_read(void *opaque, hwaddr off, unsigned size)
{
    CdjC6727 *s = opaque;
    uint32_t addr, val;

    if (off == 0) {
        return cdj_dsp_host_hpic(&s->host);
    }
    if (off - WIN_OFF >= WIN_SIZE) {
        note_outside(s, off, "read");
        return 0;
    }
    addr = hpi_page(s) + (off - WIN_OFF);
    val = cdj_dsp_host_read_word(&s->host, addr) >> (addr & 3) * 8;
    if (size < 4) {
        val &= (1u << size * 8) - 1;
    }
    s->win_reads++;
    cdj_dsp_count(&s->polls, addr, val);
    return val;
}

static void hpi_write(void *opaque, hwaddr off, uint64_t val, unsigned size)
{
    CdjC6727 *s = opaque;
    uint32_t addr, word, shift;

    if (off == 0) {
        CDJ_DSP_HOST_GUARD(&s->host);

        s->dspint_writes += cdj_dsp_host_main_hpic(&s->host, val);
        return;
    }
    if (off - WIN_OFF >= WIN_SIZE) {
        note_outside(s, off, "write");
        return;
    }
    addr = hpi_page(s) + (off - WIN_OFF);
    s->win_writes++;
    if (size < 4) {
        shift = (addr & 3) * 8;
        word = cdj_dsp_host_read_word(&s->host, addr);
        val = (word & ~(((1u << size * 8) - 1) << shift)) | val << shift;
    }
    if (!cdj_dsp_host_write_word(&s->host, addr, val)) {
        s->dropped++;
        return;
    }
    if (!s->host.core && addr == ROM_START && val && s->host.enabled) {
        dsp_start(s);
    }
}

static const MemoryRegionOps hpi_ops = {
    .read = hpi_read,
    .write = hpi_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static void c6727_exit_report(Notifier *n, void *data)
{
    CdjC6727 *s = container_of(n, CdjC6727, exit);
    const char *dir = getenv("CDJ_HPI_DUMP");
    unsigned i;

    info_report("c6727.hpi: %" PRIu64 " window writes (%" PRIu64
                " outside RAM), %" PRIu64 " window reads, page 0x%08x",
                s->win_writes, s->dropped, s->win_reads, hpi_page(s));
    info_report("c6727.hpi: %" PRIu64 " accesses outside HPIC and the window"
                ", last at +0x%05" HWADDR_PRIx, s->outside, s->outside_last);
    info_report("c6727: control register 9 written %" PRIu64 " times, last "
                "0x%08x", s->creg9_writes, s->creg9_last);
    info_report("c6727: MAIN raised DSPINT %" PRIu64 " times",
                s->dspint_writes);
    for (i = 0; i < s->polls.n; i++) {
        info_report("c6727.hpi: host read 0x%08x x%" PRIu64 ", last 0x%08x",
                    s->polls.e[i].addr, s->polls.e[i].count,
                    s->polls.e[i].last);
    }
    if (dir && *dir) {
        cdj_dsp_dump_mem(dir, "iram.bin", s->iram, IRAM_SIZE);
        cdj_dsp_dump_mem(dir, "sdram.bin", s->sdram, MiB);
    }
    cdj_dmax_report(&s->dmax);
    cdj_dsp_host_report(&s->host);
    if (s->host.core) {
        c66x_record_close(s->host.core);
    }
}

static int c6727_post_load(void *opaque, int version_id)
{
    CdjC6727 *s = opaque;

    if (s->host.snap->len) {
        dsp_attach(s);
        cdj_dsp_host_resume(&s->host);
    }
    return 0;
}

static const VMStateDescription vmstate_c6727 = {
    .name = "cdj-c6727",
    .version_id = 2,
    .minimum_version_id = 1,
    .post_load = c6727_post_load,
    .fields = (const VMStateField[]) {
        VMSTATE_STRUCT(host, CdjC6727, 1, vmstate_cdj_dsp_host, CdjDspHost),
        VMSTATE_UINT32_ARRAY(cfg, CdjC6727, CFG_SIZE / 4),
        VMSTATE_UINT32(spi_in, CdjC6727),
        CDJ_VMSTATE_SPAN(CdjC6727, dmax.ctl, dmax.audio_overruns),
        VMSTATE_UINT32_ARRAY(mcasps.gblctl, CdjC6727, 3),
        VMSTATE_INT64_V(rti.ns, CdjC6727, 2),
        VMSTATE_UINT32_V(rti.frc, CdjC6727, 2),
        VMSTATE_UINT32_V(rti.cpuc, CdjC6727, 2),
        VMSTATE_UINT32_V(rti.gctrl, CdjC6727, 2),
        VMSTATE_UINT32_V(rti.comp, CdjC6727, 2),
        VMSTATE_UINT32_V(rti.udcp, CdjC6727, 2),
        VMSTATE_UINT32_V(rti.seen, CdjC6727, 2),
        VMSTATE_UINT32_V(rti.inten, CdjC6727, 2),
        VMSTATE_UINT32_V(rti.intflag, CdjC6727, 2),
        VMSTATE_END_OF_LIST()
    }
};

const CdjDspWires *cdj_c6727_init(MemoryRegion *sysmem, hwaddr hpi_base)
{
    CdjC6727 *s = &c6727;

    s->iram = cdj_dsp_ram(&s->iram_ram, "c6727.iram", IRAM_SIZE);
    s->sdram = cdj_dsp_ram(&s->sdram_ram, "c6727.sdram", SDRAM_SIZE);
    /* The ROM loader leaves the page on internal RAM, where MAIN writes the
     * first image before the DSP has run anything of it. */
    s->cfg[CFG_HPIAMSB / 4] = IRAM_BASE >> 24;
    cdj_dsp_host_init(&s->host, "c6727", "C6727", 300, set_command_pins, s);
    s->host.dspint_line = DSPINT_IRQ;
    cdj_dsp_audio_arm();
    s->mcasps = (DspMcasps){ MCASP_BASE, MCASP_STRIDE };
    s->dmax.ram = dmax_ram;
    s->dmax.set_irq = dmax_set_irq;
    s->dmax.stored = dmax_stored;
    s->dmax.audio_frame = dmax_audio_frame;
    s->dmax.chip = s;
    s->host.after_chunk = dmax_after_chunk;
    s->host.ram = host_ram;
    s->host.slice_cycles = C6727_SLICE_CYCLES;

    memory_region_init_io(&s->iomem, NULL, &hpi_ops, s, "c6727.hpi", 0x100000);
    memory_region_add_subregion(sysmem, hpi_base, &s->iomem);
    s->exit.notify = c6727_exit_report;
    cdj_add_exit_report(&s->exit);
    vmstate_register_any(NULL, &vmstate_c6727, s);
    return &s->host.wires;
}
