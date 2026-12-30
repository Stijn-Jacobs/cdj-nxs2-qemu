/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Pioneer DJM-900NXS2 mixer, main CPU: a TI AM335x (Cortex-A8) running a
 * bare-metal NORTi application.
 *
 *   -M cdj-djm900nxs2,main=<section>[,dsp=<AIS>][,sdsp=<AIS>][,idle=off][,stats=on]
 *
 * <section> is the update's main section, the whole contents of the 8 MB
 * NOR flash from its start: first boot, boot, updater and application. dsp
 * and sdsp are the two DSP images at the NOR offsets the application
 * loads them from. The first-boot and boot stages are skipped (they set up
 * the DDR, the PLLs, the pads, the GPIO directions and McSPI0, and copy the
 * application): reset copies the application from the flash to the DDR the
 * way the boot stage does, leaves the GPIO and McSPI0 as those stages do and
 * starts it at its reset entry.
 *
 * Memory map (AM335x TRM, "Memory Map", and the application's MMU table):
 *   0x01000000          second GPMC chip select (the dsp's host port)
 *   0x08000000  8 MB    NOR flash, GPMC CS0
 *   0x402F0000  192 KB  on-chip SRAM
 *   0x44E00000          clock and reset management
 *   0x44E10000  8 KB    control module, pad configuration
 *   0x48040000..        DMTIMER2-7
 *   0x48200000          interrupt controller
 *   0x80000000  128 MB  DDR
 * Everything else in 0x40000000-0x5fffffff is a catch-all that answers 0 and
 * reports each page the first time the guest touches it.
 *
 * What the board is wired to comes in on chardevs, by id; without them it
 * runs alone:
 *   dspais, sdspais     the DSPs' boot wires (c6747run -aisboot)
 *   hpi                 the dsp's host port (c6747run -hpilink)
 *   panel, request      the panel MCU's frames and its request line
 *   faders              the fader board's frames
 *   speakers            the master's sound, for the host to play
 *   phones              the headphones' sound, for the host to play on its
 *                       audiodev "headphones"
 * and its Ethernet to the netdev "djlink".
 */
#include "qemu/osdep.h"
#include "qemu/units.h"
#include "qemu/bswap.h"
#include "qemu/error-report.h"
#include "qapi/error.h"
#include "hw/arm/machines-qom.h"
#include "hw/block/flash.h"
#include "chardev/char.h"
#include "qemu/main-loop.h"
#include "hw/core/boards.h"
#include "hw/core/cpu.h"
#include "hw/core/irq.h"
#include "hw/core/qdev-properties.h"
#include "hw/core/qdev-properties-system.h"
#include "hw/core/sysbus.h"
#include "system/address-spaces.h"
#include "system/cpu-timers.h"
#include "system/reset.h"
#include "system/runstate.h"
#include "system/system.h"
#include "target/arm/cpu-qom.h"
#include "target/arm/cpu.h"
#include "am335x_cm.h"
#include "am335x_cpsw.h"
#include "am335x_gpio.h"
#include "am335x_i2c.h"
#include "am335x_intc.h"
#include "am335x_edma.h"
#include "am335x_mcspi.h"
#include "am335x_stub.h"
#include "am335x_timer.h"
#include "am335x_uart.h"
#include "cdj_aisboot_chr.h"
#include "cdj_mmio_trace.h"
#include "cdj_panel_chr.h"
#include "cdj_speaker_chr.h"
#include "uhpi_link.h"

#define TYPE_DJM_MACHINE MACHINE_TYPE_NAME("cdj-djm900nxs2")
OBJECT_DECLARE_SIMPLE_TYPE(DjmMachine, DJM_MACHINE)

#define NOR_BASE        0x08000000u
#define NOR_SIZE        (8 * MiB)
#define SRAM_BASE       0x402f0000u
#define SRAM_SIZE       0x30000
#define CM_BASE         0x44e00000u
#define CONTROL_BASE    0x44e10000u
#define CONTROL_SIZE    0x2000
#define INTC_BASE       0x48200000u
#define DDR_BASE        0x80000000u

/* Where the update's sections sit in the flash, and what the boot stage
 * copies: the application, 0x470000 bytes from 0x50000 to the start of the
 * DDR. Its reset entry is 0x83fa8 in. */
#define NOR_APP         0x00050000u
#define NOR_APP_SIZE    0x00470000u
#define NOR_DSP         0x006c0000u
#define NOR_SDSP        0x00740000u
/* Where the main keeps its network address, and its crossfader's calibration. */
#define NOR_MAC         0x007f0000u
#define NOR_CROSSFADER  0x007f2000u
#define STATS_PERIOD_MS 250
#define DSP_HOLD_NS     (2 * NANOSECONDS_PER_SECOND)
#define APP_ENTRY       0x80083fa8u

/* The ROM service call the application makes at its start. */
#define ARM_SMC_0       0xe1600070u
/* Frames a second of everything the DSPs put out. */
#define DSP_RATE        96000

/* The mixing DSP moves a pin with every block, 1500 a second. */
#define PINS_TOLD_MAX   200

#define ARM_NOP         0xe320f000u
#define ARM_WFI         0xe320f003u
#define ARM_BL(from, to) (0xeb000000u | ((((to) - (from) - 8) / 4) & 0xffffffu))
#define ARM_B(from, to)  (0xea000000u | ((((to) - (from) - 8) / 4) & 0xffffffu))

/* The application image starts with 0xf0 bytes of its name and zeros, before
 * the exception vectors; djm_idle puts two instructions at their end. */
#define APP_IDLE_STUB   0xe8u

/* DMTIMER2-7: base, interrupt */
static const struct { hwaddr base; int irq; } timers[] = {
    { 0x48040000, 68 }, { 0x48042000, 69 }, { 0x48044000, 92 },
    { 0x48046000, 93 }, { 0x48048000, 94 }, { 0x4804a000, 95 },
};

/* UART: base, interrupt. The first is the debug console, the second the
 * fader board; they take the first two -serial devices, the second unless
 * the faders chardev is there. */
static const struct { hwaddr base; int irq; } uarts[] = {
    { 0x481a8000, 45 }, { 0x48024000, 74 }, { 0x44e09000, 72 },
    { 0x48022000, 73 }, { 0x481a6000, 44 },
};


/* The peripherals no model stands behind yet: register files that read back
 * what was written. The quirks are the reset-done and ready bits the
 * drivers poll. */
static const Am335xStubQuirk cpsw_quirks[] = {
    { STUB_WRITE_CLEAR, 0x008, 1 },     /* CPSW_SS soft reset */
    { STUB_WRITE_CLEAR, 0x81c, 1 },     /* CPDMA soft reset */
    { STUB_WRITE_CLEAR, 0xdcc, 1 },     /* port 2 sliver soft reset */
    { STUB_WRITE_CLEAR, 0x1204, 1 },    /* CPSW_WR soft reset */
    { STUB_WRITE_CLEAR, 0x1080, 0x80000000 }, /* MDIO USERACCESS0.GO */
};

/* GPIO0-3: base, the two interrupts, and the inputs. The application never
 * sets a direction: it has them from the first-boot stage, and a pin that is
 * not an input there never shows its line. */
static const struct { hwaddr base; int irq[2]; uint32_t inputs; } gpios[] = {
    { 0x44e07000, { 96, 97 }, 0x00100080 },
    { 0x4804c000, { 98, 99 }, 0x108e0f00 },
    { 0x481ac000, { 32, 33 }, 0x83880020 },
    { 0x481ae000, { 62, 63 }, 0x00000410 },
};

/* McSPI0 and McSPI1: the base, and the EDMA event of channel 0's transmit
 * request (the receive request is the next event, and each channel's pair
 * follows the one before) */
static const struct { hwaddr base; int first_event; } mcspis[] = {
    { 0x48030000, 16 }, { 0x481a0000, 42 },
};

/* What the first-boot stage writes to McSPI0, in its order: master, 8-bit
 * words, the panel's and the SH's channel enabled. The application only turns
 * the channels' DMA bits on and off. McSPI1 it sets up itself. */
static const struct { hwaddr addr; uint32_t value; } boot_writes[] = {
    { 0x48030110, 0x00000308 }, { 0x4803011c, 0x00000000 },
    { 0x48030124, 0x00000100 }, { 0x48030128, 0x00000180 },
    { 0x4803012c, 0x200103e3 }, { 0x48030134, 0x00000101 },
    { 0x48030140, 0x200103df }, { 0x48030148, 0x00000001 },
};

/* The dsp's host port, on the second GPMC chip select. */
#define HPI_BASE    0x01000000u
static const UhpiConfig hpi_port = { "djm.uhpi", HPI_BASE, 0, false, true };

/* The panel MCU, on McSPI0's first chip select: the frame both ways, and
 * the GPIO input it pulls low for each. */
#define PANEL_SPI       0
#define PANEL_CHANNEL   0
#define PANEL_FRAME     0x60
#define PANEL_REQ_GPIO  1
#define PANEL_REQ_PIN   23

/* The fader board, on the second UART: its frame, and the GPIO input that
 * falls when one has been sent. */
#define FADER_UART      1
#define FADER_FRAME     13
#define FADER_GPIO      2
#define FADER_PIN       24

/* EDMA3 channel controller: base, completion interrupt */
#define EDMA_BASE   0x49000000
#define EDMA_IRQ    12

/* The Ethernet switch: base, and the first of its receive, transmit and
 * miscellaneous interrupts */
#define CPSW_BASE   0x4a100000
#define CPSW_IRQ    41

/* The DSPs the main boots over McSPI1: the chip select, the chardev the
 * runner's boot wire is on, and the GPIO input its ready line drives. */
static const struct { int channel; const char *chardev; int gpio, pin; } dsps[] = {
    { 0, "dspais", 1, 19 },     /* dsp */
    { 1, "sdspais", 2, 19 },    /* sdsp */
};

/* Pins between a main GPIO bank and a DSP's GPIO (numbered 16 * bank + bit)
 * that the programs drive. to_main: the DSP drives the main's input. held: a
 * pulse, kept for DSP_PIN_HOLD_MS.
 *
 * The dsp turns GP5[5] over each time it has armed its SPI for a frame, once
 * in 64 samples; the main's dsp task waits for a high and a low level on
 * GPIO1_19 and then sends a frame for each edge. That the one is wired to the
 * other is inferred from the two programs. (The dsp's GP2[1] turns over once a
 * second, a sign of life.) */
#define DSP_READY_GPIO  85
static const struct { int dsp; unsigned dsp_gpio; int bank, pin; bool to_main, held; } wires[] = {
    { 0, DSP_READY_GPIO, 1, 19, true, false },
    { 1, 83, 2, 19, true, true },   /* sdsp GP5[3], the sdsp task's ready wait */
};

/* I2C0-2: base, interrupt */
static const struct { hwaddr base; int irq; } i2cs[] = {
    { 0x44e0b000, 70 }, { 0x4802a000, 71 }, { 0x4819c000, 30 },
};

static const struct {
    const char *name;
    hwaddr base, size;
    const Am335xStubQuirk *quirks;
    int nquirks;
} stubs[] = {
#define STUB(n, b, sz) { n, b, sz, NULL, 0 }
#define STUBQ(n, b, sz, q) { n, b, sz, q, ARRAY_SIZE(q) }
    STUB("edma3 tc0", 0x49800000, 0x1000),
    STUB("edma3 tc1", 0x49900000, 0x1000),
    STUB("edma3 tc2", 0x49a00000, 0x1000),
    STUB("mcasp0", 0x48038000, 0x2000),
    STUB("mcasp1", 0x4803c000, 0x2000),
    STUB("usbss", 0x47400000, 0x10000),
    STUBQ("cpsw", CPSW_BASE, AM335X_CPSW_SIZE, cpsw_quirks),
    STUB("emif", 0x4c000000, 0x1000),
    STUB("gpmc", 0x50000000, 0x1000),
#undef STUB
#undef STUBQ
};

/* One DSP on its McSPI chip select: words the main clocks go to the boot
 * ROM as bytes, most significant first, and the ROM's bytes come back as the
 * word. */
/*
 * A main GPIO input a DSP drives. The runners are not tied to the main's
 * clock and run through a DSP's start-up in a few host milliseconds, while
 * the main polls the line a millisecond at a time after waits of 100 ms and
 * more, so a level the DSP holds for no time at all would never be seen.
 * Each level is therefore held for at least DSP_PIN_HOLD_MS of the main's
 * time before the next one shows, in the order the DSP drove them.
 */
#define DSP_PIN_HOLD_MS 150

typedef struct DjmLine {
    qemu_irq irq;
    QEMUTimer *timer;
    uint8_t queue[16];
    unsigned head, count;
    int64_t free_ms;            /* when the next level may show */
    int level;
} DjmLine;

static void djm_line_apply(DjmLine *l)
{
    int64_t now = qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL);

    l->level = l->queue[l->head];
    l->head = (l->head + 1) % ARRAY_SIZE(l->queue);
    l->count--;
    qemu_set_irq(l->irq, l->level);
    l->free_ms = now + DSP_PIN_HOLD_MS;
    if (l->count) {
        timer_mod(l->timer, l->free_ms);
    }
}

static void djm_line_tick(void *opaque)
{
    djm_line_apply(opaque);
}

static void djm_line_set(DjmLine *l, int level)
{
    unsigned tail = (l->head + l->count) % ARRAY_SIZE(l->queue);

    if (l->count == ARRAY_SIZE(l->queue)) {
        return;
    }
    l->queue[tail] = !!level;
    l->count++;
    if (l->count == 1) {
        int64_t now = qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL);

        if (now >= l->free_ms) {
            djm_line_apply(l);
        } else {
            timer_mod(l->timer, l->free_ms);
        }
    }
}

static void djm_line_in(void *opaque, int n, int level)
{
    djm_line_set(opaque, level);
}

struct DjmMachine;
typedef struct DjmWire DjmWire;

typedef struct DjmDsp {
    struct DjmMachine *machine;
    int index;
    Am335xMcspi *spi;
    int channel;
    AisbootChr *link;
    int64_t sent_ns, rtt_ns;
    uint64_t words;         /* clocked to the boot ROM so far */
    bool pins_seen;         /* the program has driven a pin */
    unsigned pins_told;     /* lines of its pins in the log so far */
    /* the frame under way once the program runs, 0 words before that */
    unsigned frame_words, frame_at;
    bool answered;          /* the dsp's words are for this frame */
    uint8_t frame_out[2 * 255], frame_in[2 * 255];
    uint64_t asked, sent;
} DjmDsp;

/*
 * The 32-byte frame the main exchanges with the device at 0x70 on I2C1. The
 * main sends a frame whose byte 0 carries a sequence number in its low seven
 * bits, then reads one back and accepts it only when byte 0 & 0x7f repeats
 * the sequence number and byte 31 equals the sum of bytes 0..30, & 0x7f.
 * Byte 30 is the device's state: bit 4 set with the low nibble clear is the
 * answer the main waits for before it starts the 'dsp' task. Bytes 3..10 are
 * settings: 3, 4 and 5, 6 one each for two units, 7..10 one for each channel's
 * input. After it changes one the main reads frames, with no limit, until that
 * byte comes back as it sent it; the task that fills the DSP's block waits for
 * the first of these. So the device answers with the settings it holds. No
 * more is known about it, and the other bytes stay 0.
 */
#define FRAME_LEN       32
#define FRAME_SET       3
#define FRAME_NSET      8
#define FRAME_STATE     30
#define FRAME_SUM       31
#define FRAME_READY     0x10

typedef struct DjmFrame {
    uint8_t req[FRAME_LEN], rep[FRAME_LEN];
    unsigned nin, nout;
} DjmFrame;

static void djm_frame_start(void *opaque, bool write)
{
    DjmFrame *f = opaque;

    if (write) {
        f->nin = 0;
        return;
    }
    unsigned sum = 0;

    memset(f->rep, 0, sizeof(f->rep));
    f->rep[0] = f->req[0] & 0x7f;
    memcpy(f->rep + FRAME_SET, f->req + FRAME_SET, FRAME_NSET);
    f->rep[FRAME_STATE] = FRAME_READY;
    for (int i = 0; i < FRAME_SUM; i++) {
        sum += f->rep[i];
    }
    f->rep[FRAME_SUM] = sum & 0x7f;
    f->nout = 0;
}

static void djm_frame_write(void *opaque, uint8_t byte)
{
    DjmFrame *f = opaque;

    if (f->nin < FRAME_LEN) {
        f->req[f->nin++] = byte;
    }
}

static uint8_t djm_frame_read(void *opaque)
{
    DjmFrame *f = opaque;

    return f->nout < FRAME_LEN ? f->rep[f->nout++] : 0;
}

#define FRAME_I2C       1       /* I2C1 */
#define CLOCK_I2C       2       /* I2C2 */
#define CLOCK_ADDR      0x60
#define FRAME_ADDR      0x70

/*
 * The SH that shares McSPI0 with the panel, on the second chip select. Its
 * own program is not run here; this gives the main the answer it waits for
 * before it starts the sources. The line it pulls low asks for an exchange of
 * 0x80 bytes both ways, 16-bit words most significant byte first, and the
 * main makes it after its next panel frame. It takes an answer whose bytes
 * add up to 0xff, the carries added back in. Bit 0 of word 0 has it name
 * itself; a 2 in word 3 then ends the start-up (0xe0 there is a failure).
 * No more is known about the frame, and the rest stays 0.
 */
#define SH_FRAME        0x80
#define SH_SUM          0x7e

typedef struct DjmSh {
    uint8_t rep[SH_FRAME];
    unsigned pos;
    int level;                  /* the request line; high at rest */
    qemu_irq line;
    QEMUTimer *timer;
} DjmSh;

static void djm_sh_fill(DjmSh *sh)
{
    unsigned sum = 0;

    sh->rep[0] = 1;             /* word 0, little-endian as the main has it */
    sh->rep[6] = 2;             /* word 3 */
    for (int i = 0; i < SH_SUM; i++) {
        sum += sh->rep[i];
    }
    sh->rep[SH_SUM] = 0xff - sum;
}

static uint8_t djm_sh_byte(DjmSh *sh)
{
    unsigned i = sh->pos++ % SH_FRAME;

    return sh->rep[i ^ 1];
}

#define SH_CHANNEL      1       /* of the panel's McSPI */
#define SH_GPIO         3
#define SH_PIN          4
#define SH_HALF_MS      5       /* an exchange as often as the panel's */

struct DjmMachine {
    MachineState parent_obj;

    ARMCPU *cpu;
    Am335xIntc *intc;
    Am335xTimer *timer[ARRAY_SIZE(timers)];
    Am335xGpio *gpio[ARRAY_SIZE(gpios)];
    Am335xMcspi *spi[ARRAY_SIZE(mcspis)];
    DjmDsp dsp[ARRAY_SIZE(dsps)];
    DjmLine *line[4][32];       /* by main GPIO bank and pin */
    DjmWire *xwires;
    PanelSpi *panel;
    DjmSh sh;
    char *dspwires;             /* src:gpio>dst:gpio,... between the DSPs */
    char *clocklock;            /* dsp:gpio:ms, see djm_clock_write */
    int lock_dsp, lock_ms, lock_level;
    unsigned lock_gpio;
    QEMUTimer *lock_timer;
    char *wires;                /* main outputs wired to DSP inputs */
    PFlashCFI01 *nor;
    char *main_file, *dsp_file, *sdsp_file;
    bool stats;
    bool busy;                  /* idle=off: the waiting loop as it is */
    QEMUTimer *stats_timer;
};

/*
 * The flash before the update's sections go in: erased, but for what the
 * factory measured on the unit, the crossfader's reading at its two ends, the
 * highest first. Without it (0x800338b0) the main never fills the tables it
 * looks the crossfader up in, and the DSP is told that it stands at one end.
 * The fader board here gives the whole range of its converter.
 */
static void djm_flash_blank(uint8_t *nor)
{
    memset(nor, 0xff, NOR_SIZE);
    stw_le_p(nor + NOR_CROSSFADER, 0x3ff);
    stw_le_p(nor + NOR_CROSSFADER + 2, 0);
}

static void djm_load(DjmMachine *m, const char *file, uint32_t off)
{
    uint8_t *nor = memory_region_get_ram_ptr(pflash_cfi01_get_memory(m->nor));
    g_autofree char *data = NULL;
    gsize len;
    GError *err = NULL;

    if (!g_file_get_contents(file, &data, &len, &err)) {
        error_report("djm900nxs2: %s", err->message);
        exit(1);
    }
    if (off + len > NOR_SIZE) {
        error_report("djm900nxs2: %s (%zu bytes) does not fit the flash at "
                     "0x%x", file, len, off);
        exit(1);
    }
    memcpy(nor + off, data, len);
}

static uint32_t djm_word(const uint8_t *ddr, uint32_t at)
{
    return ldl_le_p(ddr + at);
}

/*
 * The application has no idle task: the one that toggles the watchdog's pin
 * each half second asks the kernel for the time over and over,
 *     loop: mov r0, sp / bl get_time / cmp r4, r0 / bhs loop
 * and the time moves by the timer interrupt alone. Its call goes by way of a
 * wfi, so the CPU sleeps until the next interrupt between two looks and the
 * host's core with it. The loop is found by its code; without exactly one,
 * or without room for the two instructions, nothing changes.
 */
static void djm_idle(uint8_t *ddr)
{
    uint32_t call = 0, found = 0, get_time;

    for (uint32_t i = 0; i + 16 <= NOR_APP_SIZE; i += 4) {
        if (djm_word(ddr, i) == 0xe1a0000du &&
            djm_word(ddr, i + 4) >> 24 == 0xebu &&
            djm_word(ddr, i + 8) == 0xe1540000u &&
            djm_word(ddr, i + 12) == 0x2afffffbu) {
            call = i + 4;
            found++;
        }
    }
    if (found != 1 || djm_word(ddr, APP_IDLE_STUB) ||
        djm_word(ddr, APP_IDLE_STUB + 4)) {
        warn_report("djm900nxs2: the application's waiting loop was not found "
                    "(%u places); its CPU never sleeps", found);
        return;
    }
    get_time = call + 8 + (int32_t)(djm_word(ddr, call) << 8) / 64;
    stl_le_p(ddr + APP_IDLE_STUB, ARM_WFI);
    stl_le_p(ddr + APP_IDLE_STUB + 4, ARM_B(APP_IDLE_STUB + 4, get_time));
    stl_le_p(ddr + call, ARM_BL(call, APP_IDLE_STUB));
    info_report("djm900nxs2: the waiting loop at 0x%08x sleeps",
                DDR_BASE + call - 4);
}

static void djm_reset(MachineState *machine, ResetType type)
{
    DjmMachine *m = DJM_MACHINE(machine);
    uint8_t *nor = memory_region_get_ram_ptr(pflash_cfi01_get_memory(m->nor));
    uint8_t *ddr = memory_region_get_ram_ptr(machine->ram);
    int patched = 0;

    qemu_devices_reset(type);

    if (!m->main_file) {
        return;
    }
    for (int i = 0; i < ARRAY_SIZE(boot_writes); i++) {
        uint32_t v = cpu_to_le32(boot_writes[i].value);

        address_space_write(&address_space_memory, boot_writes[i].addr,
                            MEMTXATTRS_UNSPECIFIED, &v, sizeof(v));
    }
    memcpy(ddr, nor + NOR_APP, MIN(NOR_APP_SIZE, machine->ram_size));
    /* The ROM's secure-service call has nothing behind it here. */
    for (uint32_t i = 0; i < NOR_APP_SIZE; i += 4) {
        uint32_t w;

        memcpy(&w, ddr + i, 4);
        if (le32_to_cpu(w) == ARM_SMC_0) {
            w = cpu_to_le32(ARM_NOP);
            memcpy(ddr + i, &w, 4);
            patched++;
        }
    }
    if (patched) {
        info_report("djm900nxs2: %d smc #0 replaced by nop", patched);
    }
    if (!m->busy) {
        djm_idle(ddr);
    }
    cpu_set_pc(CPU(m->cpu), APP_ENTRY);
}

static void djm_stats(void *opaque)
{
    DjmMachine *m = opaque;
    CPUState *cs = CPU(m->cpu);
    GString *s = g_string_new(NULL);

    for (int i = 0; i < AM335X_INTC_LINES; i++) {
        if (m->intc->taken[i]) {
            g_string_append_printf(s, " irq%d=%" PRIu64, i, m->intc->taken[i]);
        }
    }
    /* the words on the stack that look like return addresses into the image */
    uint32_t stack[64];

    if (!cpu_memory_rw_debug(cs, m->cpu->env.regs[13], stack, sizeof(stack),
                             false)) {
        g_string_append(s, " | stack:");
        for (int i = 0; i < ARRAY_SIZE(stack); i++) {
            uint32_t w = le32_to_cpu(stack[i]);

            if (w >= DDR_BASE && w < DDR_BASE + 0x96000) {
                g_string_append_printf(s, " %08x", w);
            }
        }
    }
    info_report("djm900nxs2: t=%.2fs pc=0x%08" PRIx64 " lr=0x%08x"
                " cpsr=0x%08x tick-overflows=%" PRIu64 " spi-words=%" PRIu64 "/%" PRIu64
                " rtt-us=%" PRId64 " frames=%" PRIu64 "/%" PRIu64 " taken:%s",
                qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) / 1000.0,
                (uint64_t)CPU_GET_CLASS(cs)->get_pc(cs), m->cpu->env.regs[14],
                cpsr_read(&m->cpu->env), m->timer[0]->overflows, m->dsp[0].words, m->dsp[1].words,
                m->dsp[1].words ? m->dsp[1].rtt_ns / 1000 / (int64_t)m->dsp[1].words : 0,
                m->dsp[0].sent, m->dsp[0].asked, s->str);
    g_string_free(s, true);
    timer_mod(m->stats_timer,
              qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) + STATS_PERIOD_MS);
}

/*
 * The main's clock stands still while a boot word is under way to the runner
 * and back: on the wire the answer comes with the word itself. The boot is
 * 169,000 words, and at 40 us or more each it outlasted the 8 s of its own
 * clock the main allows for the whole start-up. A word without an answer
 * for DSP_HOLD_NS has no runner, and the clock goes on.
 */
static void djm_clock_go(void)
{
    /* a stop that came in meanwhile keeps the clock */
    if (runstate_is_running()) {
        cpu_enable_ticks();
    }
}

static void djm_dsp_xfer(void *opaque, uint32_t word, unsigned bits)
{
    DjmDsp *d = opaque;
    uint8_t buf[4];
    unsigned n = (bits + 7) / 8;

    /* the program's frames go whole: a round trip for each of the 131 words
     * would take five times as long as the frames last */
    if (d->frame_words) {
        unsigned at = 2 * d->frame_at++;

        stw_be_p(d->frame_out + at, word);
        if (d->frame_at == d->frame_words) {
            d->frame_at = 0;
            d->sent++;
            aisboot_chr_send_frame(d->link, d->frame_out, d->frame_words);
        }
        am335x_mcspi_receive(d->spi, d->channel,
                             d->answered ? lduw_be_p(d->frame_in + at) : 0);
        if (!d->frame_at) {
            d->answered = false;
        }
        return;
    }
    d->words++;
    d->sent_ns = qemu_clock_get_ns(QEMU_CLOCK_REALTIME);
    for (unsigned i = 0; i < n; i++) {
        buf[i] = word >> (8 * (n - 1 - i));
    }
    cpu_disable_ticks();
    aisboot_chr_send(d->link, buf, n);
    djm_clock_go();
}

/* The runner's answer arrives in the main loop, which the vCPU thread
 * starves while it polls the SPI status. */
static void djm_dsp_wait(void *opaque)
{
    DjmDsp *d = opaque;

    if (qemu_clock_get_ns(QEMU_CLOCK_REALTIME) - d->sent_ns < DSP_HOLD_NS) {
        cpu_disable_ticks();
    }
    aisboot_chr_wait(d->link);
    djm_clock_go();
}

static DjmLine *djm_line(DjmMachine *m, int bank, int pin)
{
    DjmLine **l = &m->line[bank][pin];

    if (!*l) {
        *l = g_new0(DjmLine, 1);
        (*l)->irq = qdev_get_gpio_in(DEVICE(m->gpio[bank]), pin);
        (*l)->timer = timer_new_ms(QEMU_CLOCK_VIRTUAL, djm_line_tick, *l);
    }
    return *l;
}

/* A main output wired to a DSP input. */
struct DjmWire {
    struct DjmMachine *m;
    int bank, pin, dsp;
    unsigned gpio;
    int level;
    struct DjmWire *next;
};

/*
 * A lock line from the clock generator at I2C2 0x60 (its PLL reset register
 * is 177, the Si5351's) to a DSP input: low while the main is writing the
 * generator, high lock_ms after the last byte written.
 */
static void djm_lock_set(DjmMachine *m, int level)
{
    DjmDsp *d = &m->dsp[m->lock_dsp];

    m->lock_level = level;
    if (d->link) {
        aisboot_chr_send_pin(d->link, m->lock_gpio, level);
    }
}

static void djm_lock_rise(void *opaque)
{
    djm_lock_set(opaque, 1);
}

static void djm_clock_write(void *opaque, int n, int level)
{
    DjmMachine *m = opaque;

    if (m->lock_level) {
        djm_lock_set(m, 0);
    }
    timer_mod(m->lock_timer,
              qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) + m->lock_ms);
}

static void djm_dsp_pin(void *opaque, unsigned gpio, int level)
{
    DjmDsp *d = opaque;
    DjmMachine *m = d->machine;

    if (!d->pins_seen) {
        /* the program is running: give it the levels the main holds */
        d->pins_seen = true;
        if (m->lock_timer && m->lock_dsp == d->index) {
            aisboot_chr_send_pin(d->link, m->lock_gpio, m->lock_level);
        }
        for (DjmWire *w = m->xwires; w; w = w->next) {
            if (w->dsp == d->index) {
                aisboot_chr_send_pin(d->link, w->gpio, w->level);
            }
        }
    }
    if (m->stats && !(d->frame_words && gpio == DSP_READY_GPIO) &&
        d->pins_told++ < PINS_TOLD_MAX) {
        fprintf(stderr, "dsp %d drives GP%u[%u] %d\n", d->index, gpio / 16,
                gpio % 16, level);
    }
    for (int i = 0; i < ARRAY_SIZE(wires); i++) {
        if (wires[i].to_main && wires[i].dsp == d->index &&
            wires[i].dsp_gpio == gpio) {
            DjmLine *l = djm_line(m, wires[i].bank, wires[i].pin);

            if (wires[i].held) {
                djm_line_set(l, level);
            } else {
                qemu_set_irq(l->irq, level);
            }
        }
    }
    {
        g_auto(GStrv) specs = g_strsplit(m->dspwires ? m->dspwires : "", ",",
                                         0);

        for (char **e = specs; *e; e++) {
            int src, dst;
            unsigned sg, dg;

            if (sscanf(*e, "%d:%u>%d:%u", &src, &sg, &dst, &dg) == 4 &&
                src == d->index && sg == gpio && dst >= 0 &&
                dst < ARRAY_SIZE(dsps) && m->dsp[dst].link) {
                aisboot_chr_send_pin(m->dsp[dst].link, dg, level);
            }
        }
    }
}

static void djm_wire_out(void *opaque, int n, int level)
{
    DjmWire *w = opaque;
    DjmDsp *d = &w->m->dsp[w->dsp];

    w->level = level;
    if (d->link) {
        aisboot_chr_send_pin(d->link, w->gpio, level);
    }
}

static void djm_dsp_reply(void *opaque, const uint8_t *buf, unsigned len)
{
    DjmDsp *d = opaque;
    uint32_t word = 0;

    d->rtt_ns += qemu_clock_get_ns(QEMU_CLOCK_REALTIME) - d->sent_ns;
    for (unsigned i = 0; i < len; i++) {
        word = word << 8 | buf[i];
    }
    am335x_mcspi_receive(d->spi, d->channel, word);
}

/* The dsp asks for a frame, and these are its own words for it. */
static void djm_dsp_frame(void *opaque, const uint8_t *words, unsigned n)
{
    DjmDsp *d = opaque;

    memcpy(d->frame_in, words, 2 * n);
    d->frame_words = n;
    d->frame_at = 0;
    d->answered = true;
    d->asked++;
}

static void djm_panel_xfer(void *opaque, uint32_t word, unsigned bits)
{
    DjmMachine *m = opaque;

    am335x_mcspi_receive(m->spi[PANEL_SPI], PANEL_CHANNEL,
                         panel_spi_xfer(m->panel, word));
}

static void djm_sh_xfer(void *opaque, uint32_t word, unsigned bits)
{
    DjmMachine *m = opaque;

    am335x_mcspi_receive(m->spi[PANEL_SPI], SH_CHANNEL, djm_sh_byte(&m->sh));
}

static void djm_sh_tick(void *opaque)
{
    DjmSh *sh = opaque;

    sh->level = !sh->level;
    if (!sh->level) {
        sh->pos = 0;
    }
    qemu_set_irq(sh->line, sh->level);
    timer_mod(sh->timer, qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) + SH_HALF_MS);
}

static void djm_sh_init(DjmMachine *m)
{
    Am335xMcspiPeer peer = { djm_sh_xfer, NULL, m };

    djm_sh_fill(&m->sh);
    m->sh.line = qdev_get_gpio_in(DEVICE(m->gpio[SH_GPIO]), SH_PIN);
    m->sh.timer = timer_new_ms(QEMU_CLOCK_VIRTUAL, djm_sh_tick, &m->sh);
    am335x_mcspi_set_peer(m->spi[PANEL_SPI], SH_CHANNEL, &peer);
    timer_mod(m->sh.timer, SH_HALF_MS);
}

static bool djm_takes_faders(void *opaque)
{
    Am335xGpio *g = DJM_MACHINE(opaque)->gpio[FADER_GPIO];

    return (g->enable[0] | g->enable[1]) >> FADER_PIN & 1;
}

/* The panel MCU and the fader board, when their chardevs are there; returns
 * what the fader board's UART is to read. */
static Chardev *djm_panel_init(DjmMachine *m)
{
    Chardev *panel = qemu_chr_find("panel");
    Chardev *request = qemu_chr_find("request");
    Chardev *faders = qemu_chr_find("faders");

    if (panel) {
        Am335xMcspiPeer peer = { djm_panel_xfer, NULL, m };

        m->panel = panel_spi_new(panel, PANEL_FRAME);
        am335x_mcspi_set_peer(m->spi[PANEL_SPI], PANEL_CHANNEL, &peer);
    }
    if (request) {
        panel_line_new(request, qdev_get_gpio_in(
                           DEVICE(m->gpio[PANEL_REQ_GPIO]), PANEL_REQ_PIN),
                       m->panel);
    }
    if (!faders) {
        return serial_hd(FADER_UART);
    }
    return panel_uart_new(faders, FADER_FRAME,
                          qdev_get_gpio_in(DEVICE(m->gpio[FADER_GPIO]),
                                           FADER_PIN), djm_takes_faders, m);
}

static void djm_trace_window(MemoryRegion *sys, const char *name,
                             uint64_t base, uint64_t size)
{
    DeviceState *dev = qdev_new(TYPE_CDJ_MMIO_TRACE);

    qdev_prop_set_uint64(dev, "base", base);
    qdev_prop_set_uint64(dev, "size", size);
    qdev_prop_set_string(dev, "name", name);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    memory_region_add_subregion_overlap(sys, base,
        sysbus_mmio_get_region(SYS_BUS_DEVICE(dev), 0), -1000);
}

/*
 * The Ethernet, only with a netdev "djlink": without one a register file
 * stands in for it, and the main finds no link. The switch's second
 * port is the one the main uses. A main with an erased address (0x80032cb4)
 * would send from ff:ff:ff:ff:ff:ff, so the flash gets one; a segment has one
 * mixer, whose device number is 0x21.
 */
static bool djm_ethernet(DjmMachine *m)
{
    static const uint8_t mac[6] = { 0x02, 0, 0, 0, 0, 0x21 };
    NetClientState *peer = qemu_find_netdev("djlink");
    uint8_t *nor = memory_region_get_ram_ptr(pflash_cfi01_get_memory(m->nor));

    if (!peer) {
        return false;
    }
    DeviceState *dev = qdev_new(TYPE_AM335X_CPSW);
    SysBusDevice *sbd = SYS_BUS_DEVICE(dev);

    qdev_prop_set_netdev(dev, "netdev", peer);
    qdev_prop_set_uint32(dev, "port", 2);
    sysbus_realize_and_unref(sbd, &error_fatal);
    sysbus_mmio_map(sbd, 0, CPSW_BASE);
    for (int i = 0; i < CPSW_IRQS; i++) {
        sysbus_connect_irq(sbd, i, qdev_get_gpio_in(DEVICE(m->intc),
                                                    CPSW_IRQ + i));
    }
    memcpy(nor + NOR_MAC, mac, sizeof(mac));
    return true;
}

static void djm_init(MachineState *machine)
{
    DjmMachine *m = DJM_MACHINE(machine);
    MemoryRegion *sys = get_system_memory();
    MemoryRegion *sram = g_new(MemoryRegion, 1);
    MemoryRegion *control = g_new(MemoryRegion, 1);
    DeviceState *dev;
    SysBusDevice *sbd;

    m->cpu = ARM_CPU(cpu_create(machine->cpu_type));

    memory_region_add_subregion(sys, DDR_BASE, machine->ram);
    memory_region_init_ram(sram, NULL, "djm.sram", SRAM_SIZE, &error_fatal);
    memory_region_add_subregion(sys, SRAM_BASE, sram);
    memory_region_init_ram(control, NULL, "djm.control", CONTROL_SIZE,
                           &error_fatal);
    memory_region_add_subregion(sys, CONTROL_BASE, control);

    /* The flash holds the update's sections and the unit's calibration. */
    m->nor = pflash_cfi01_register(NOR_BASE, "djm.nor", NOR_SIZE, NULL,
                                   0x10000, 2, 0, 0, 0, 0, 0);
    djm_flash_blank(memory_region_get_ram_ptr(pflash_cfi01_get_memory(m->nor)));
    if (m->main_file) {
        djm_load(m, m->main_file, 0);
    }
    if (m->dsp_file) {
        djm_load(m, m->dsp_file, NOR_DSP);
    }
    if (m->sdsp_file) {
        djm_load(m, m->sdsp_file, NOR_SDSP);
    }

    dev = qdev_new(TYPE_AM335X_INTC);
    sbd = SYS_BUS_DEVICE(dev);
    sysbus_realize_and_unref(sbd, &error_fatal);
    sysbus_mmio_map(sbd, 0, INTC_BASE);
    sysbus_connect_irq(sbd, 0, qdev_get_gpio_in(DEVICE(m->cpu), ARM_CPU_IRQ));
    sysbus_connect_irq(sbd, 1, qdev_get_gpio_in(DEVICE(m->cpu), ARM_CPU_FIQ));
    m->intc = AM335X_INTC(dev);

    for (int i = 0; i < ARRAY_SIZE(timers); i++) {
        dev = qdev_new(TYPE_AM335X_TIMER);
        sbd = SYS_BUS_DEVICE(dev);
        sysbus_realize_and_unref(sbd, &error_fatal);
        sysbus_mmio_map(sbd, 0, timers[i].base);
        sysbus_connect_irq(sbd, 0, qdev_get_gpio_in(DEVICE(m->intc),
                                                    timers[i].irq));
        m->timer[i] = AM335X_TIMER(dev);
    }

    for (int i = 0; i < ARRAY_SIZE(gpios); i++) {
        dev = qdev_new(TYPE_AM335X_GPIO);
        qdev_prop_set_bit(dev, "trace", m->stats);
        qdev_prop_set_uint64(dev, "base", gpios[i].base);
        qdev_prop_set_uint32(dev, "oe-reset", gpios[i].inputs);
        sbd = SYS_BUS_DEVICE(dev);
        sysbus_realize_and_unref(sbd, &error_fatal);
        sysbus_mmio_map(sbd, 0, gpios[i].base);
        for (int j = 0; j < 2; j++) {
            sysbus_connect_irq(sbd, j, qdev_get_gpio_in(DEVICE(m->intc),
                                                        gpios[i].irq[j]));
        }
        m->gpio[i] = AM335X_GPIO(dev);
    }

    dev = qdev_new(TYPE_AM335X_EDMA);
    qdev_prop_set_bit(dev, "trace", m->stats);
    sbd = SYS_BUS_DEVICE(dev);
    sysbus_realize_and_unref(sbd, &error_fatal);
    sysbus_mmio_map(sbd, 0, EDMA_BASE);
    sysbus_connect_irq(sbd, 0, qdev_get_gpio_in(DEVICE(m->intc), EDMA_IRQ));
    DeviceState *edma = dev;

    for (int i = 0; i < ARRAY_SIZE(mcspis); i++) {
        dev = qdev_new(TYPE_AM335X_MCSPI);
        qdev_prop_set_bit(dev, "trace", m->stats);
        sbd = SYS_BUS_DEVICE(dev);
        sysbus_realize_and_unref(sbd, &error_fatal);
        sysbus_mmio_map(sbd, 0, mcspis[i].base);
        for (int ch = 0; ch < AM335X_MCSPI_CHANNELS; ch++) {
            int ev = mcspis[i].first_event + 2 * ch;

            qdev_connect_gpio_out_named(dev, "dma-tx", ch,
                                        qdev_get_gpio_in(edma, ev));
            qdev_connect_gpio_out_named(dev, "dma-rx", ch,
                                        qdev_get_gpio_in(edma, ev + 1));
        }
        m->spi[i] = AM335X_MCSPI(dev);
    }

    /* McSPI1's two chip selects are the DSPs' boot wires, when a runner's
     * chardev is there to take them. */
    for (int i = 0; i < ARRAY_SIZE(dsps); i++) {
        Chardev *chr = qemu_chr_find(dsps[i].chardev);
        DjmDsp *d = &m->dsp[i];
        Am335xMcspiPeer peer = { djm_dsp_xfer, djm_dsp_wait, d };

        if (!chr) {
            continue;
        }
        d->machine = m;
        d->index = i;
        d->spi = m->spi[1];
        d->channel = dsps[i].channel;
        d->link = aisboot_chr_new(chr,
            qemu_allocate_irq(djm_line_in,
                              djm_line(m, dsps[i].gpio, dsps[i].pin), 0),
            djm_dsp_reply, djm_dsp_pin, d);
        aisboot_chr_set_frame(d->link, djm_dsp_frame);
        am335x_mcspi_set_peer(d->spi, d->channel, &peer);
    }

    /* wires=bank.pin>dsp:gpio[,...]: a main output that drives a DSP's
     * GPIO input, gpio numbered 16 * bank + bit. The default is GPIO2_30
     * to the dsp's GP5[6], the line its app waits on before any SPI. */
    g_auto(GStrv) specs = g_strsplit(m->wires ? m->wires : "2.30>0:86", ",", 0);

    for (char **e = specs; *e; e++) {
        DjmWire *w = g_new0(DjmWire, 1);

        if (sscanf(*e, "%d.%d>%d:%u", &w->bank, &w->pin, &w->dsp,
                   &w->gpio) != 4 || w->bank < 0 || w->bank > 3 ||
            w->pin < 0 || w->pin > 31 || w->dsp < 0 ||
            w->dsp >= ARRAY_SIZE(dsps)) {
            error_report("djm900nxs2: bad wire '%s'", *e);
            exit(1);
        }
        w->m = m;
        w->next = m->xwires;
        m->xwires = w;
        qdev_connect_gpio_out(DEVICE(m->gpio[w->bank]), w->pin,
                              qemu_allocate_irq(djm_wire_out, w, 0));
    }

    if (m->clocklock) {
        if (sscanf(m->clocklock, "%d:%u:%d", &m->lock_dsp, &m->lock_gpio,
                   &m->lock_ms) != 3 || m->lock_dsp < 0 ||
            m->lock_dsp >= ARRAY_SIZE(dsps)) {
            error_report("djm900nxs2: bad clocklock '%s'", m->clocklock);
            exit(1);
        }
        m->lock_timer = timer_new_ms(QEMU_CLOCK_VIRTUAL, djm_lock_rise, m);
    }

    for (int i = 0; i < ARRAY_SIZE(i2cs); i++) {
        dev = qdev_new(TYPE_AM335X_I2C);
        sbd = SYS_BUS_DEVICE(dev);
        sysbus_realize_and_unref(sbd, &error_fatal);
        sysbus_mmio_map(sbd, 0, i2cs[i].base);
        sysbus_connect_irq(sbd, 0, qdev_get_gpio_in(DEVICE(m->intc),
                                                    i2cs[i].irq));
        if (i == CLOCK_I2C && m->clocklock) {
            am335x_i2c_watch_writes(AM335X_I2C(dev), CLOCK_ADDR,
                qemu_allocate_irq(djm_clock_write, m, 0));
        }
        if (i == FRAME_I2C) {
            Am335xI2cSlave frame = {
                djm_frame_start, djm_frame_write, djm_frame_read,
                g_new0(DjmFrame, 1),
            };

            am335x_i2c_add_slave(AM335X_I2C(dev), FRAME_ADDR, &frame);
        }
    }

    dev = qdev_new(TYPE_AM335X_CM);
    sbd = SYS_BUS_DEVICE(dev);
    sysbus_realize_and_unref(sbd, &error_fatal);
    sysbus_mmio_map(sbd, 0, CM_BASE);

    Chardev *fader_chr = djm_panel_init(m);

    djm_sh_init(m);
    cdj_speaker_chr_new(qemu_chr_find("speakers"), "djm900nxs2", DSP_RATE,
                        "the mixer's master", NULL);
    cdj_speaker_chr_new(qemu_chr_find("phones"), "djm900nxs2 headphones",
                        DSP_RATE, "the mixer's headphones", "headphones");

    for (int i = 0; i < ARRAY_SIZE(uarts); i++) {
        dev = qdev_new(TYPE_AM335X_UART);
        sbd = SYS_BUS_DEVICE(dev);
        qdev_prop_set_chr(dev, "chardev", i == FADER_UART ? fader_chr : serial_hd(i));
        sysbus_realize_and_unref(sbd, &error_fatal);
        sysbus_mmio_map(sbd, 0, uarts[i].base);
        sysbus_connect_irq(sbd, 0, qdev_get_gpio_in(DEVICE(m->intc), uarts[i].irq));
    }

    bool ethernet = djm_ethernet(m);

    for (int i = 0; i < ARRAY_SIZE(stubs); i++) {
        if (ethernet && stubs[i].base == CPSW_BASE) {
            continue;
        }
        am335x_stub_new(sys, stubs[i].name, stubs[i].base, stubs[i].size,
                        stubs[i].quirks, stubs[i].nquirks);
    }

    if (qemu_chr_find("hpi")) {
        uhpi_link_init(sys, &hpi_port, qemu_chr_find("hpi"));
    } else {
        djm_trace_window(sys, "djm900nxs2 gpmc cs1", HPI_BASE, 8 * MiB);
    }
    djm_trace_window(sys, "djm900nxs2 mmio", 0x40000000, 0x20000000);

    if (m->stats) {
        m->stats_timer = timer_new_ms(QEMU_CLOCK_VIRTUAL, djm_stats, m);
        timer_mod(m->stats_timer, 1000);
    }
}

static char *djm_get_main(Object *obj, Error **errp)
{
    return g_strdup(DJM_MACHINE(obj)->main_file);
}

static void djm_set_main(Object *obj, const char *v, Error **errp)
{
    g_free(DJM_MACHINE(obj)->main_file);
    DJM_MACHINE(obj)->main_file = g_strdup(v);
}

static char *djm_get_dsp(Object *obj, Error **errp)
{
    return g_strdup(DJM_MACHINE(obj)->dsp_file);
}

static void djm_set_dsp(Object *obj, const char *v, Error **errp)
{
    g_free(DJM_MACHINE(obj)->dsp_file);
    DJM_MACHINE(obj)->dsp_file = g_strdup(v);
}

static char *djm_get_sdsp(Object *obj, Error **errp)
{
    return g_strdup(DJM_MACHINE(obj)->sdsp_file);
}

static void djm_set_sdsp(Object *obj, const char *v, Error **errp)
{
    g_free(DJM_MACHINE(obj)->sdsp_file);
    DJM_MACHINE(obj)->sdsp_file = g_strdup(v);
}

static char *djm_get_wires(Object *obj, Error **errp)
{
    return g_strdup(DJM_MACHINE(obj)->wires);
}

static void djm_set_wires(Object *obj, const char *v, Error **errp)
{
    g_free(DJM_MACHINE(obj)->wires);
    DJM_MACHINE(obj)->wires = g_strdup(v);
}

static char *djm_get_clocklock(Object *obj, Error **errp)
{
    return g_strdup(DJM_MACHINE(obj)->clocklock);
}

static void djm_set_clocklock(Object *obj, const char *v, Error **errp)
{
    g_free(DJM_MACHINE(obj)->clocklock);
    DJM_MACHINE(obj)->clocklock = g_strdup(v);
}

static char *djm_get_dspwires(Object *obj, Error **errp)
{
    return g_strdup(DJM_MACHINE(obj)->dspwires);
}

static void djm_set_dspwires(Object *obj, const char *v, Error **errp)
{
    g_free(DJM_MACHINE(obj)->dspwires);
    DJM_MACHINE(obj)->dspwires = g_strdup(v);
}

static bool djm_get_stats(Object *obj, Error **errp)
{
    return DJM_MACHINE(obj)->stats;
}

static void djm_set_stats(Object *obj, bool v, Error **errp)
{
    DJM_MACHINE(obj)->stats = v;
}

static bool djm_get_idle(Object *obj, Error **errp)
{
    return !DJM_MACHINE(obj)->busy;
}

static void djm_set_idle(Object *obj, bool v, Error **errp)
{
    DJM_MACHINE(obj)->busy = !v;
}

static void djm_class_init(ObjectClass *oc, const void *data)
{
    MachineClass *mc = MACHINE_CLASS(oc);
    static const char * const valid_cpu_types[] = {
        ARM_CPU_TYPE_NAME("cortex-a8"),
        NULL
    };

    mc->desc = "Pioneer DJM-900NXS2 main CPU (AM335x, Cortex-A8)";
    mc->init = djm_init;
    mc->reset = djm_reset;
    mc->default_cpu_type = ARM_CPU_TYPE_NAME("cortex-a8");
    mc->valid_cpu_types = valid_cpu_types;
    mc->default_ram_size = 128 * MiB;
    mc->default_ram_id = "djm.ddr";
    mc->max_cpus = 1;

    object_class_property_add_str(oc, "main", djm_get_main, djm_set_main);
    object_class_property_set_description(oc, "main",
        "The update's main section: the NOR flash from its start");
    object_class_property_add_str(oc, "dsp", djm_get_dsp, djm_set_dsp);
    object_class_property_set_description(oc, "dsp",
        "The dsp section (AIS image), placed where the firmware loads it from");
    object_class_property_add_str(oc, "sdsp", djm_get_sdsp, djm_set_sdsp);
    object_class_property_set_description(oc, "sdsp",
        "The sdsp section (AIS image), placed where the firmware loads it from");
    object_class_property_add_str(oc, "wires", djm_get_wires, djm_set_wires);
    object_class_property_set_description(oc, "wires",
        "Main outputs wired to DSP GPIO inputs: bank.pin>dsp:gpio,...");
    object_class_property_add_str(oc, "dspwires", djm_get_dspwires,
                                  djm_set_dspwires);
    object_class_property_set_description(oc, "dspwires",
        "DSP outputs wired to the other DSP's GPIO inputs: "
        "src:gpio>dst:gpio,...");
    object_class_property_add_str(oc, "clocklock", djm_get_clocklock,
                                  djm_set_clocklock);
    object_class_property_set_description(oc, "clocklock",
        "A DSP input that rises ms after the last write to the clock "
        "generator: dsp:gpio:ms");
    object_class_property_add_bool(oc, "stats", djm_get_stats, djm_set_stats);
    object_class_property_set_description(oc, "stats",
        "Once a second report the PC and the interrupts taken");
    object_class_property_add_bool(oc, "idle", djm_get_idle, djm_set_idle);
    object_class_property_set_description(oc, "idle",
        "Sleep in the application's waiting loop (default on)");
}

static const TypeInfo djm_info = {
    .name = TYPE_DJM_MACHINE,
    .parent = TYPE_MACHINE,
    .instance_size = sizeof(DjmMachine),
    .class_init = djm_class_init,
    .interfaces = arm_machine_interfaces,
};

static void djm_register(void)
{
    type_register_static(&djm_info);
}

type_init(djm_register)
