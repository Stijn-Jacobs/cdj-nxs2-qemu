/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The DSP56300 interpreter's state and what the chip around it (dsp56300.c)
 * calls in the interpreter (dsp56300_core.c). */
#ifndef CDJ_DSP56300_CORE_H
#define CDJ_DSP56300_CORE_H
#ifdef DSP_TEST_COMMON
#include <cdj_common.h>
#include <cdj_host_audio.h>
#else
#include "qemu/osdep.h"
#include "qemu/error-report.h"
#include "qemu/notify.h"
#include "migration/vmstate.h"
#include "cdj_host_audio.h"
#include "cdj_getenv.h"
#endif
#include "qemu/timer.h"
#include "dsp56300.h"
#ifndef DSP_TEST_COMMON
#include "qemu/main-loop.h"
#include "qemu/thread.h"
#include "system/runstate.h"
#endif

/*
 * DSP56371 (DSP56300 family) interpreter + peripherals.
 *
 * Memory map:
 *   P:$000000..$00FFFF  Program RAM (64K x 24-bit)
 *   P:$FF0000           Bootstrap ROM entry (boot mode 5: SHI slave SPI)
 *   X:$000000..$01FFFF  X Data RAM (128K x 24-bit)
 *   X:$FFFF80..$FFFFFF  On-chip peripherals (SHI, ESAI, PLL, INTC, ...)
 *   Y:$000000..$01FFFF  Y Data RAM (128K x 24-bit)
 *   Y:$FFFF80..$FFFFFF  On-chip peripherals (ESAI_1, Port E GPIO, Timer, ...)
 */

#define DSP_PRAM_SIZE   0x10000u
#define DSP_DRAM_SIZE   0x20000u
#define DSP_IO_BASE     0xFFFF80u
#define DSP_IO_SIZE     0x80u
#define DSP_BOOT_ROM    0xFF0000u
#define DSP_MASK24      0xFFFFFFu
#define DSP_PASS_COUNT_X 0x2Cu      /* the main loop's pass counter, X:$2C */
#define DSP_MASK56      0x00FFFFFFFFFFFFFFULL

/* SR bits */
#define SR_C            (1u << 0)
#define SR_V            (1u << 1)
#define SR_Z            (1u << 2)
#define SR_N            (1u << 3)
#define SR_U            (1u << 4)
#define SR_E            (1u << 5)
#define SR_L            (1u << 6)
#define DSP_SR_S        (1u << 7)
#define DSP_SR_I0       (1u << 8)
#define DSP_SR_I1       (1u << 9)
#define SR_IMASK_SHIFT  8
#define SR_S0           (1u << 10)
#define SR_S1           (1u << 11)
#define SR_LF           (1u << 15)
#define SR_FV           (1u << 16)

/* Peripheral addresses (6-bit offset from 0xFFFF80) */
#define IO_OFF(a)       ((a) - DSP_IO_BASE)
/* X peripherals */
#define XIO_HCSR        IO_OFF(0xFFFF91)
#define XIO_HTX         IO_OFF(0xFFFF93)
#define XIO_HRX         IO_OFF(0xFFFF94)
#define XIO_ESAI_TX0    IO_OFF(0xFFFFA0)
#define XIO_ESAI_RX0    IO_OFF(0xFFFFA8)
#define XIO_ESAI_RX1    IO_OFF(0xFFFFA9)
#define XIO_ESAI_RX2    IO_OFF(0xFFFFAA)
#define XIO_ESAI_RX3    IO_OFF(0xFFFFAB)
#define XIO_ESAI_SAISR  IO_OFF(0xFFFFB3)
#define XIO_ESAI_TCR    IO_OFF(0xFFFFB5)
#define XIO_ESAI_TCCR   IO_OFF(0xFFFFB6)
#define XIO_ESAI_RCR    IO_OFF(0xFFFFB7)
#define XIO_ESAI_RCCR   IO_OFF(0xFFFFB8)
/* Y peripherals */
#define YIO_ESAI1_RX0   IO_OFF(0xFFFF88)
#define YIO_ESAI1_RCR   IO_OFF(0xFFFF97)
#define YIO_PEDR        IO_OFF(0xFFFF9D)
#define YIO_PEDDR       IO_OFF(0xFFFF9E)
#define YIO_PECR        IO_OFF(0xFFFF9F)
#define YIO_PDRF        IO_OFF(0xFFFFF5)

#define HCSR_HEN        (1u << 0)
#define HCSR_HRNE       (1u << 17)
#define HCSR_HTDE       (1u << 15)

#define SAISR_RFS       (1u << 6)
#define SAISR_RDF       (1u << 8)
#define SAISR_TFS       (1u << 13)
#define SAISR_TDE       (1u << 15)

#define FIFO_CAP        512u

typedef struct {
    uint32_t buf[FIFO_CAP];
    uint32_t head;
    uint32_t tail;
    uint32_t count;
} DspFifo;

static inline void fifo_push(DspFifo *f, uint32_t v)
{
    if (f->count >= FIFO_CAP) {
        f->head = (f->head + 1) % FIFO_CAP;
        f->count--;
    }
    f->buf[f->tail] = v & DSP_MASK24;
    f->tail = (f->tail + 1) % FIFO_CAP;
    f->count++;
}

static inline bool fifo_pop(DspFifo *f, uint32_t *out)
{
    if (f->count == 0) {
        return false;
    }
    *out = f->buf[f->head];
    f->head = (f->head + 1) % FIFO_CAP;
    f->count--;
    return true;
}

typedef enum {
    DSP_OP_INVALID = 0,
    DSP_OP_NOP,
    DSP_OP_RTI,
    DSP_OP_INC_DEC,
    DSP_OP_RTS,
    DSP_OP_DO_FOREVER,
    DSP_OP_ENDDO,
    DSP_OP_STOP,
    DSP_OP_WAIT,
    DSP_OP_ANDI,
    DSP_OP_ORI,
    DSP_OP_SHIFT56,
    DSP_OP_SHIFT24,
    DSP_OP_JMP12,
    DSP_OP_JSR12,
    DSP_OP_JCC12,
    DSP_OP_JSCC12,
    DSP_OP_JMP24,
    DSP_OP_JSR24,
    DSP_OP_JCC24,
    DSP_OP_JSCC24,
    DSP_OP_BRA9,
    DSP_OP_BRA24,
    DSP_OP_LUA,
    DSP_OP_MOVEC_RR,
    DSP_OP_MOVEP_LOW,
    DSP_OP_MOVEC_05_IMM8,
    DSP_OP_MOVEC_05_IMM24,
    DSP_OP_MOVEC_05_MEM,
    DSP_OP_REP,
    DSP_OP_DO,
    DSP_OP_MOVEP_80,
    DSP_OP_MOVEP_MEM,
    DSP_OP_MOVE_DISP7,
    DSP_OP_JMP_EA,
    DSP_OP_JCC_EA,
    DSP_OP_JSR_EA,
    DSP_OP_JSCC_EA,
    DSP_OP_MPY_IMM,
    DSP_OP_MPYI,
    DSP_OP_DMAC_MPYSU,
    DSP_OP_MOVE_LONGDISP,
    DSP_OP_IMM_ALU_01,
    DSP_OP_BIT_OP,
    DSP_OP_BIT_BRANCH,
    DSP_OP_TCC,
    DSP_OP_PAR_UPDATE_RN,
    DSP_OP_PAR_XY_DUAL,
    DSP_OP_PAR_XY_DUAL_MAC,
    DSP_OP_PAR_XY_DUAL_NOALU,
    DSP_OP_PAR_IFCC,
    DSP_OP_PAR_REG_REG,
    DSP_OP_PAR_REG_REG_NOALU,
    DSP_OP_PAR_SHORT_IMM,
    DSP_OP_PAR_SHORT_IMM_NOALU,
    DSP_OP_PAR_CLASS1,
    DSP_OP_PAR_LONG_XY,
    DSP_OP_PAR_IMM24,
    DSP_OP_PAR_EA_MOVE,
    DSP_OP_PAR_EA_NOALU,
    DSP_OP_PAR_AA_MOVE,
    DSP_OP_PAR_AA_NOALU,
    DSP_OP_UNIMP,
} DspOpKind;

typedef struct {
    const void *handler;
    uint32_t imm;
    uint8_t  kind;
    uint8_t  words;
    uint8_t  alu;
    uint8_t  a;
#ifdef DSP_TEST_COMMON
    uint32_t op;
#endif
} DspInsn;

typedef struct Dsp56300 Dsp56300;

/*
 * The basic-block JIT (dsp56300_jit_x64.h) on x86-64 hosts other than
 * Windows; everywhere else the interpreter alone. CDJ_DSP_NOJIT=1 turns it
 * off at run time.
 */
#if defined(__x86_64__) && !defined(_WIN32)
#define DSP_JIT_X64 1
#define DSP_JIT_TYPES_ONLY
#include "dsp56300_jit_x64.h"
#undef DSP_JIT_TYPES_ONLY
#endif

struct Dsp56300 {
    /* Data ALU */
    union {
        struct {
            uint64_t a, b;  /* 56-bit in low 56 bits */
        };
        uint64_t acc[2];
    };
    union {
        struct {
            uint32_t x0, x1, y0, y1;
        };
        uint32_t xy[4];
    };

    /* AGU */
    uint32_t r[8], n[8], m[8];

    /* PCU */
    uint32_t pc, sr, omr, la, lc, sp, vba, sz, sc, ep;
    uint32_t ssh[16], ssl[16];
    uint32_t rep_pc, rep_remaining, rep_saved_lc;

    bool halted;
    bool yield_requested;
    bool wait_mode;
    bool stop_mode;
    bool in_boot_rom;

    /* Bootstrap mode 5 state */
    enum { BOOT_COUNT, BOOT_ADDR, BOOT_DATA, BOOT_RUN } boot_state;
    uint32_t boot_count, boot_left, boot_addr, boot_entry;
    uint32_t shi_acc;
    unsigned shi_nbytes;
    unsigned boot_segs;

    /* SHI FIFOs */
    DspFifo shi_rx;
    DspFifo shi_tx;
    uint32_t shi_tx_word;
    unsigned shi_tx_bytes_left;

    /* The board's serial inputs -> ESAI RX FIFOs (0..3 = RX0..RX3) */
    DspFifo ssi_rx[4];

    /* Audio output */
    CdjHostAudio *audio_sink;
    QEMUTimer *audio_timer;
    uint32_t audio_tick;
    int64_t audio_last_ns;      /* virtual time frames were counted up to */
    uint64_t audio_frac;        /* frame fraction, in ns * 44100 units */
    int64_t debug_next_ns;      /* next CDJ_DSP56K_DEBUG status line */
    int16_t left_sample;
    bool have_left;
    bool tfs_slot;
    bool esai_tx_written;
    uint8_t esai_rx_pending;
    bool esai_tx_irq;           /* TX interrupt requested, not yet taken */
    uint32_t unimp_logged;
    uint64_t esai_tx_words, esai_tx_nonzero, esai_rx_words;
    uint32_t esai_tx_peak;
    uint32_t shi_last_tx, shi_tx_logged;
    /* Instructions run per ESAI slot (88.2 kHz). The program takes about 720
     * per frame while playing and is driven by its ESAI interrupts, so the
     * count only has to cover that: 512, 1024 and 2048 give the same clean
     * output. The stopped loop cannot be skipped (it keeps clearing its
     * rings), and at 2048 it runs behind real time on a desktop host, which
     * leaves the host ring short when play starts.
     * The board's ops can set another; $CDJ_DSP56K_IPS overrides. */
    unsigned slot_budget;
    /*
     * The main loop (P:011E..01FB, ~72 instructions when nothing is due) runs
     * about 14 times a slot. A pass that changed no register, no memory and
     * no peripheral would repeat unchanged until the slot ends, so the rest
     * of the slot is skipped: the program keeps the chip's timing at a
     * fraction of the host time. Every pass ends in the SHI status routine,
     * which counts passes in X:$2C through A (P:0C4A-0C4E: A = X:$2C + X1,
     * a status rebuild each time A1 passes $7FFFFF), so the check sits on
     * that routine's NOP at P:0C4D, leaves A and X:$2C out, and adds the
     * skipped passes to A, so the status is rebuilt as often as on the chip.
     * That is the CDJ-850's program: the board's ops name the PC for its own,
     * $CDJ_DSP56K_IDLE_PC another, and $CDJ_DSP56K_IDLE_PC=0 turns it off.
     */
    uint32_t idle_pc;
    bool idle_seen, idle_dirty;
    uint8_t idle_regs[320];
    bool debug_enabled;
    bool play_pf_override;
    unsigned play_pf_bit;
    bool dspdreq_pin;
    /*
     * $CDJ_DSP_RTSTAT: worker pacing report every 5 s of virtual time, to
     * tell a DSP that falls behind the clock (host CPU) from a pacing fault.
     */
    bool rtstat;
    int64_t rt_next_ns, rt_virt0, rt_wall0, rt_cpu0;
    uint64_t rt_frames, rt_lost, rt_busy_ns, rt_skipped;
    Dsp56300BoardOps ops;
    uint64_t slots;             /* ESAI slots served, read by the browser page */

    /* Cross-thread state for non-icount worker mode */
    bool threaded;
    uint32_t main_pfdr;         /* atomic mirror: (pfdrh << 16) | pfdrl */
#ifndef DSP_TEST_COMMON
    QemuMutex lock;             /* protects DSP core state & SHI FIFOs */
    QemuMutex rx_lock;          /* leaf lock for ssi_rx[0..3] & esai_rx_words */
    QemuMutex irq_lock;         /* leaf lock for irq7_q */
    QEMUBH *irq_bh;
    uint8_t irq7_q[32];
    unsigned irq7_head, irq7_tail, irq7_count;
    QemuThread thread;
    VMChangeStateEntry *vmstate;
    Notifier exit;
    unsigned host_waiting;
    bool running;
    bool paused;
#endif

    uint32_t p[DSP_PRAM_SIZE];
    DspInsn icache[DSP_PRAM_SIZE];
    const void *decode_handler; /* native label, initialized by dsp_exec() */
    uint32_t x[DSP_DRAM_SIZE];
    uint32_t y[DSP_DRAM_SIZE];
    uint32_t x_io[DSP_IO_SIZE];
    uint32_t y_io[DSP_IO_SIZE];
#ifdef DSP_JIT_X64
    DspJitState jit;            /* host code; after the spans vmstate saves */
#endif
};

#ifdef DSP_JIT_X64
/* P-RAM changed: the JIT drops its blocks before it next runs one. */
static inline void dsp_jit_invalidate(Dsp56300 *d)
{
    d->jit.stale = true;
}
#endif

static inline const char *dsp_label(const Dsp56300 *d)
{
    return (d && d->ops.label) ? d->ops.label : "dsp56300";
}

static inline uint64_t dsp_vms(Dsp56300 *d)
{
    if (d && d->ops.vms) {
        return d->ops.vms(d->ops.opaque);
    }
#ifdef DSP_TEST_COMMON
    return 0;
#else
    return (uint64_t)qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL);
#endif
}

static inline bool dsp_trace_enabled(Dsp56300 *d)
{
    return d && d->ops.trace_enabled && d->ops.trace_enabled(d->ops.opaque);
}

static inline void dsp_set_dspdreq(Dsp56300 *d, bool level)
{
    if (d->ops.set_dspdreq) {
        d->ops.set_dspdreq(d->ops.opaque, level);
    }
}

static inline bool dsp_get_dspdreq(Dsp56300 *d)
{
    return d->ops.get_dspdreq && d->ops.get_dspdreq(d->ops.opaque);
}

static inline int32_t sext24(uint32_t v)
{
    v &= DSP_MASK24;
    return (v & 0x800000u) ? (int32_t)(v | 0xFF000000u) : (int32_t)v;
}

static inline void mem_write_p(Dsp56300 *d, uint32_t addr, uint32_t val)
{
    addr &= DSP_MASK24;
    if (addr < DSP_PRAM_SIZE) {
        d->idle_dirty = true;
        d->p[addr] = val & DSP_MASK24;
        d->icache[addr].handler = d->decode_handler;
        d->icache[addr].kind = DSP_OP_INVALID;
        if (addr > 0) {
            d->icache[addr - 1].handler = d->decode_handler;
            d->icache[addr - 1].kind = DSP_OP_INVALID;
        }
#ifdef DSP_JIT_X64
        dsp_jit_invalidate(d);
#endif
    }
}

#ifndef DSP_TEST_COMMON
void dsp_irq_bh(void *opaque);
#endif
uint32_t io_read_y(Dsp56300 *d, uint32_t addr);
void dsp_clear_icache(Dsp56300 *d);
bool step_one(Dsp56300 *d);
void dsp_run_cycles(Dsp56300 *d, unsigned budget);
bool dsp_esai_irq_ready(Dsp56300 *d);
void dsp_fire_irq(Dsp56300 *d, uint32_t vec);

#endif
