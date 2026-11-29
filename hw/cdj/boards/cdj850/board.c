/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "cdj_common.h"
#include "cdj_gui_keys.h"
#include "dsp56300.h"
#include "dsp56371.h"
#include "xc/adc.h"
#include "xc/cmt.h"
#include "xc/dmac.h"
#include "xc/dsp_shi.h"
#include "xc/intc.h"
#include "xc/loader.h"
#include "xc/mtu2.h"
#include "xc/panel_link.h"
#include "xc/panel_peer.h"
#include "xc/port.h"
#include "xc/scif.h"
#include "xc/ser.h"
#include "xc/ssi.h"
#include "xc/usb.h"
#include "xc/vfd.h"
/*
 * Pioneer CDJ-850 MAIN board (Renesas SH7263, SH-2A) -- bring-up.
 *
 * The SoC is the SH7263 (SH-2A core, big-endian: this machine lives in the
 * sh4eb target, like the SH7269 GUI board, and runs with -cpu sh2a). The
 * service manual (CDJ-850 service manual, block diagram and parts list)
 * names the parts: IC103 is the MAIN CPU (SH7263), IC101 the MAIN
 * firmware flash (DYW1796, "FLASH ROM(32M)"), IC102 the work SDRAM
 * (K4S561632J-UC75, "SDRAM(256M)"), the bus clock is CLK_66M at 66 MHz for
 * flash and SDRAM, and the crystals are X101 33 MHz (CPU/bus PLL source on
 * EXTAL) and X102 48 MHz (USB clock).
 *
 * Memory map (SH7263 bus state controller areas; SDRAM belongs on CS3 when
 * only one SDRAM space is used, per the SH7262/SH7264 SDRAM app note):
 *   CS0  0x00000000  4 MB NOR flash (DYW1796, 32 Mbit = 4 MB).
 *   CS3  0x0C000000  32 MB SDRAM (K4S561632J, 256 Mbit = 32 MB).
 *   on-chip RAM 0xFFF80000 (SH7263: 64 KB high-speed + 16 KB retention;
 *     the reset SP vector is 0xFFF90000, the top of the 64 KB bank).
 *   on-chip peripherals 0xFFFC0000 up (BSC at 0xFFFC0000, CPG at 0xFFFE0000,
 *     ports at 0xFFFE3800+, all seen as literals in the boot block).
 *   Peripherals the firmware uses, with their models in xc/: USB host and
 *     function 0xFFFC1C00 (usb.c), INTC 0xFFFE0800 (intc.c), DMAC 0xFFFE1000
 *     (dmac.c), ports 0xFFFE3800 (port.c), SSU0 0xFFFE7000 (SPI to the audio
 *     DSP, dsp_shi.c), SCIF0 0xFFFE8000 (ASCII debug UART, 115200 8N1),
 *     SCIF1 0xFFFE8800 (clock-synchronous slave to the panel CPU,
 *     panel_peer.c), CMT0 0xFFFEC000 (1 ms RTOS tick, vector 142, level 8,
 *     cmt.c), SSI0/SSI1 0xFFFFC000 (PCM to the DSP's ESAI, ssi.c).
 *
 * Boards around the CPU (service manual 10.2): the audio DSP IC301
 * (DSP56371) takes SSU0 and the SSI pair and feeds the PCM1742 DAC IC302;
 * the CD servo IC201 (TC94A15FG) hangs off Port E (SRVBUS) and SSI3; the
 * panel CPU IC1007 drives both VFDs (DATA FL and JOG FL) and the keys, LEDs,
 * jog, rotary and faders; IC107 switches the one on-chip USB controller
 * between USB-A (host) and USB-B (PC mode).
 *
 * SH-2A as the firmware uses it: big-endian only; the 32-bit instruction
 * forms (movi20/movi20s, mov.b/w/l and movu.b/w with 12-bit displacements,
 * the bit operations bset.b/bclr.b/bld.b/bst.b) next to the 16-bit rts/n,
 * jsr/n and nott; no MMU and no SR.RB/BL/MD, so everything runs flat in
 * physical memory (0x0Cxxxxxx cached SDRAM, 0x2Cxxxxxx its uncached alias).
 *
 * Boot: through Pioneer's own bootloader in the NOR flash, the way the real
 * unit starts. scripts/firmware/cdj850/flash.py lays boot.bin at flash 0 and main_flat.bin
 * at 0x60000 (the updater's own offsets) in an otherwise-erased 4 MB image. SH-2A power-on reset loads PC from the vector
 * at 0 and SP from the vector at 4 (SH-2A Software Manual §3; SH7263 hardware
 * manual §5.2.3); the image holds PC = 0x00000100, SP = 0xFFF90000, with the
 * manual-reset copies at 8/12. There is no -kernel path: the MAIN region
 * starts with a 32-byte label, not code, and runs in place from flash.
 *
 * Flash layout of the C850MAIN.UPD update (a flat image, no section manifest
 * and no S-records; 2,156,300 bytes in 1.13) and of the 4 MB part:
 *   0x000000  stage-1 and stage-2 bootloader (reset PC 0x100, SP 0xFFF90000);
 *             stage 2 at 0x010000 is copied to SDRAM 0x0DDEFA20 and run there.
 *   0x020000  recovery image, packed like MAIN: BE32 length 0x01EC37, the
 *             stream, BE16 byte sum. Booted when MAIN fails its checksum.
 *   0x040000  erased gap.
 *   0x060000  MAIN label: "CDJ-850 MAIN" (16 bytes) and the version "1.13".
 *   0x060020  BE32 length of the packed stream (0x19E6E6 in 1.13), then the
 *             Okumura LZSS stream (4096-byte ring pre-filled with 0x20,
 *             first write position 4078), then a BE16 plain byte sum
 *             (& 0xFFFF) over the length word and the stream (0xFB71).
 *   0x3F0000  64 KB of settings, never touched by an update; the user's
 *             UTILITY settings and key states sit at 0x3F8000.
 * The bootloader sums 0x060020 .. 0x060024+len, and when the sum matches the
 * stored word it LZSS-decodes exactly len bytes to SDRAM 0x0C000000..
 * 0x0C38FFE0 (3,735,520 bytes) and jumps there; otherwise it repeats the
 * check and unpack on the recovery image.
 *
 * Service-mode USB updater (USB SELECT + RELOOP at power-on): it reads
 * C:/C850MAIN.UPD into a 4 MB buffer at 0x0C1E8E5C and runs FlashTask
 * (0x0C08E92C, worker 0x0C08EC44) in mode 6, which erases and programs the
 * 57 x 64 KB sectors 0x060000..0x3EFFFF and polls the flash RY/BY# line on
 * PC2 after each erase and word program. FlashTask compares the version
 * string at 0x060010 with the running one and, when they are equal, skips
 * the flashing and reports COMPLETE!, so an update meant for a deck already
 * on 1.13 needs a bumped version string.
 *
 * RTOS: a TOPPERS/uITRON-style kernel. Tasks come from static 20-byte
 * descriptors (entry, priority, stack size, stack pointer, name pointer);
 * kernel objects are allocated from pool 1 in SDRAM (0x0CEEFA20) and pool 2
 * in on-chip RAM (0xFFF86638), initialised at 0x0C0CDDCA. The tasks
 * that matter for boot, the panel and the USB stick are initTask, idleTASK,
 * FlashTask, serialTask, usbTask (0x0C10B34A), DjControlTask (0x0C014E14)
 * and DisplayTask (0x0C061454).
 */

/* DYW1796 32 Mbit = 4 MB: 63 x 64 KiB + 8 x 8 KiB = 4032 + 64 = 4096 KiB.
 * Top-boot shape mirrored from the cdj900's 32 Mbit part; the exact DYW1796
 * sector map is unverified (only erase/program care, and nothing programs
 * yet). */
/* K4S561632J 256 Mbit = 32 MB of 16-bit SDRAM on CS3. */

static const CdjBoardDesc cdj850_board = {
    .name = "cdj850",
    .dram_phys = 0x0C000000,
    .dram_size = 32 * MiB,
    .flash_phys = 0x00000000,
    .flash_size = 4 * MiB,
    .flash = { { 63, 64 * KiB }, { 8, 8 * KiB } },
    /* Unverified for the DYW1796 (Spansion 32 Mbit values, as on cdj900). */
    .flash_id = { 0x0001, 0x227e, 0x2220, 0x2200 },
    .flash_be = true,
    /* Power-on reset PC vector (flash offset 0); do not copy cdj900's. */
    .fw_entry = 0x00000100,
    /* Power-on reset SP vector (flash offset 4). */
    .init_sp = 0xFFF90000,
    /* 0 keeps the CPU's reset value (IMASK=15); cdj850_reset then clears
     * the SH-4-only RB/BL bits, which do not exist on the SH-2A (VBR=0
     * comes from the reset itself). The bootloader sets SR after that. */
    .init_sr = 0,
    .sr_seed_slot = 0,
    .sr_seed = 0,
    /* CLK_66M bus clock. Pphi (peripheral clock, 33 MHz max) feeds the timers,
     * not the bus; no timer is modelled yet, so this is currently inert. */
    .periph_hz = 66000000,
    /* No INTEVT trace window (the SH-4 CCN/INTC model does not apply). */
    .ccn_trace_lo = 1,
    .ccn_trace_hi = 0,
    .exit_report = NULL,
};

static const CdjGuiLayout cdj850_gui_layout = {
    .rot_off = 0x04,
    .jog_pos_off = 0x09,
    .jog_per_off = 0x0B,
    .jog_bits_off = 0x0D,
    .nudge_period = 556,
    .nudge_hard = 278,
};

static const CdjGuiKey cdj850_gui_keys[] = {
    { Q_KEY_CODE_SPC,           0x11, 0x02, "PLAY/PAUSE",   true  },
    { Q_KEY_CODE_C,             0x11, 0x04, "CUE",          true  },
    { Q_KEY_CODE_Q,             0x11, 0x08, "LOOP IN",      true  },
    { Q_KEY_CODE_W,             0x11, 0x10, "LOOP OUT",     true  },
    { Q_KEY_CODE_E,             0x11, 0x20, "RELOOP/EXIT",  true  },
    { Q_KEY_CODE_1,             0x12, 0x01, "BEAT 1",       true  },
    { Q_KEY_CODE_2,             0x12, 0x02, "BEAT 2",       true  },
    { Q_KEY_CODE_3,             0x12, 0x04, "BEAT 4",       true  },
    { Q_KEY_CODE_4,             0x12, 0x08, "BEAT 8",       true  },
    { Q_KEY_CODE_Z,             0x12, 0x20, "REV",          true  },
    { Q_KEY_CODE_J,             0x13, 0x02, "VINYL",        true  },
    { Q_KEY_CODE_P,             0x13, 0x08, "TEMPO",        true  },
    { Q_KEY_CODE_K,             0x13, 0x10, "MASTER TEMPO", true  },
    { Q_KEY_CODE_COMMA,         0x15, 0x02, "TRACK -",      true  },
    { Q_KEY_CODE_DOT,           0x15, 0x04, "TRACK +",      true  },
    { Q_KEY_CODE_BRACKET_LEFT,  0x15, 0x08, "SEARCH -",     true  },
    { Q_KEY_CODE_BRACKET_RIGHT, 0x15, 0x10, "SEARCH +",     true  },
    { Q_KEY_CODE_L,             0x16, 0x01, "PC/LINK",      true  },
    { Q_KEY_CODE_U,             0x16, 0x02, "USB",          true  },
    { Q_KEY_CODE_D,             0x16, 0x04, "DISC",         true  },
    { Q_KEY_CODE_B,             0x17, 0x01, "BROWSE",       true  },
    { Q_KEY_CODE_T,             0x17, 0x02, "TAG LIST",     true  },
    { Q_KEY_CODE_I,             0x17, 0x04, "INFO",         true  },
    { Q_KEY_CODE_M,             0x17, 0x08, "MENU",         true  },
    { Q_KEY_CODE_ESC,           0x17, 0x10, "BACK",         true  },
    { Q_KEY_CODE_LEFT,          0x17, 0x10, "BACK",         true  },
    { Q_KEY_CODE_BACKSPACE,     0x17, 0x10, "BACK",         true  },
    { Q_KEY_CODE_RET,           0x0D, 0x01, "ROTARY PUSH",  true  },
    { Q_KEY_CODE_KP_ENTER,      0x0D, 0x01, "ROTARY PUSH",  true  },
    { Q_KEY_CODE_RIGHT,         0x0D, 0x01, "ROTARY PUSH",  true  },
};

/*
 * CDJ-350: the same MAIN board (IC103 SH7263, IC301 DSP56371, IC102 32 MB
 * SDRAM, CDJ-350 service manual pp. 15/16/94) behind its own panel CPU. The
 * flash is IC101 DYW1792; its ID and sector map are unverified and taken from
 * the CDJ-850's.
 */
static const CdjBoardDesc cdj350_board = {
    .name = "cdj350",
    .dram_phys = 0x0C000000,
    .dram_size = 32 * MiB,
    .flash_phys = 0x00000000,
    .flash_size = 4 * MiB,
    .flash = { { 63, 64 * KiB }, { 8, 8 * KiB } },
    .flash_id = { 0x0001, 0x227e, 0x2220, 0x2200 },
    .flash_be = true,
    .fw_entry = 0x00000100,
    .init_sp = 0xFFF90000,
    .init_sr = 0,
    .sr_seed_slot = 0,
    .sr_seed = 0,
    .periph_hz = 66000000,
    .ccn_trace_lo = 1,
    .ccn_trace_hi = 0,
    .exit_report = NULL,
};

/* CDJ-350 panel report bits (panel_buttons_350 in xc/panel_peer.c). */
static const CdjGuiKey cdj350_gui_keys[] = {
    { Q_KEY_CODE_SPC,           0x11, 0x02, "PLAY/PAUSE",   true  },
    { Q_KEY_CODE_C,             0x11, 0x04, "CUE",          true  },
    { Q_KEY_CODE_Q,             0x11, 0x08, "LOOP IN",      true  },
    { Q_KEY_CODE_W,             0x11, 0x10, "LOOP OUT",     true  },
    { Q_KEY_CODE_E,             0x11, 0x20, "RELOOP/EXIT",  true  },
    { Q_KEY_CODE_1,             0x11, 0x40, "LOOP DIVIDE -", true },
    { Q_KEY_CODE_2,             0x11, 0x80, "LOOP DIVIDE +", true },
    { Q_KEY_CODE_B,             0x12, 0x01, "BPM LOCK",     true  },
    { Q_KEY_CODE_S,             0x11, 0x01, "USB STOP",         true  },
    { Q_KEY_CODE_M,             0x13, 0x01, "DISPLAY",         true  },
    { Q_KEY_CODE_COMMA,         0x13, 0x02, "TRACK -",      true  },
    { Q_KEY_CODE_DOT,           0x13, 0x04, "TRACK +",      true  },
    { Q_KEY_CODE_BRACKET_LEFT,  0x13, 0x08, "SEARCH -",     true  },
    { Q_KEY_CODE_BRACKET_RIGHT, 0x13, 0x10, "SEARCH +",     true  },
    { Q_KEY_CODE_X,             0x14, 0x01, "EJECT",        true  },
    { Q_KEY_CODE_J,             0x14, 0x02, "VINYL",        true  },
    { Q_KEY_CODE_K,             0x14, 0x04, "MASTER TEMPO", true  },
    { Q_KEY_CODE_P,             0x14, 0x08, "TEMPO",        true  },
    { Q_KEY_CODE_T,             0x15, 0x01, "TIME",         true  },
    { Q_KEY_CODE_ESC,           0x15, 0x02, "BACK",         true  },
    { Q_KEY_CODE_LEFT,          0x15, 0x02, "BACK",         true  },
    { Q_KEY_CODE_BACKSPACE,     0x15, 0x02, "BACK",         true  },
    { Q_KEY_CODE_A,             0x15, 0x04, "PLAYLIST",     true  },
    { Q_KEY_CODE_L,             0x16, 0x04, "COMPUTER",     true  },
    { Q_KEY_CODE_U,             0x16, 0x01, "USB",          true  },
    { Q_KEY_CODE_D,             0x16, 0x02, "DISC",         true  },
    { Q_KEY_CODE_RET,           0x0D, 0x01, "ROTARY PUSH",  true  },
    { Q_KEY_CODE_KP_ENTER,      0x0D, 0x01, "ROTARY PUSH",  true  },
    { Q_KEY_CODE_RIGHT,         0x0D, 0x01, "ROTARY PUSH",  true  },
};

/* SH-2A vector reset, after the SH7269 GUI board's sh7269_reset: reset the CPU
 * (which leaves SH-4-style pc=0xA0000000) and apply the board's vectors. */
static void cdj850_reset(void *opaque)
{
    SuperHCPU *cpu = opaque;
    CPUSH4State *env = &cpu->env;

    cpu_reset(CPU(cpu));
    env->pc = cdj_board->fw_entry;
    env->gregs[15] = cdj_board->init_sp;
    /* SH-2A has no MMU and runs privileged from reset. */
    env->mmucr = 0;
    /*
     * The SH-2A status register has no MD/RB/BL bits (SH-2A Software
     * Manual §2.2.2: only T/S/IMASK/M/Q/CS/BO exist; reset sets IMASK
     * and clears BO/CS, reserved bits read 0), but the sh4 target's
     * reset applies SH-4 semantics (MD|RB|BL|IMASK). A stale RB=1
     * selects the alternate R0-R7 bank for every translated TB, so the
     * pool-2 registration in the init-call chain (0x0C0C64B0 loads base
     * 0xFFF86638 into r4, then an ldc of a from-zero SR clears RB)
     * strands its r4/r5 in bank 1 and registers base 0 instead: every
     * pool-2 alloc NULLs and RTOS init halts with E_SYS at 0x0C0B8DBE
     * Clear the SH-4-only bits
     * at reset. MD stays set (the translator forces privileged mode
     * for SH-2A and keys memidx off it); IMASK stays set per the
     * manual.
     */
    env->sr &= ~((1u << SR_RB) | (1u << SR_BL));
    cdj850_panel_peer_reset_readouts();
}

/* On-chip RAM: 256 KB at 0xFFF80000, up to where the peripherals begin at
 * 0xFFFC0000 (same convention as the SH7269 board). Covers the 64 KB
 * high-speed bank the reset stack lives in plus the retention bank. */
#define CDJ850_OCRAM_BASE   0xFFF80000
#define CDJ850_OCRAM_SIZE   (256 * KiB)

/* CDJ850_TRACE=1 logs every access to the modelled devices with the guest
 * PC and virtual time, for bring-up gap analysis. */
static bool cdj850_trace(void)
{
    static int trace = -1;

    if (trace < 0) {
        const char *e = getenv("CDJ850_TRACE");

        trace = e && *e != '0';
    }
    return trace;
}

static uint64_t cdj850_vms(void)
{
    return qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) / 1000000;
}

/*
 * Cache control word at 0xFFFC1000: the first register the boot block
 * touches (writes 0, 0x808, 0x101, two readbacks). Storage only; no cache
 * is modelled, so any value reads back.
 */
typedef struct {
    MemoryRegion iomem;
    SuperHCPU *cpu;
    uint32_t ccr;
} Cdj850Ccr;

static uint64_t cdj850_ccr_read(void *opaque, hwaddr off, unsigned size)
{
    Cdj850Ccr *s = opaque;

    (void)off;
    (void)size;
    if (cdj850_trace()) {
        info_report("cdj850: ccr read = 0x%x at pc=0x%08x %" PRIu64 " ms",
                    s->ccr, s->cpu->env.pc, cdj850_vms());
    }
    return s->ccr;
}

static void cdj850_ccr_write(void *opaque, hwaddr off, uint64_t val,
                             unsigned size)
{
    Cdj850Ccr *s = opaque;

    (void)off;
    (void)size;
    if (cdj850_trace()) {
        info_report("cdj850: ccr write = 0x%x at pc=0x%08x %" PRIu64 " ms",
                    (unsigned)val, s->cpu->env.pc, cdj850_vms());
    }
    s->ccr = val;
}

static const MemoryRegionOps cdj850_ccr_ops = {
    .read = cdj850_ccr_read,
    .write = cdj850_ccr_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static const VMStateDescription vmstate_cdj850_ccr = {
    .name = "cdj850-ccr",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT32(ccr, Cdj850Ccr),
        VMSTATE_END_OF_LIST()
    }
};

static void cdj850_ccr_init(MemoryRegion *sysmem, SuperHCPU *cpu)
{
    Cdj850Ccr *s = g_new0(Cdj850Ccr, 1);

    s->cpu = cpu;
    vmstate_register_any(NULL, &vmstate_cdj850_ccr, s);
    memory_region_init_io(&s->iomem, NULL, &cdj850_ccr_ops, s,
                          "cdj850.ccr", 4);
    /* Priority 1: sh7263.internal covers this address. */
    memory_region_add_subregion_overlap(sysmem, 0xFFFC1000, &s->iomem, 1);
}

/* Port/PFC (0xFFFE3800), serial (0xFFFE7000) and mailbox (0xFFFFC000)
 * live in xc/, one file per peripheral family. */

/*
 * CCN audit shadow at 0xFF000000. The SH7263 has no SH-4-style CCN block,
 * but cdj_board_init maps the SH-4 CCN model there, whose accesses are
 * silent. This stub shadows it with identical semantics (EXPEVT/INTEVT
 * mirror the CPU state, every other register powers on zero) and reports
 * the first accesses with the guest PC, so a future MAIN gap at 0xFF00xxxx
 * shows up in the bring-up log instead of vanishing into the wrong model.
 */
#define CDJ850_CCNAUDIT_BASE  0xFF000000
#define CDJ850_CCNAUDIT_SIZE  0x30
#define CDJ850_CCNAUDIT_LOG   16

typedef struct {
    MemoryRegion iomem;
    SuperHCPU *cpu;
    uint8_t reg[CDJ850_CCNAUDIT_SIZE];
    unsigned accesses;
} Cdj850CcnAudit;

static uint64_t cdj850_ccnaudit_read(void *opaque, hwaddr off, unsigned size)
{
    Cdj850CcnAudit *s = opaque;
    uint64_t v = 0;
    unsigned i;

    if (off == 0x24) {
        return s->cpu->env.expevt;
    }
    if (off == 0x28) {
        return s->cpu->env.intevt;
    }
    for (i = 0; i < size; i++) {
        v = (v << 8) | s->reg[(off + i) & (CDJ850_CCNAUDIT_SIZE - 1)];
    }
    if (s->accesses < CDJ850_CCNAUDIT_LOG ||
        (s->accesses & 4095) == 0) {
        info_report("cdj850: ccn-audit read +0x%x size %u at pc=0x%08x #%u",
                    (unsigned)off, size, s->cpu->env.pc, s->accesses + 1);
    }
    s->accesses++;
    return v;
}

static void cdj850_ccnaudit_write(void *opaque, hwaddr off, uint64_t val,
                                  unsigned size)
{
    Cdj850CcnAudit *s = opaque;
    unsigned i;

    if (off == 0x24) {
        s->cpu->env.expevt = val;
    } else if (off == 0x28) {
        s->cpu->env.intevt = val;
    } else {
        for (i = 0; i < size; i++) {
            s->reg[(off + size - 1 - i) & (CDJ850_CCNAUDIT_SIZE - 1)] =
                val >> (8 * i);
        }
    }
    if (s->accesses < CDJ850_CCNAUDIT_LOG ||
        (s->accesses & 4095) == 0) {
        info_report("cdj850: ccn-audit write +0x%x size %u = 0x%x "
                    "at pc=0x%08x #%u", (unsigned)off, size, (unsigned)val,
                    s->cpu->env.pc, s->accesses + 1);
    }
    s->accesses++;
}

static const MemoryRegionOps cdj850_ccnaudit_ops = {
    .read = cdj850_ccnaudit_read,
    .write = cdj850_ccnaudit_write,
    .endianness = DEVICE_BIG_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static const VMStateDescription vmstate_cdj850_ccnaudit = {
    .name = "cdj850-ccn-audit",
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_UINT8_ARRAY(reg, Cdj850CcnAudit, CDJ850_CCNAUDIT_SIZE),
        VMSTATE_END_OF_LIST()
    }
};

static void cdj850_ccnaudit_init(MemoryRegion *sysmem, SuperHCPU *cpu)
{
    Cdj850CcnAudit *s = g_new0(Cdj850CcnAudit, 1);

    s->cpu = cpu;
    vmstate_register_any(NULL, &vmstate_cdj850_ccnaudit, s);
    memory_region_init_io(&s->iomem, NULL, &cdj850_ccnaudit_ops, s,
                          "cdj850.ccn-audit", CDJ850_CCNAUDIT_SIZE);
    /* Priority 1: the SH-4 CCN model from cdj_board_init covers this. */
    memory_region_add_subregion_overlap(sysmem, CDJ850_CCNAUDIT_BASE,
                                        &s->iomem, 1);
}

static void cdj_sh7263_init(MachineState *machine, const CdjBoardDesc *desc,
                            CdjPanelModel panel_model,
                            const CdjGuiKey *keys, unsigned n_keys)
{
    MemoryRegion *sysmem = get_system_memory();
    MemoryRegion *ocram = g_new(MemoryRegion, 1);
    SuperHCPU *cpu = cdj_board_init(machine, desc);
    uint8_t reset_word[2];

    if (machine->kernel_filename) {
        error_report("%s: no -kernel path; boot through the bootloader in "
                     "the NOR flash (MAIN_BOOT=flash, image from "
                     "scripts/firmware/cdj850/flash.py)", desc->name);
        exit(1);
    }
    /* The reset vectors are the first words of the flash; erased there means
     * an image built without the bootloader, and the CPU would run 0xFFFF. */
    physical_memory_read(desc->flash_phys, reset_word,
                         sizeof(reset_word));
    if (reset_word[0] == 0xFF && reset_word[1] == 0xFF) {
        error_report("%s: the NOR flash holds no bootloader; build it with "
                     "scripts/firmware/cdj850/flash.py from the prepared "
                     "firmware", desc->name);
        exit(1);
    }

    memory_region_init_ram(ocram, NULL, "cdj850.ocram", CDJ850_OCRAM_SIZE,
                           &error_fatal);
    memory_region_add_subregion(sysmem, CDJ850_OCRAM_BASE, ocram);

    /*
     * On-chip RAM above the peripherals (0xFFFF0000-0xFFFFFFFF): the boot
     * block zero-fills 0xFFFFFCA4-0xFFFFFEA3 descending, so this must be
     * RAM, not a log-and-discard stub. Priority 1 over sh7263.internal.
     * If a later gap lands a real peripheral in this window, carve it out
     * with a higher-priority overlap.
     */
    {
        MemoryRegion *hi = g_new(MemoryRegion, 1);

        memory_region_init_ram(hi, NULL, "cdj850.onchip-hi", 64 * KiB,
                               &error_fatal);
        memory_region_add_subregion_overlap(sysmem, 0xFFFF0000, hi, 1);
    }

    /*
     * Cache address/data arrays as plain RAM: no cache is modelled, and the
     * boot block writes a tag pattern across 0xF0800228-0xF0800418 that a
     * later readback must see. Same convention as the SH7269 board.
     */
    {
        MemoryRegion *cache = g_new(MemoryRegion, 1);
        MemoryRegion *cache_p0 = g_new(MemoryRegion, 1);

        memory_region_init_ram(cache, NULL, "cdj850.cache-sink", 0x1000000,
                               &error_fatal);
        memory_region_add_subregion(sysmem, 0xF0000000, cache);
        memory_region_init_ram(cache_p0, NULL, "cdj850.cache-p0-sink", 0x1000,
                               &error_fatal);
        memory_region_add_subregion(sysmem, 0xE0000000, cache_p0);
    }

    cdj850_ccr_init(sysmem, cpu);
    cdj850_intc_init(sysmem, cpu);
    cdj850_adc_init(sysmem, cpu);
    cdj850_dsp_init();
    cdj850_dsp_shi_init();
    dsp56300_init();
    cdj850_port_init(sysmem, cpu);
    cdj850_mtu2_init(sysmem, cpu);
    /* CD loader mechanism: reads PDDRL (port) and TIOC3C duty (mtu2). */
    cdj850_loader_init();
    cdj850_ser_init(sysmem, cpu);
    cdj850_scif_init(sysmem, cpu);
    /* Panel CPU on the SCIF1 link (needs the SCIF, INTC and port models). */
    cdj850_panel_peer_set_model(panel_model);
    cdj850_panel_peer_init();
    cdj850_ssi_init(sysmem, cpu);
    cdj850_cmt_init(sysmem, cpu);
    /* On-chip USB host/function module (needs the INTC and port models)
     * and the DMAC that carries its sector data. */
    cdj850_usb_init(sysmem, cpu);
    cdj850_dmac_init(sysmem, cpu);
    /* Audit the silent SH-4 CCN mapping (see the device comment). */
    cdj850_ccnaudit_init(sysmem, cpu);
    /* Panel link + VFD text window (MAIN-side model; panel CPU not
     * emulated). The window stays empty under -nographic. */
    panel_link_init();
    vfd_init(panel_model == CDJ_PANEL_CDJ350);
    cdj_gui_keys_set_layout(&cdj850_gui_layout);
    cdj_gui_keys_init(keys, n_keys, desc->name);
    cdj_gui_pointer_init();

    /* On-chip peripheral block (BSC/CPG, less CCR/INTC/CMT/ports modelled
     * above): every remaining access is logged rather than silently
     * reading zero. No A7 alias: SH-2A has no segments, and an alias could
     * shadow a real area. */
    create_unimplemented_device("sh7263.internal", 0xFFFC0000, 0x40000);
    /* Cache windows are RAM-backed sinks above; the P0 note stays for the
     * record of what the boot block touches (literals 0xF0000008,
     * 0xF0800008, 0xE0000000). */

    /* Unpopulated chip-select ranges: reads all ones, writes logged. */
    cdj_open_bus(sysmem, "sh7263.cs0-rest", 0x00400000, 0x03C00000);
    cdj_open_bus(sysmem, "sh7263.cs1", 0x04000000, 0x04000000);
    cdj_open_bus(sysmem, "sh7263.cs2", 0x08000000, 0x04000000);
    cdj_open_bus(sysmem, "sh7263.cs3-rest", 0x0E000000, 0x02000000);

    info_report("%s: boot through the bootloader in the NOR flash, "
                "entry 0x%08x, sp 0x%08x",
                desc->name, desc->fw_entry,
                desc->init_sp);
    qemu_register_reset(cdj850_reset, cpu);
}

static void cdj850_init(MachineState *machine)
{
    cdj_sh7263_init(machine, &cdj850_board, CDJ_PANEL_CDJ850,
                    cdj850_gui_keys, ARRAY_SIZE(cdj850_gui_keys));
}

static void cdj350_init(MachineState *machine)
{
    cdj_sh7263_init(machine, &cdj350_board, CDJ_PANEL_CDJ350,
                    cdj350_gui_keys, ARRAY_SIZE(cdj350_gui_keys));
}

static void cdj850_machine_init(MachineClass *mc)
{
    mc->desc = "Pioneer CDJ-850 (Renesas SH7263 / SH-2A), bring-up";
    mc->init = cdj850_init;
    mc->default_cpu_type = TYPE_SH2A_CPU;
    mc->default_ram_size = 32 * MiB;
}

DEFINE_MACHINE("cdj850", cdj850_machine_init)

static void cdj350_machine_init(MachineClass *mc)
{
    mc->desc = "Pioneer CDJ-350 (Renesas SH7263 / SH-2A), bring-up";
    mc->init = cdj350_init;
    mc->default_cpu_type = TYPE_SH2A_CPU;
    mc->default_ram_size = 32 * MiB;
}

DEFINE_MACHINE("cdj350", cdj350_machine_init)
