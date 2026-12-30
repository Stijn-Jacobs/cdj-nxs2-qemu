/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Offline runner for a C6747-class DSP booted from a TI AIS image, the way
 * the chip's ROM bootloader does it: the script's sections are loaded into
 * the C6747 memory map, its Set commands are applied, and the core starts at
 * the script's jump target in supervisor mode with GIE off. ROM functions
 * the script calls (the PLL setup) are listed, not run.
 *
 * The image is read at run time from the user's own firmware: a raw AIS
 * file, or an S-record file (gzip or plain) holding one, found by its magic.
 *
 * The EDMA3 channel controller is the decks' model (dsp_edma3.c), its
 * completion interrupt routed to whichever CPU interrupt the program's
 * INTMUX selects for it. The other peripherals are register memory: a write
 * is read back. On top of that only what a boot polls for is modelled:
 * McASP GBLCTL and its status registers, which are write-1-to-clear and
 * show nothing pending; PSC transitions; Timer64 counts, at the oscillator
 * clock against the core's clock as the program has set PLL0; and I2C0 as a
 * master whose every byte is acknowledged and moved at once, each message
 * printed as "i2c <slave>: <bytes>". At exit every peripheral
 * register touched is listed with its access counts, first PC and last
 * value; the ones no model stands behind are marked '!': the census of what
 * a board model still has to supply.
 *
 * The McASPs run on the board's audio clock, fs, against the core's clock:
 * each direction whose state machine and frame sync are out of reset takes
 * or gives one word per serializer per slot, through its AFIFO (or the
 * serializers' own buffers), and the FIFO raises the direction's DMA event
 * as the program has set its threshold. Receive slots carry the test tones
 * given with -tone; transmit slots are written to one WAV file per McASP.
 * SPI0 has a master on the other end: from the first -spi word on, it
 * clocks a 128-word frame each time the DSP toggles GP5[3], its ready line,
 * and takes the DSP's reply on the same clocks. SPI0 receives as the
 * TRM (SPRUFM4) has it: only while SPIGCR1.ENABLE is set, into SPIBUF and
 * behind it the one-word internal RXBUF, a receive DMA event each time a
 * word reaches SPIBUF while SPIINT0.DMAREQEN is set, and a word arriving
 * with both full overwrites RXBUF and sets OVRNINTFLG, an interrupt when
 * OVRNINTENA is set (event 37, SPI0_INT1, as the program's SPILVL routes it).
 *
 * With -spilink the master is another emulator instead, the XDJ-AZ's
 * MIXER_CONT on its LPSPI4: the runner listens on that loopback TCP port
 * and the stream is the wire, 16-bit words MSB first, the words the master
 * clocks one way and the DSP's the other. The master takes one reply word
 * per word it clocks from what has already arrived, so at each ready cue the
 * DSP's transmit DMA is run to its end and its words sent at once; then the
 * core waits for the 128 words its receive DMA is armed for. Nothing frames
 * the words but that DMA, as on the DSP's three-pin port: every word the
 * master sends reaches SPI0. -spiready listens on a second port and sends
 * the ready line's level, '0' or '1', at each edge, behind the reply the
 * DSP has loaded for the frame that edge cues. Start the runner first;
 * it accepts both connections before the core runs, and ends when the
 * master hangs up.
 *
 * -hpilink gives the UHPI a host on the other end (soc_uhpi.h): the host
 * pushes words through HPID, to RAM or to any peripheral register, and the
 * DSP sees the HPIC at 0x01E10030. A host's DSPINT is the CPU interrupt
 * INTMUX routes event 0x22 to. -hpiboot holds the core until the first
 * DSPINT and starts it at the word at 0x11800000, which the host has loaded
 * with the program and the entry; no image is read. -hpipreload loads the
 * image's AIS as -spilink's runs do, then holds the core the same way and
 * starts it at the AIS entry. The run ends when the host hangs up.
 *
 * -aisboot gives the core the boot ROM of a DSP that boots as an SPI slave
 * (soc_aisboot.h): the master MCU clocks the AIS in, the runner applies each
 * command as the ROM would and starts the core at the jump. The core is held
 * until then; no image is read. The reset pin the master drives stops the
 * core and restarts the handshake. -hpilink may be given too, for what the
 * host does over the UHPI once the core runs.
 *
 * -spiflash puts a serial flash with that image on SPI0 instead, for a
 * program that is the master there and reads its data from it (commands 03
 * and 0B). Its select is not looked at: a command starts when the program
 * enables SPI0, and lasts until it does so again. A byte takes its eight clocks, so SPIBUF still holds the one
 * before right after a write.
 *
 * -window gives EMIFA's second bank, 0x62000000, to an FPGA's shared
 * registers (fpga_window.h) and runs in step with the chips on its other
 * sides.
 *
 * usage: c6747run [-c cycles] [-sdram MiB] [-osc Hz] [-fs Hz] [-until pc]
 *                 [-count pc] [-log file] [-hot n] [-isr line] [-watch lo-hi]
 *                 [-tone mcasp.ser.slot:Hz[:dBFS]]... [-wav prefix]
 *                 [-spi word=value[@s]]... [-spilink port] [-spiready port]
 *                 [-spifree] [-spithread] [-gpiohigh pins] [-pcmlink port] [-pcmwait ms] [-rxleft] [-pace s]
 *                 [-pcmin lanes] [-pcmout lanes]
 *                 [-spilog file] [-spirxlog file] [-dump file] [-pollskip]
 *                 [-horizon off|shadow|on] [-hpilink port] [-hpiboot]
 *                 [-hpipreload] [-hpiverify image] [-hpiid value] [-hpilog file]
 *                 [-aisboot port] [-aisimage image] [-aislog file]
 *                 [-record file] [-replay file] <image>
 *   -c     the cycle budget; default 500,000,000, or without limit when
 *          -hpilink or -aisboot gives the core a host, which ends the run by
 *          hanging up
 *   -osc   the oscillator (OSCIN, AUXCLK); default 22.5792 MHz
 *   -fs    the audio frame rate; default 44.1 kHz
 *   -wclk  the GPIO input (16 * bank + bit) the board's word clock is on, a
 *          square wave of -fs; needs -aisboot
 *   -until stop when the core first runs the execute packet at pc (the
 *          program's main loop, say) and report the cycle it got there
 *   -count how many times the core runs the execute packet at pc
 *   -log   every bus write in order: "<pc> <addr> <value> <size>"
 *   -hot   print the n most sampled execute-packet addresses
 *   -isr   time spent serving CPU interrupt line, per entry and per second
 *   -watch every read and write of an L2 range, counted per address and PC
 *   -tone  a sine into receive serializer ser of McASP mcasp, slot slot,
 *          24-bit; tones on one slot add up
 *   -wav   <prefix>-mcasp<n>.wav, 32-bit, one channel per serializer and
 *          slot, serializer-major
 *   -spi   the frame word the master sends from second s on (default 0);
 *          word 127 is the checksum, always made good
 *   -spilink the master's wire on 127.0.0.1:port, in place of -spi
 *   -spiwords the words in a frame of a -spilink or -aisboot master,
 *          as many as the DSP's SPI DMA is armed for; default 128
 *   -aiscue the DSP GPIO (16 * bank + bit) whose edges ask the -aisboot
 *          master for a frame. The core never waits for it: each cue takes the
 *          latest whole frame, and the master gets the next edge, with the
 *          DSP's latest reply, once it has clocked the frame before
 *   -spiready the ready line's edges on 127.0.0.1:port
 *   -spilog every reply: "<seconds> <word>..."
 *   -spifree with -spilink, the core never waits for the master, which an
 *          emulated MCU cannot keep up with at 2000 frames a second: each
 *          cue takes the master's latest whole frame (the first 128 words
 *          after an edge), and only once the master has clocked that many
 *          does it get the next edge, with the DSP's latest reply; until the
 *          first frame the link is in step
 *   -spithread with -spilink, its replies and the ready line's edges are
 *          sent, in the same order, by a thread of their own
 *   -gpiohigh <bank>.<bit>[,...] the DSP's GPIO inputs the board holds high; the
 *          others read low. Not with -aisboot, whose master drives them
 *   -pcmlink audio in and out on 127.0.0.1:port, for a player's decks:
 *          each frame in is little-endian 32-bit samples, full scale; sample
 *          k is added to the receive word of lane k of -pcmin, and each
 *          frame out is the transmit words of the -pcmout lanes, sample k
 *          from lane k. A lane is mcasp.serializer.slot, the serializer by
 *          its AXR number and the slot of its TDM frame. Without them the
 *          frame in is 8 samples, McASP1 AXR1[0..3] slots 0 and 1
 *          (-pcmin 1.0.0,1.0.1,1.1.0,1.1.1,1.2.0,1.2.1,1.3.0,1.3.1), and
 *          the frame out 2 samples, the first transmit serializer of
 *          McASP1, AXR1[5], slots 0 and 1 (-pcmout 1.5.0,1.5.1). A frame in
 *          is taken at slot 0 of the receive McASP of the first -pcmin lane,
 *          and the output flushed with the transmit frames of the McASP of
 *          the first -pcmout lane: the core waits up to PCM_WAIT_MS (-pcmwait
 *          ms; negative waits as long as the sender is there) for a
 *          frame, so it keeps the sender's pace, and runs on with silence
 *          after that. A sender that has let a wait run out is quiet: the
 *          core does not wait for it again, but runs on silence and looks
 *          for its input every PCM_QUIET_FRAMES frames, until it sends
 *          again (a player sends nothing until its audio starts, and a
 *          wait on every frame held the core to 50 frames a second for
 *          that long). Input more than PCM_LAG_FRAMES behind is dropped,
 *          and until the core has caught up once, more than PCM_LAG_START.
 *          Output the far end is not reading is dropped too
 *   -pace  every <s> DSP seconds, the DSP seconds per host second over
 *          that stretch, the share of a host core the runner had and the
 *          host time it spent waiting for the pcm sender; default 10 with
 *          -pcmlink, else 0 (none). The run's totals since the core
 *          started are printed at the end either way
 *   -spirxlog every frame the master clocked since the cue before, as the
 *          DSP received it: "<seconds> <word>..."
 *   -dump  L2 then shared RAM, raw, as they are when the run ends
 *   -rxleft    the samples of -pcmlink come in left-justified and not as I2S:
 *              a program with a receive delay of 0 bits takes whole words
 *   -pollskip  while the core is in the XDJ mixer programs' main loop
 *          with no interrupt pending, move the clock on to the next
 *          McASP slot instead of running the loop. The loop only polls
 *          the timer for its pass statistics and a 1,000,000-tick LED
 *          toggle; all audio work is in the interrupts, so only those
 *          counters differ from a full run. The loop is found by its code
 *          (builtin_poll_sigs, one entry per program); a program without
 *          one runs unskipped. A core that does nothing but read one input
 *          pin sleeps as well until its boot master sends something
 *          (-aisboot without -hpilink and -wclk), and its clock
 *          stands still meanwhile.
 *   -pollsig <len>:<offset>=<word>[,<offset>=<word>...]  a loop of <len>
 *          bytes whose code has those words at those offsets from its head;
 *          repeat it for several programs. Given any, the built-in
 *          signatures are not used.
 *   -horizon how the core and the McASPs keep time. off, the default: the
 *          core runs to the next slot of any McASP. on: it runs to the next
 *          cycle a slot can raise an interrupt at, found by a dry run of the
 *          FIFOs and the channels' parameter sets; the slots before it are
 *          clocked when the core touches a peripheral or the RAM the McASP
 *          channels move (taken off the core's map), so the core sees what it
 *          sees with off. shadow: off, with the horizon worked out beside it
 *          and checked; both report how often the runner stepped, the
 *          interrupts that came before the horizon (none, if it holds) and
 *          the accesses to the RAM taken off the map
 *   -hpilink the UHPI host's wire on 127.0.0.1:port (soc_uhpi.h), accepted
 *          before the core runs; its cycles are applied where the core has
 *          got to when they arrive, also while it waits for -pcmlink
 *   -hpiboot hold the core until DSPINT, then start it at the boot word; no
 *          <image>
 *   -hpipreload with an <image>, load it and hold the core until DSPINT,
 *          then start it at the image's entry
 *   -hpiverify compare each word the host writes with the AIS in image, and
 *          report at the end how they differ, which script words the host did
 *          not write and where the core started
 *   -hpiid the value of the UHPI's REVID (0x01E10000), for a host that
 *          checks it before it loads the DSP; without it the register reads 0
 *   -hpilog the host's cycles as the UHPI model applies them, one per line
 *   -aisboot the SPI master's boot wire on 127.0.0.1:port (soc_aisboot.h),
 *          accepted before the core runs; the core starts at the AIS's jump
 *   -aisimage the AIS the master will send: a RequestCRC is answered with
 *          the CRC the image holds for it
 *   -aislog the boot ROM's transcript, one command per line
 *   -record what a run with -hpilink and -pcmlink gets from outside: the host's
 *          UHPI bytes, each lot with the core's cycle, and the audio frames in
 *   -replay a -record file in place of both links, with the <image>, or
 *          -hpiboot where the host loaded the program, and the
 *          -pcmin and -pcmout lanes the recorded run had: the same input at
 *          the same cycles as fast as the core runs, so two builds, or a module
 *          and the interpreter, can be compared on a player's own traffic
 */
#include <inttypes.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <zlib.h>

#include "c66x.h"
#include "c66x_ais.h"
#include "dsp_edma3.h"
#include "../common/fpga_window.h"
#include "host_sock.h"
#include "link_writer.h"
#include "soc_aisboot.h"
#include "soc_gpio.h"
#include "soc_hpishare.h"
#include "soc_uhpi.h"

#define L2_BASE     0x11800000u
#define L2_ALIAS    0x00800000u
#define L2_SIZE     0x00040000u
#define L1P_BASE    0x11E00000u
#define L1D_BASE    0x11F00000u
#define L1_SIZE     0x00008000u
#define SHRAM_BASE  0x80000000u
#define SHRAM_SIZE  0x00020000u
#define SDRAM_BASE  0xC0000000u

#define MCASP_BASE   0x01D00000u
#define MCASP_STRIDE 0x4000u
#define MCASP_GBLCTL  0x44
#define MCASP_RGBLCTL 0x60
#define MCASP_RMASK   0x64
#define MCASP_RFMT    0x68
#define MCASP_AFSRCTL 0x6C
#define MCASP_RTDM    0x78
#define MCASP_RSTAT   0x80
#define MCASP_XGBLCTL 0xA0
#define MCASP_XMASK   0xA4
#define MCASP_XFMT    0xA8
#define MCASP_AFSXCTL 0xAC
#define MCASP_ACLKXCTL 0xB0
#define ACLKXCTL_ASYNC (1u << 6)
#define MCASP_XTDM    0xB8
#define MCASP_XSTAT   0xC0
#define MCASP_SRCTL   0x180
#define MCASP_DATA    0x2000
#define MCASP_WFIFOCTL 0x1010
#define MCASP_RFIFOCTL 0x1018
#define FIFOCTL_ENA   (1u << 16)
/* The AFIFO's depth in words, each direction. */
#define MCASP_FIFO    64
#define MCASP_SERIALIZERS 16
#define SRMOD_TX      1
#define SRMOD_RX      2
/* Serializers and state machine out of reset, frame sync running. */
#define GBL_RX_RUN    0x0018u
#define GBL_TX_RUN    0x1800u

#define PSC0_BASE   0x01C10000u
#define PSC1_BASE   0x01E27000u
#define PSC_PTSTAT  0x128
#define PSC_MDSTAT  0x800
#define PSC_MDCTL   0xA00

#define PLL0_BASE   0x01C11000u
#define PLLCTL      0x100
#define PLLM        0x110
#define PLLDIV1     0x118
#define POSTDIV     0x128

#define TIMER0_BASE 0x01C20000u
#define TIMER_STRIDE 0x1000u
#define TIM_TIM12   0x10
#define TIM_TIM34   0x14
#define TIM_TCR     0x20

#define I2C0_BASE   0x01C22000u
#define I2C_ICSTR   0x08
#define I2C_ICDRR   0x18
#define I2C_ICSAR   0x1C
#define I2C_ICDXR   0x20
#define I2C_ICMDR   0x24
#define ICMDR_STT   (1u << 13)
/* Bus free, transmit and receive ready, access ready, stop seen. */
#define ICSTR_IDLE  0x3C

#define SPI0_BASE   0x01C41000u
#define FPGA_BASE   0x62000000u    /* EMIFA CS3 */
#define SPI_GCR1    0x04
#define SPI_INT0    0x08
#define SPI_FLG     0x10
#define SPI_DAT1    0x3C
#define SPI_BUF     0x40
#define SPI_DAT0    0x38
#define SPI_FMT0    0x50
#define GCR1_MASTER    (1u << 0)
#define GCR1_ENABLE    (1u << 24)
#define INT0_DMAREQEN  (1u << 16)
#define INT0_OVRNINTENA (1u << 6)
#define FLG_OVRNINTFLG (1u << 6)
#define FLG_RXINTFLG   (1u << 8)
#define SPIBUF_RXEMPTY (1u << 31)
#define SPIBUF_RXOVR   (1u << 30)
#define EVT_SPI0_INT1  37
#define SPI_FRAME_WORDS 128
/* The most words a master's frame can have: -spiwords sets the length a
 * linked or boot master's frame has, as the DSP's DMA is armed for it. */
#define SPI_MAX_WORDS 160
/* EDMA3 events of SPI0 receive and transmit. */
#define EVT_SPI0_RX 14
#define EVT_SPI0_TX 15
/* GP5[3], the line the DSP toggles each time it has re-armed its SPI
 * receive: the master's cue to clock the next frame. */
#define GPIO_OUT_DATA45 0x01E26064u
#define SPI_READY       (1u << 19)
/* How long after that cue the master's frame has arrived. */
#define SPI_FRAME_US    100
/* How long the core waits for the master's frame before it runs on without
 * it, as the DSP does on the board: the master clocks only on a ready edge,
 * so a frame that came short would otherwise stop both ends. */
#define SPI_LINK_WAIT_MS 2000
/* A boot master that has not clocked its frame after this many cues is asked
 * again: an edge it missed must not end the frames. */
#define AIS_ASK_AGAIN 64
/* GP2[1], which a boot master without -aiscue is not told of: a board may take
 * any pin's record for its ready line. SPI0 still has its turn after it, with
 * no frame in it. */
#define AIS_UNTOLD 33

/* -pcmlink: the most lanes a frame carries each way, how long the core
 * waits for a frame in, and how far behind the sender the input may fall: half
 * a second, so that a host busy for a moment costs no sound, but little until
 * the core has caught up once, for sound from before it ran only makes it late. */
#define PCM_LANES       32
#define PCM_WAIT_MS     20
#define PCM_LAG_FRAMES  22050
#define PCM_LAG_START   4410
#define PCM_OUT_FRAMES  256
#define PCM_QUIET_FRAMES 64

static int pcm_wait_ms = PCM_WAIT_MS;

#define UHPI_BASE   0x01E10000u
/* The word the host loads the entry into; the core starts there on DSPINT. */
#define BOOT_WORD   0x11800000u
#define EVT_HPI_DSPINT 0x22

#define INTMUX1     0x01800104u
/* C6747 DSP interrupt controller event of the EDMA3 CC's region 1
 * completion interrupt (EDMA3_CC0_INT1). */
#define EVT_EDMA_CC0_INT1 8

#define SAMPLE_CYCLES 10000

/* The idle loops -pollskip knows, by their code: words at offsets from the
 * loop's head, and the loop's length. A program has at most one of them.
 *
 * The XDJ-AZ mixer program's main loop: a callp to the timer-statistics
 * routine, then the argument move and the compare against the
 * 1,000,000-tick LED period. Those two words are the same in every build of
 * the loop; the callp and the branch back to the head are PC-relative and
 * their displacements differ from build to build, so they are not part of
 * the signature. The head is the callp, the word before the first match. */
typedef struct poll_sig {
    const char *name;
    uint32_t len;
    struct { uint32_t off, word; } w[4];
    unsigned nw;
} poll_sig;

static const poll_sig builtin_poll_sigs[] = {
    { "XDJ-AZ mixer main loop", 0x64,
      { { 0x04, 0x02280fd8 }, { 0x08, 0x002c89f8 } }, 2 },
};

/* The signatures -pollsig gave, which replace the built-in ones. */
#define MAX_POLL_SIGS 8
static poll_sig given_poll_sigs[MAX_POLL_SIGS];
static unsigned ngiven_poll_sigs;

/* -pollsig <len>:<offset>=<word>[,<offset>=<word>...], numbers in any base C
 * reads, at most four words. */
static int parse_poll_sig(const char *spec)
{
    poll_sig *sig = &given_poll_sigs[ngiven_poll_sigs];
    char *end;

    if (ngiven_poll_sigs == MAX_POLL_SIGS)
        return -1;
    sig->name = "-pollsig loop";
    sig->len = strtoul(spec, &end, 0);
    sig->nw = 0;
    while (*end == ':' || *end == ',') {
        if (sig->nw == sizeof(sig->w) / sizeof(sig->w[0]))
            return -1;
        sig->w[sig->nw].off = strtoul(end + 1, &end, 0);
        if (*end++ != '=')
            return -1;
        sig->w[sig->nw++].word = strtoul(end, &end, 0);
    }
    if (*end || !sig->len || !sig->nw)
        return -1;
    ngiven_poll_sigs++;
    return 0;
}

typedef struct reg_entry {
    uint32_t addr, val, first_pc;
    uint64_t reads, writes;
    int modelled;
} reg_entry;

/* One direction of a McASP: its serializers, in number order, and the
 * FIFO between them and the DMA port. Without the AFIFO the FIFO is the
 * serializers' own buffers, one slot deep. */
typedef struct mcasp_dir {
    uint8_t ser[MCASP_SERIALIZERS];
    unsigned nser, slots, slot;
    uint32_t fifo[MCASP_FIFO];
    unsigned head, count, depth, numevt;
    uint64_t xruns;
    uint32_t active;            /* the TDM slot mask */
    uint64_t start, slots_run;  /* slots clocked since core cycle start */
    uint64_t due;               /* the cycle slot slots_run is due */
    double due_frame;           /* the frame length due was set with; 0: stale */
    uint64_t frames;
    unsigned fmt_reg, mask_reg; /* its format registers' places in B.regs */
    uint32_t pcm_slots;         /* the slots a -pcmin or -pcmout lane is in */
} mcasp_dir;

/* One sample of a -pcmlink frame: the serializer and slot it is carried on. */
typedef struct pcm_lane {
    unsigned mcasp, ser, slot;
} pcm_lane;

/* A test tone into one receive serializer's slot. */
typedef struct tone {
    unsigned mcasp, ser, slot;
    double hz, amp, phase;
} tone;

/* A frame word the master sends from a given time on. */
typedef struct spi_set {
    double at;
    unsigned word;
    uint16_t val;
} spi_set;

typedef struct wav_out {
    FILE *f;
    int32_t *frame;
    unsigned channels;
    uint64_t frames;
} wav_out;

typedef struct timer64 {
    uint64_t base, cycle0;      /* the count was base at core cycle cycle0 */
    int running;
} timer64;

/* -record's file: chunks of { kind, bytes, cycle } and the bytes. 'H' is what
 * the UHPI host sent, applied at that cycle; 'P' is audio frames in, which
 * need no cycle: one is taken per receive frame. */
typedef struct rec_chunk {
    uint32_t kind, len;
    uint64_t cycle;
} rec_chunk;

/* Audio frames in one 'P' chunk. */
#define REC_FRAMES 1024

static struct {
    FILE *out;
    int32_t frames[REC_FRAMES * PCM_LANES];
    unsigned nframes;
    uint8_t *in;                /* -replay's file, NULL for none */
    size_t len, hpi_at, pcm_at; /* the next chunk of each kind */
    size_t pcm_used;            /* bytes taken of the chunk at pcm_at */
} R;

static struct {
    c66x_core *core;
    uint8_t *l2, *l1p, *l1d, *shram, *sdram;
    uint32_t sdram_size;
    reg_entry *regs;
    unsigned nregs, cap;
    uint32_t gblctl[3];
    mcasp_dir rx[3], tx[3];
    wav_out wav[3];
    tone tones[64];
    unsigned ntones;
    double fs;
    int wclk;                   /* the word clock's GPIO input, or -1 */
    int rx_left;                /* the wire in is left-justified, not I2S */
    CdjEdma3 edma;
    uint64_t port_words;
    uint64_t osc_hz;
    timer64 timer[2];
    uint8_t i2c_msg[64];
    unsigned i2c_len;
    uint32_t i2c_slave;
    const char *wav_prefix;
    uint16_t spi_frame[SPI_FRAME_WORDS], spi_reply[SPI_MAX_WORDS];
    uint16_t spi_rx[2 * SPI_MAX_WORDS];
    unsigned spi_words;         /* words of a linked master's frame */
    unsigned spi_nrx;
    uint32_t spi_buf, spi_rxbuf, spi_flg;
    int spi_rxbuf_full;
    uint64_t spi_reads, spi_dropped, spi_overruns;
    unsigned spi_replied;
    spi_set spi_sets[8192];
    unsigned nspi_sets;
    uint64_t spi_due, spi_frames;
    int spi_link, spi_ready;    /* the linked master's sockets, -1 for none */
    char spi_edge;              /* the ready level still to send, 0 for none */
    unsigned spi_wanted;        /* words the receive DMA waits for */
    unsigned ais_cue;           /* -aiscue's pin, 0 for none */
    int ais_driven, ais_level;  /* its level: the DSP's, and the last sent */
    uint16_t ais_frame[SPI_MAX_WORDS];      /* the boot master's latest */
    uint64_t ais_asked, ais_came;
    unsigned ais_late;          /* cues since it was asked, 0 when it has clocked */
    uint64_t spi_stalls;
    int spi_half;               /* a word's first byte when it came alone, else -1 */
    char spi_level;             /* the ready level last sent */
    int spi_free;               /* -spifree */
    link_writer *spi_writer;    /* -spithread */
    uint16_t free_frame[SPI_FRAME_WORDS], free_next[SPI_FRAME_WORDS];
    unsigned free_got;          /* words the master has clocked since its edge */
    int free_have;              /* free_frame holds a whole frame */
    int spi_closed;
    uint8_t *flash;             /* -spiflash */
    size_t flash_size;
    unsigned flash_sent;        /* bytes since the command */
    uint32_t flash_cmd, flash_at, flash_byte;
    uint64_t flash_due;         /* the cycle its byte is in, 0 for none */
    fpga_window *window;        /* -window */
    FILE *spi_log, *spi_rxlog;
    int pcm;                    /* -pcmlink's connection, -1 for none */
    int pcm_on;                 /* audio in and out: -pcmlink or -replay */
    pcm_lane pcm_in_lane[PCM_LANES], pcm_out_lane[PCM_LANES];
    unsigned pcm_nin, pcm_nlout;    /* lanes, so samples, per frame each way */
    uint8_t pcm_buf[4 * PCM_LANES * 2 * PCM_LAG_FRAMES];
    size_t pcm_at, pcm_have;    /* unread bytes are pcm_buf[pcm_at, pcm_have) */
    int32_t pcm_in[PCM_LANES], pcm_out[PCM_LANES * PCM_OUT_FRAMES];
    unsigned pcm_nout;
    uint8_t pcm_rest[4 * PCM_LANES];
    unsigned pcm_nrest;         /* bytes of a cut frame out that still have to go */
    uint64_t pcm_starved, pcm_dropped, pcm_lost;
    int pcm_quiet;              /* the sender let a wait run out */
    int pcm_caught_up;          /* the core has had to wait for the sender */
    uint64_t pcm_silent;        /* frames run on silence without a wait */
    double pcm_waited;          /* host seconds spent waiting for it */
    double pace_every;          /* -pace, in DSP seconds; 0 for none */
    double host_start, cpu_start;   /* when the core started, -1 before */
    double pace_host, pace_cpu, pace_waited;   /* at the last -pace line */
    uint64_t start_cycle, pace_cycle, pace_next;
    FILE *log;
    uint32_t poll_head;         /* -pollskip's loop, 0 for none */
    uint32_t poll_len;
    int poll_reached;
    uint64_t poll_skipped;
    uint32_t pin_addr, pin_val; /* the GPIO register a core reads over and over */
    uint64_t pin_reads;         /* how often in this step, since another access */
    double pin_waited;          /* host seconds slept in such a wait */
    uhpi *hpi;                  /* -hpilink's host, NULL for none */
    int hpi_held;               /* the core waits for DSPINT */
    uint32_t hpi_id;            /* -hpiid: what the UHPI's REVID reads */
    int hpi_preload;            /* it starts at hpi_entry, not the boot word */
    uint32_t hpi_entry, hpi_started;
    int hpi_dspint, hpi_line;   /* DSPINT, and the CPU line it is raising */
    int hpi_closed;
    hpi_share *share;           /* the UHPI's host's words of L2, or NULL */
    uint32_t share_id, share_at;    /* its number; how far the ring is taken */
    uint16_t share_shown[32];   /* blocks the host looks at */
    unsigned share_nshown;
    int share_named, share_on;  /* offered and not yet answered; the host has it */
    uint64_t share_words;       /* taken from the ring */
    aisboot *ais;              /* -aisboot's master, NULL for none */
    int ais_held;              /* the core waits for the boot ROM's jump */
    int ais_closed;
    int pollskip;
    int horizon;                /* -horizon: HZ_OFF, HZ_SHADOW or HZ_ON */
    uint64_t hz_at;             /* the horizon, valid while !hz_stale */
    int hz_stale;
    uint64_t hz_moves;          /* writes that made it stale */
    unsigned hz_quiet;          /* McASP events whose channel raises no interrupt */
    int stepping;               /* inside c66x_step */
    uint64_t step_end;          /* where that step ends */
    int catching;               /* clocking slots: the EDMA's own accesses */
    uint64_t next_due;          /* no slot is due before it; 0 to look */
    int edma_level;
    uint32_t guard[4][2];       /* RAM ranges taken off the core's map */
    unsigned nguard;
    int guard_failed;
    uint32_t guard_missed[2];   /* the range that could not be taken off */
    uint32_t hz_chain[16];      /* parameter sets the McASP channels run through */
    uint64_t hz_preds, hz_misses, hz_cuts, hz_guarded, hz_iters, hz_rises;
    uint64_t hz_installs, hz_unsure;
} B;

static const struct { uint32_t base, size; const char *name; } blocks[] = {
    { 0x01800000, 0x10000, "DSP INTC" },
    { 0x01810000, 0x10000, "PDC" },
    { 0x01820000, 0x10000, "SYS" },
    { 0x01840000, 0x10000, "cache/memory control" },
    { 0x01BC0000, 0x01000, "emulation" },
    { 0x01C00000, 0x08000, "EDMA3 CC" },
    { 0x01C08000, 0x00400, "EDMA3 TC0" },
    { 0x01C08400, 0x00400, "EDMA3 TC1" },
    { 0x01C10000, 0x01000, "PSC0" },
    { 0x01C11000, 0x01000, "PLL0" },
    { 0x01C14000, 0x01000, "SYSCFG" },
    { 0x01C20000, 0x01000, "Timer0" },
    { 0x01C21000, 0x01000, "Timer1" },
    { 0x01C22000, 0x01000, "I2C0" },
    { 0x01C23000, 0x01000, "RTC" },
    { 0x01C40000, 0x01000, "MMC/SD" },
    { 0x01C41000, 0x01000, "SPI0" },
    { 0x01C42000, 0x01000, "UART0" },
    { 0x01D00000, 0x04000, "McASP0" },
    { 0x01D04000, 0x04000, "McASP1" },
    { 0x01D08000, 0x04000, "McASP2" },
    { 0x01D0C000, 0x01000, "UART1" },
    { 0x01D0D000, 0x01000, "UART2" },
    { 0x01E10000, 0x01000, "UHPI" },
    { 0x01E12000, 0x01000, "SPI1" },
    { 0x01E26000, 0x01000, "GPIO" },
    { 0x01E27000, 0x01000, "PSC1" },
    { 0x01E28000, 0x01000, "I2C1" },
    { 0x68000000, 0x08000, "EMIFA" },
    { 0xB0000000, 0x08000, "EMIFB" },
};

static const char *block_name(uint32_t addr)
{
    for (unsigned i = 0; i < sizeof(blocks) / sizeof(blocks[0]); i++)
        if (addr - blocks[i].base < blocks[i].size)
            return blocks[i].name;
    return "?";
}

static uint8_t *ram(uint32_t addr)
{
    if (addr - L2_BASE < L2_SIZE)
        return B.l2 + (addr - L2_BASE);
    if (addr - L2_ALIAS < L2_SIZE)
        return B.l2 + (addr - L2_ALIAS);
    if (addr - L1P_BASE < L1_SIZE)
        return B.l1p + (addr - L1P_BASE);
    if (addr - L1D_BASE < L1_SIZE)
        return B.l1d + (addr - L1D_BASE);
    if (addr - SHRAM_BASE < SHRAM_SIZE)
        return B.shram + (addr - SHRAM_BASE);
    if (addr - SDRAM_BASE < B.sdram_size)
        return B.sdram + (addr - SDRAM_BASE);
    return NULL;
}

/* The McASP model reads its format registers for every word, and a program
 * touches a few hundred registers: they are found through an open-addressed
 * index into the table, which stays in first-touch order for the census. */
static unsigned *reg_index, reg_slots;     /* entry + 1, 0 for empty */

static unsigned *reg_slot(uint32_t addr)
{
    unsigned h = (addr >> 2) * 2654435761u & (reg_slots - 1);

    while (reg_index[h] && B.regs[reg_index[h] - 1].addr != addr)
        h = (h + 1) & (reg_slots - 1);
    return &reg_index[h];
}

static reg_entry *reg(uint32_t addr)
{
    unsigned *slot;

    if (reg_slots && *(slot = reg_slot(addr)))
        return &B.regs[*slot - 1];
    if (B.nregs == B.cap) {
        B.cap = B.cap ? 2 * B.cap : 256;
        B.regs = realloc(B.regs, B.cap * sizeof(*B.regs));
        free(reg_index);
        reg_slots = 4 * B.cap;
        reg_index = calloc(reg_slots, sizeof(*reg_index));
        for (unsigned i = 0; i < B.nregs; i++)
            *reg_slot(B.regs[i].addr) = i + 1;
    }
    reg_entry *r = &B.regs[B.nregs++];
    *r = (reg_entry){ .addr = addr, .first_pc = c66x_get_exec_pc(B.core) };
    /* Out of reset CPU interrupt n takes event n (SPRUFK5, 7.5.3.1). */
    if (addr - INTMUX1 < 12)
        r->val = 0x07060504 + (addr - INTMUX1) * 0x01010101;
    *reg_slot(addr) = B.nregs;
    return r;
}

/* Its place in B.regs, which stays when the table grows. */
static unsigned reg_number(uint32_t addr)
{
    const reg_entry *r = reg(addr);

    return r - B.regs;
}

static int mcasp_reg(uint32_t addr, unsigned *n, uint32_t *off)
{
    if (addr - MCASP_BASE >= 3 * MCASP_STRIDE)
        return 0;
    *n = (addr - MCASP_BASE) / MCASP_STRIDE;
    *off = (addr - MCASP_BASE) % MCASP_STRIDE;
    return 1;
}

static int mcasp_gbl(uint32_t off)
{
    return off == MCASP_GBLCTL || off == MCASP_RGBLCTL || off == MCASP_XGBLCTL;
}

static int mcasp_stat(uint32_t off)
{
    return off == MCASP_RSTAT || off == MCASP_XSTAT;
}

/* A PSC module's state follows its MDCTL at once: every transition the
 * boot starts with PTCMD has finished by the next PTSTAT read. */
static int psc_reg(uint32_t addr, uint32_t *base, uint32_t *off)
{
    if (addr - PSC0_BASE < 0x1000)
        *base = PSC0_BASE;
    else if (addr - PSC1_BASE < 0x1000)
        *base = PSC1_BASE;
    else
        return 0;
    *off = addr - *base;
    return 1;
}

/* SYSCLK1, the core's clock, as the program has set PLL0. */
static uint64_t dsp_hz(void)
{
    uint64_t hz = B.osc_hz;

    if (reg(PLL0_BASE + PLLCTL)->val & 1)
        hz = hz * ((reg(PLL0_BASE + PLLM)->val & 0x1F) + 1) /
             ((reg(PLL0_BASE + POSTDIV)->val & 0x1F) + 1);
    return hz / ((reg(PLL0_BASE + PLLDIV1)->val & 0x1F) + 1);
}

static timer64 *timer_reg(uint32_t addr, uint32_t *off)
{
    if (addr - TIMER0_BASE >= 2 * TIMER_STRIDE)
        return NULL;
    *off = (addr - TIMER0_BASE) % TIMER_STRIDE;
    return &B.timer[(addr - TIMER0_BASE) / TIMER_STRIDE];
}

static uint64_t timer_count(const timer64 *t)
{
    if (!t->running)
        return t->base;
    return t->base + (c66x_get_cycle(B.core) - t->cycle0) * B.osc_hz / dsp_hz();
}

static void timer_write(timer64 *t, uint32_t off, uint32_t val)
{
    uint64_t now = timer_count(t);

    t->cycle0 = c66x_get_cycle(B.core);
    if (off == TIM_TIM12)
        now = (now & ~0xFFFFFFFFull) | val;
    else if (off == TIM_TIM34)
        now = (now & 0xFFFFFFFFull) | (uint64_t)val << 32;
    else if (off == TIM_TCR)
        t->running = (val >> 6 & 3) != 0;
    t->base = now;
}

static void i2c_flush(void)
{
    if (!B.i2c_len)
        return;
    printf("i2c 0x%02x:", B.i2c_slave);
    for (unsigned i = 0; i < B.i2c_len; i++)
        printf(" %02x", B.i2c_msg[i]);
    printf("\n");
    B.i2c_len = 0;
}

static int mcasp_running(unsigned n, int tx)
{
    return (B.gblctl[n] & (tx ? GBL_TX_RUN : GBL_RX_RUN)) ==
           (tx ? GBL_TX_RUN : GBL_RX_RUN);
}

static uint32_t ror32(uint32_t v, unsigned n)
{
    n &= 31;
    return n ? v >> n | v << (32 - n) : v;
}

/* The serializers and slots the program has given a direction, read when
 * its state machine leaves reset. I2S (RMOD/XMOD 2) and TDM both count
 * their slots there; burst mode is one slot. */
static void mcasp_setup(unsigned n, int tx)
{
    uint32_t base = MCASP_BASE + n * MCASP_STRIDE;
    mcasp_dir *d = tx ? &B.tx[n] : &B.rx[n];
    uint32_t fsctl = reg(base + (tx ? MCASP_AFSXCTL : MCASP_AFSRCTL))->val;
    uint32_t fifoctl;

    d->nser = 0;
    for (unsigned s = 0; s < MCASP_SERIALIZERS; s++)
        if ((reg(base + MCASP_SRCTL + 4 * s)->val & 3) ==
            (tx ? SRMOD_TX : SRMOD_RX))
            d->ser[d->nser++] = s;
    d->slots = fsctl >> 7 & 0x1FF;
    if (d->slots < 2)
        d->slots = 1;
    d->active = reg(base + (tx ? MCASP_XTDM : MCASP_RTDM))->val;
    d->slot = d->slots - 1;
    d->head = d->count = 0;
    fifoctl = reg(base + (tx ? MCASP_WFIFOCTL : MCASP_RFIFOCTL))->val;
    d->depth = fifoctl & FIFOCTL_ENA ? MCASP_FIFO : d->nser;
    d->numevt = fifoctl & FIFOCTL_ENA ? fifoctl >> 8 & 0xFF : d->nser;
    if (!d->numevt || d->numevt > d->depth)
        d->numevt = d->depth;
    d->fmt_reg = reg_number(base + (tx ? MCASP_XFMT : MCASP_RFMT));
    d->mask_reg = reg_number(base + (tx ? MCASP_XMASK : MCASP_RMASK));
    d->pcm_slots = 0;
    for (unsigned k = 0; B.pcm_on && k < (tx ? B.pcm_nlout : B.pcm_nin); k++) {
        const pcm_lane *l = tx ? &B.pcm_out_lane[k] : &B.pcm_in_lane[k];

        if (l->mcasp == n)
            d->pcm_slots |= 1u << l->slot;
    }
    d->start = c66x_get_cycle(B.core);
    d->slots_run = 0;
    d->due_frame = 0;
    /* With ASYNC clear the transmitter has no clock of its own: its frame
     * sync and bit clock are the receiver's, so its slots are the
     * receiver's, whenever it was released from reset. */
    if (tx && !(reg(base + MCASP_ACLKXCTL)->val & ACLKXCTL_ASYNC) &&
        mcasp_running(n, 0) && B.rx[n].slots == d->slots) {
        d->start = B.rx[n].start;
        d->slots_run = B.rx[n].slots_run;
        d->slot = B.rx[n].slot;
    }
}

static void wav_header(wav_out *w)
{
    uint32_t data = w->frames * w->channels * 4;
    uint32_t hdr[11] = {
        0x46464952, 36 + data, 0x45564157, 0x20746D66, 16,
        1 | w->channels << 16, (uint32_t)B.fs, (uint32_t)B.fs * w->channels * 4,
        (w->channels * 4) | 32 << 16, 0x61746164, data,
    };

    fseek(w->f, 0, SEEK_SET);
    fwrite(hdr, sizeof(hdr), 1, w->f);
    fseek(w->f, 0, SEEK_END);
}

static void wav_open(unsigned n)
{
    wav_out *w = &B.wav[n];
    char path[512];

    if (!B.wav_prefix || w->f)
        return;
    snprintf(path, sizeof(path), "%s-mcasp%u.wav", B.wav_prefix, n);
    w->f = fopen(path, "wb");
    if (!w->f) {
        perror(path);
        return;
    }
    w->channels = B.tx[n].nser * B.tx[n].slots;
    w->frame = calloc(w->channels, 4);
    wav_header(w);
    printf("mcasp%u tx -> %s:", n, path);
    for (unsigned i = 0; i < B.tx[n].nser; i++)
        printf(" AXR%u[%u] ch %u-%u", n, B.tx[n].ser[i], i * B.tx[n].slots,
               (i + 1) * B.tx[n].slots - 1);
    printf("\n");
}

/* Host seconds on a clock: CLOCK_MONOTONIC for time passed,
 * CLOCK_PROCESS_CPUTIME_ID for the time this runner had a core. */
static double host_s(clockid_t clock)
{
    struct timespec t;

    clock_gettime(clock, &t);
    return t.tv_sec + t.tv_nsec / 1e9;
}

/* What the -pcmlink sender has sent so far, as far as the buffer holds. */
static void pcm_fill(void)
{
    ssize_t n;

    if (B.pcm_at > sizeof(B.pcm_buf) / 2) {
        memmove(B.pcm_buf, B.pcm_buf + B.pcm_at, B.pcm_have - B.pcm_at);
        B.pcm_have -= B.pcm_at;
        B.pcm_at = 0;
    }
    while (B.pcm_have < sizeof(B.pcm_buf) &&
           (n = sock_recv_now(B.pcm, B.pcm_buf + B.pcm_have, sizeof(B.pcm_buf) - B.pcm_have)) > 0)
        B.pcm_have += n;
}

static void rec_write(uint32_t kind, const void *bytes, size_t n)
{
    rec_chunk k = { kind, n, c66x_get_cycle(B.core) };

    fwrite(&k, sizeof(k), 1, R.out);
    fwrite(bytes, 1, n, R.out);
}

static void rec_flush_frames(void)
{
    if (R.nframes)
        rec_write('P', R.frames, R.nframes * 4 * B.pcm_nin);
    R.nframes = 0;
}

static void rec_frame(void)
{
    memcpy(R.frames + R.nframes * B.pcm_nin, B.pcm_in, 4 * B.pcm_nin);
    if (++R.nframes == REC_FRAMES)
        rec_flush_frames();
}

/* The first chunk of a kind from *at on; *at is left on it, or at the end. */
static const rec_chunk *rec_find(uint32_t kind, size_t *at)
{
    while (*at + sizeof(rec_chunk) <= R.len) {
        const rec_chunk *k = (const rec_chunk *)(R.in + *at);

        if (R.len - *at - sizeof(*k) < k->len)
            break;
        if (k->kind == kind)
            return k;
        *at += sizeof(*k) + k->len;
    }
    *at = R.len;
    return NULL;
}

/* The recording's next frame, silence after its last. */
static void rec_next_frame(void)
{
    const size_t frame = 4 * B.pcm_nin;
    const rec_chunk *k = rec_find('P', &R.pcm_at);

    if (!k) {
        memset(B.pcm_in, 0, frame);
        return;
    }
    memcpy(B.pcm_in, (const uint8_t *)(k + 1) + R.pcm_used, frame);
    R.pcm_used += frame;
    if (R.pcm_used + frame > k->len) {
        R.pcm_at += sizeof(*k) + k->len;
        R.pcm_used = 0;
    }
}

/*
 * Whether the -pcmlink sender has more within pcm_wait_ms. The UHPI's host is
 * served meanwhile: on the chip a host's read takes a fraction of a
 * microsecond, and one that waited for the core to go on would hold a host
 * that keeps its own time by the words it reads. Not in the middle of a step,
 * where a host's write could change the code that runs.
 */
static int pcm_await(void)
{
    double from = host_s(CLOCK_MONOTONIC), now = from;
    int left = pcm_wait_ms, ready;

    do {
        struct pollfd p[2] = { { .fd = B.pcm, .events = POLLIN } };
        int host = B.hpi && !B.stepping && !B.hpi_closed;

        if (host)
            p[1] = (struct pollfd){ .fd = uhpi_fd(B.hpi), .events = POLLIN };
        ready = poll(p, 1 + host, left);
        /* a host that hung up ends the run at the next step */
        if (ready > 0 && host && p[1].revents && uhpi_serve(B.hpi, 0) < 0)
            B.hpi_closed = 1;
        ready = ready > 0 && p[0].revents;
        now = host_s(CLOCK_MONOTONIC);
        left = pcm_wait_ms - (int)((now - from) * 1000);
    } while (!ready && left > 0);
    B.pcm_waited += now - from;
    return ready;
}

/* The next frame in from the -pcmlink sender. */
static void pcm_link_frame(void)
{
    const size_t frame = 4 * B.pcm_nin;
    size_t lag;
    static unsigned frames, quiet;

    /* Read ahead now and then, so the lag below is measured; a quiet
     * sender only every PCM_QUIET_FRAMES. */
    if (B.pcm_have - B.pcm_at < frame ? !B.pcm_quiet || ++quiet % PCM_QUIET_FRAMES == 0
                                      : ++frames % 1024 == 0)
        pcm_fill();
    if (B.pcm_have - B.pcm_at >= frame)
        B.pcm_quiet = 0;
    while (B.pcm_have - B.pcm_at < frame) {
        size_t had = B.pcm_have - B.pcm_at;

        B.pcm_caught_up = 1;
        if (B.pcm_quiet) {
            memset(B.pcm_in, 0, frame);
            B.pcm_silent++;
            return;
        }
        /* Nothing in time, or the sender has hung up: silence. */
        if (!pcm_await() || (pcm_fill(), B.pcm_have - B.pcm_at == had)) {
            memset(B.pcm_in, 0, frame);
            B.pcm_starved++;
            B.pcm_quiet = 1;
            return;
        }
    }
    lag = frame * (B.pcm_caught_up ? PCM_LAG_FRAMES : PCM_LAG_START);
    if (B.pcm_have - B.pcm_at > lag) {
        size_t skip = (B.pcm_have - B.pcm_at - frame * PCM_LAG_START / 2) / frame * frame;
        static int said;

        if (B.pcm_caught_up && !said++)
            fprintf(stderr, "pcm: more than %d frames behind the sender, %zu dropped (said once)\n", PCM_LAG_FRAMES,
                    skip / frame);
        B.pcm_at += skip;
        B.pcm_dropped += skip / frame;
    }
    memcpy(B.pcm_in, B.pcm_buf + B.pcm_at, frame);
    B.pcm_at += frame;
}

/* The next frame in, at the start of a receive frame of the first lane's
 * McASP. */
static void pcm_next(void)
{
    if (R.in)
        rec_next_frame();
    else
        pcm_link_frame();
    if (R.out)
        rec_frame();
}

static void pcm_flush(void)
{
    size_t out = 4 * B.pcm_nlout, len = B.pcm_nout * out;
    ssize_t n;

    if (B.pcm < 0) {
        B.pcm_nout = 0;
        return;
    }
    B.pcm_nout = 0;
    /* A frame cut short would shift every later one: its rest goes first, and
     * until it has gone nothing else does. Waiting for a listener that does
     * not read would hold the core. */
    if (B.pcm_nrest) {
        n = sock_send_now(B.pcm, B.pcm_rest, B.pcm_nrest);
        if (n > 0) {
            B.pcm_nrest -= n;
            memmove(B.pcm_rest, B.pcm_rest + n, B.pcm_nrest);
        }
        if (B.pcm_nrest) {
            B.pcm_lost += len / out;
            return;
        }
    }
    n = sock_send_now(B.pcm, B.pcm_out, len);
    if (n < 0)
        n = 0;
    if (n % out) {
        B.pcm_nrest = out - n % out;
        memcpy(B.pcm_rest, (uint8_t *)B.pcm_out + n, B.pcm_nrest);
    }
    B.pcm_lost += (len - n) / out;
}

/* The wire a player's sound comes in on is I2S, unless -rxleft says that the
 * board's converters send left-justified words, whose first bit comes with the
 * frame sync's edge: a program without a receive delay then takes them whole.
 * Nothing the program sets tells the two apart. On I2S a word's first bit comes one
 * bit clock after the frame sync's edge. A program that sets a receive delay of
 * one bit (RDATDLY, bits 17:16 of RFMT) takes whole words. One that sets none
 * samples its first bit a clock before the word's, so it receives the word a
 * place lower, its top bit the one before; the mixer programs drop that bit.
 * Nothing of the kind on the way out, though the transmit format is the same:
 * those programs saturate the master, booth and headphone lanes at 32 bits and
 * send them whole, so their wire has no delay, and moving a word up here would
 * cut its top bit: a loud passage under an effect then jumps from one end of the
 * scale to the other. Only the mix before the master section is sent a place
 * lower, by the program itself. */
static unsigned wire_late(uint32_t fmt)
{
    return !B.rx_left && (fmt >> 16 & 3) == 0;
}

/* The receive format unit: the slot's word rotated right (RROT, a nibble a
 * step), and then the bits outside RMASK filled (RPAD) with 0, with 1 or with
 * bit RPBIT of the rotated word, which extends the sign of a sample the
 * program wants right-justified. */
static uint32_t rx_format(uint32_t word, uint32_t fmt, uint32_t mask)
{
    unsigned pad = fmt >> 13 & 3;

    word = ror32(word, 4 * (fmt & 7));
    if (pad == 1 || (pad == 2 && word >> (fmt >> 8 & 31) & 1))
        return word | ~mask;
    return word & mask;
}

/* The receive word a serializer's slot carries: the tones on it, 24-bit
 * left-justified in the 32-bit slot, through the wire and the program's
 * receive format. */
static uint32_t mcasp_rx_word(unsigned n, unsigned ser, unsigned slot,
                              uint32_t fmt, uint32_t mask)
{
    double v = 0;

    for (unsigned i = 0; i < B.ntones; i++) {
        tone *t = &B.tones[i];

        if (t->mcasp == n && t->ser == ser && t->slot == slot)
            v += t->amp * sin(t->phase);
    }
    if (B.pcm_on)
        for (unsigned k = 0; k < B.pcm_nin; k++) {
            pcm_lane *l = &B.pcm_in_lane[k];

            if (l->mcasp == n && l->ser == ser && l->slot == slot)
                v += B.pcm_in[k] / 2147483648.0;
        }
    int32_t sample = lrint(v * 8388607.0);
    if (sample > 8388607)
        sample = 8388607;
    if (sample < -8388608)
        sample = -8388608;
    return rx_format((uint32_t)sample << 8 >> wire_late(fmt), fmt, mask);
}

static void fifo_push(mcasp_dir *d, uint32_t val)
{
    if (d->count == d->depth) {
        d->xruns++;
        return;
    }
    d->fifo[(d->head + d->count++) % MCASP_FIFO] = val;
}

static uint32_t fifo_pop(mcasp_dir *d)
{
    uint32_t val;

    if (!d->count) {
        d->xruns++;
        return 0;
    }
    val = d->fifo[d->head];
    d->head = (d->head + 1) % MCASP_FIFO;
    d->count--;
    return val;
}

/* The FIFO asks the DMA for a transfer whenever it holds numevt words to
 * read, or has room for numevt words from the transmit buffer: at the start
 * the transmit side fills it whole. */
static void mcasp_dma(unsigned n, int tx)
{
    mcasp_dir *d = tx ? &B.tx[n] : &B.rx[n];

    while (tx ? d->depth - d->count >= d->numevt : d->count >= d->numevt) {
        unsigned before = d->count;

        cdj_edma3_event(&B.edma, 2 * n + tx);
        if (d->count == before)
            break;
    }
}

static uint32_t mcasp_port_read(unsigned n)
{
    return fifo_pop(&B.rx[n]);
}

static void mcasp_port_write(unsigned n, uint32_t val)
{
    fifo_push(&B.tx[n], val);
}

/* One slot of one direction has come round. Each serializer takes or gives
 * its word: a transmit word as the serializer shifts it out (rotate right,
 * then mask) into that McASP's WAV file, one channel per serializer and
 * slot, serializer-major. The last slot closes a frame. */
static void mcasp_slot(unsigned n, int tx)
{
    mcasp_dir *d = tx ? &B.tx[n] : &B.rx[n];
    wav_out *w = &B.wav[n];
    uint32_t fmt = B.regs[d->fmt_reg].val, mask = B.regs[d->mask_reg].val;
    int pcm;

    if (++d->slot >= d->slots)
        d->slot = 0;
    pcm = d->pcm_slots >> d->slot & 1;
    if (B.pcm_on && !tx && d->slot == 0 && n == B.pcm_in_lane[0].mcasp)
        pcm_next();
    if (d->active >> d->slot & 1) {
        for (unsigned i = 0; i < d->nser; i++) {
            if (!tx) {
                fifo_push(d, pcm || B.ntones ?
                          mcasp_rx_word(n, d->ser[i], d->slot, fmt, mask) : 0);
                continue;
            }
            uint32_t val = ror32(fifo_pop(d), 4 * (fmt & 7)) & mask;
            if (w->frame)
                w->frame[i * d->slots + d->slot] = val;
            if (pcm)
                for (unsigned k = 0; k < B.pcm_nlout; k++) {
                    pcm_lane *l = &B.pcm_out_lane[k];

                    if (l->mcasp == n && l->ser == d->ser[i] &&
                        l->slot == d->slot)
                        B.pcm_out[B.pcm_nout * B.pcm_nlout + k] = (int32_t)val;
                }
        }
        mcasp_dma(n, tx);
    }
    if (d->slot != d->slots - 1)
        return;
    d->frames++;
    if (B.pcm_on && tx && n == B.pcm_out_lane[0].mcasp &&
        ++B.pcm_nout == PCM_OUT_FRAMES)
        pcm_flush();
    if (tx && w->f) {
        fwrite(w->frame, 4, w->channels, w->f);
        w->frames++;
    } else if (!tx) {
        for (unsigned i = 0; i < B.ntones; i++)
            if (B.tones[i].mcasp == n)
                B.tones[i].phase = fmod(B.tones[i].phase +
                                        2 * M_PI * B.tones[i].hz / B.fs,
                                        2 * M_PI);
    }
}

/* Every slot due by the core's present cycle, and the cycle the next one is
 * due. The audio clock is the board's, fs; the core's clock is whatever
 * the program has set PLL0 to. */
static uint64_t mcasp_clock(void)
{
    uint64_t now = c66x_get_cycle(B.core), next = UINT64_MAX;
    double frame = dsp_hz() / B.fs;

    for (unsigned n = 0; n < 3; n++)
        for (int tx = 0; tx < 2; tx++) {
            mcasp_dir *d = tx ? &B.tx[n] : &B.rx[n];

            if (!mcasp_running(n, tx) || !d->nser)
                continue;
            /* The next slot's cycle is kept between calls: this runs before
             * every core step, and most steps clock no slot. */
            if (d->due_frame != frame) {
                d->due = d->start + llround(frame * d->slots_run / d->slots);
                d->due_frame = frame;
            }
            while (d->due <= now) {
                B.catching = 1;
                mcasp_slot(n, tx);
                B.catching = 0;
                d->slots_run++;
                d->due = d->start + llround(frame * d->slots_run / d->slots);
                d->due_frame = frame;
            }
            if (d->due < next)
                next = d->due;
        }
    return next;
}

/* -horizon. off: the core runs to the next slot of any McASP and every slot
 * is clocked as it comes due, the control. on: the core runs to the horizon,
 * the next cycle at which a slot can raise an interrupt, and the slots before
 * it are clocked when the core next reads or writes a peripheral register or
 * RAM a McASP channel moves (taken off the core's map for that), and at the
 * horizon. The core sees every slot in the order the control shows it.
 * shadow: as off, with the horizon worked out beside it, an interrupt that
 * comes before it counted as a miss, and the RAM taken off the map, its
 * accesses counted. */
enum { HZ_OFF, HZ_SHADOW, HZ_ON };

/* How far the dry run looks ahead for an interrupt, in slots of one McASP
 * direction. */
#define HZ_SLOTS 512

#define EDMA_EER   (EDMA3_BASE + 0x1020)
#define EDMA_PARAM (EDMA3_BASE + 0x4000)
#define EDMA_OPT_SYNCDIM (1u << 2)
#define EDMA_OPT_TCINTEN (1u << 20)

static int mcasp_port(uint32_t addr);

/* McASP n's receive direction is McASP DMA event 2n, its transmit 2n + 1. */
static mcasp_dir *mcasp_event_dir(unsigned i)
{
    return i & 1 ? &B.tx[i / 2] : &B.rx[i / 2];
}

static int mcasp_event_live(unsigned i)
{
    return mcasp_running(i / 2, i & 1) && mcasp_event_dir(i)->nser;
}

static uint64_t mcasp_due(mcasp_dir *d, double frame)
{
    if (d->due_frame != frame) {
        d->due = d->start + llround(frame * d->slots_run / d->slots);
        d->due_frame = frame;
    }
    return d->due;
}

/* Every slot due by now, the earliest first, in event order at one cycle:
 * the control's order. */
static void mcasp_catch_up(uint64_t now)
{
    double frame = 0;
    uint64_t dues[6], moves = B.hz_moves - 1;

    if (B.catching || now < B.next_due)
        return;
    B.catching = 1;
    for (;;) {
        unsigned first = 0;

        /* At the start, and after a slot whose transfers moved the clocks. */
        if (moves != B.hz_moves) {
            moves = B.hz_moves;
            frame = dsp_hz() / B.fs;
            for (unsigned i = 0; i < 6; i++)
                dues[i] = mcasp_event_live(i) ? mcasp_due(mcasp_event_dir(i), frame)
                                              : UINT64_MAX;
        }
        for (unsigned i = 1; i < 6; i++)
            if (dues[i] < dues[first])
                first = i;
        if (dues[first] == UINT64_MAX || dues[first] > now) {
            B.next_due = dues[first];
            break;
        }
        mcasp_slot(first / 2, first & 1);
        mcasp_event_dir(first)->slots_run++;
        mcasp_event_dir(first)->due_frame = 0;
        dues[first] = mcasp_due(mcasp_event_dir(first), frame);
    }
    B.catching = 0;
}

static uint32_t edma_word(uint32_t addr)
{
    return cdj_edma3_read(&B.edma, addr);
}

/* The dry run of one McASP direction: its slot clock and FIFO count, and its
 * channel's parameter set (event i is set i), moved on as mcasp_slot,
 * mcasp_dma and the EDMA would move them, with no data. The directions run
 * apart: a transfer that reaches another one's FIFO or set is one the dry run
 * cannot follow. */
typedef struct hz_run {
    unsigned i, slot, count;
    uint32_t p[8];
    int unsure;                 /* a transfer the dry run cannot follow */
} hz_run;

/* What move_array does to the FIFOs through one side of an array: the
 * McASP direction whose FIFO it pops (src) or fills (dst), -1 for nothing,
 * -2 for a port with effects of its own (SPI0 reads its buffer), which only
 * the transfer can tell. */
static int hz_side(uint32_t addr, uint32_t len, int dst)
{
    int n;

    if (ram(addr) || len > 4)
        return -1;
    if ((n = mcasp_port(addr)) >= 0)
        return dst ? (len == 4 ? 2 * n + 1 : -2) : 2 * n;
    return dst && len == 4 ? -1 : -2;
}

/* count arrays through the sides src and dst, as hz_side found them. */
static void hz_arrays(hz_run *r, int src, int dst, uint32_t count)
{
    if (src == -2 || dst == -2) {
        r->unsure = 1;
        return;
    }
    if ((src >= 0 && src != (int)r->i) || (dst >= 0 && dst != (int)r->i)) {
        r->unsure = 1;
        return;
    }
    if (src >= 0)
        r->count -= count < r->count ? count : r->count;
    if (dst >= 0) {
        unsigned room = mcasp_event_dir(r->i)->depth - r->count;

        r->count += count < room ? count : room;
    }
}

static void hz_array(hz_run *r, uint32_t src, uint32_t dst, uint32_t len)
{
    hz_arrays(r, hz_side(src, len, 0), hz_side(dst, len, 1), 1);
}

/* channel_event on the dry run's copy: 1 when it completes a transfer that
 * raises its completion interrupt. */
static int hz_event(hz_run *r)
{
    uint32_t *p = r->p;
    uint32_t opt = p[0], src = p[1], dst = p[3];
    uint32_t acnt = p[2] & 0xFFFF, bcnt = p[2] >> 16;
    int16_t src_bidx = p[4], dst_bidx = p[4] >> 16;
    uint32_t link = p[5] & 0xFFFF, bcnt_reload = p[5] >> 16;
    int16_t src_cidx = p[6], dst_cidx = p[6] >> 16;
    uint32_t ccnt = p[7] & 0xFFFF;

    if (!(edma_word(EDMA_EER) >> r->i & 1) || !acnt || !bcnt || !ccnt)
        return 0;
    if (opt & EDMA_OPT_SYNCDIM && !src_bidx && !dst_bidx) {
        hz_arrays(r, hz_side(src, acnt, 0), hz_side(dst, acnt, 1), bcnt);
        src += src_cidx;
        dst += dst_cidx;
        ccnt--;
    } else if (opt & EDMA_OPT_SYNCDIM && !src_bidx) {
        int from = hz_side(src, acnt, 0);

        for (uint32_t b = 0; b < bcnt; b++)
            hz_arrays(r, from, hz_side(dst + b * dst_bidx, acnt, 1), 1);
        src += src_cidx;
        dst += dst_cidx;
        ccnt--;
    } else if (opt & EDMA_OPT_SYNCDIM && !dst_bidx) {
        int to = hz_side(dst, acnt, 1);

        for (uint32_t b = 0; b < bcnt; b++)
            hz_arrays(r, hz_side(src + b * src_bidx, acnt, 0), to, 1);
        src += src_cidx;
        dst += dst_cidx;
        ccnt--;
    } else if (opt & EDMA_OPT_SYNCDIM) {
        for (uint32_t b = 0; b < bcnt; b++)
            hz_array(r, src + b * src_bidx, dst + b * dst_bidx, acnt);
        src += src_cidx;
        dst += dst_cidx;
        ccnt--;
    } else {
        hz_array(r, src, dst, acnt);
        if (--bcnt) {
            src += src_bidx;
            dst += dst_bidx;
        } else {
            src += src_cidx;
            dst += dst_cidx;
            bcnt = bcnt_reload;
            ccnt--;
        }
    }
    p[1] = src;
    p[3] = dst;
    p[2] = (bcnt << 16) | acnt;
    p[7] = ccnt;
    if (ccnt)
        return 0;
    if (link >= 0x4000 && link < 0x4000 + 512 * 0x20) {
        unsigned set = (link - 0x4000) / 0x20;

        if (set < 6 && set != r->i)
            r->unsure = 1;
        for (unsigned k = 0; k < 8 && set != r->i; k++)
            p[k] = edma_word(EDMA_PARAM + set * 0x20 + 4 * k);
    }
    return !!(opt & EDMA_OPT_TCINTEN);
}

static int hz_dma(hz_run *r)
{
    const mcasp_dir *d = mcasp_event_dir(r->i);
    int irq = 0;

    while (r->i & 1 ? d->depth - r->count >= d->numevt : r->count >= d->numevt) {
        unsigned before = r->count;

        irq |= hz_event(r);
        if (r->count == before)
            break;
    }
    return irq;
}

static int hz_slot(hz_run *r)
{
    const mcasp_dir *d = mcasp_event_dir(r->i);

    if (++r->slot >= d->slots)
        r->slot = 0;
    if (!(d->active >> r->slot & 1))
        return 0;
    if (r->i & 1)
        r->count -= d->nser < r->count ? d->nser : r->count;
    else
        r->count = r->count + d->nser < d->depth ? r->count + d->nser : d->depth;
    return hz_dma(r);
}

/* An L2 address in the L2_BASE view. */
static uint32_t l2_canon(uint32_t a)
{
    return a - L2_ALIAS < L2_SIZE ? a - L2_ALIAS + L2_BASE : a;
}

/* The RAM a parameter set moves, from where it stands, on one side. */
static int hz_span(uint32_t opt, uint32_t at, int16_t bidx, int16_t cidx,
                   uint32_t acnt, uint32_t bcnt, uint32_t reload, uint32_t ccnt,
                   uint32_t *lo, uint32_t *hi)
{
    int64_t b = opt & EDMA_OPT_SYNCDIM ? bcnt : reload > bcnt ? reload : bcnt;
    /* An A-synchronised frame part done started bcnt arrays back. */
    int64_t start = opt & EDMA_OPT_SYNCDIM ? at : (int64_t)at - (int64_t)(b - bcnt) * bidx;
    int64_t frame = opt & EDMA_OPT_SYNCDIM ? cidx : (b - 1) * bidx + cidx;
    int64_t x[4], mn, mx;

    if (!ram(at))
        return 0;
    x[0] = start;
    x[1] = start + (b - 1) * bidx;
    x[2] = start + (int64_t)(ccnt - 1) * frame;
    x[3] = x[2] + (b - 1) * bidx;
    mn = mx = x[0];
    for (int k = 1; k < 4; k++) {
        mn = x[k] < mn ? x[k] : mn;
        mx = x[k] > mx ? x[k] : mx;
    }
    *lo = l2_canon((uint32_t)mn);
    *hi = *lo + (uint32_t)(mx - mn) + acnt;
    return 1;
}

static int hz_covered(uint32_t lo, uint32_t hi)
{
    for (unsigned g = 0; g < B.nguard; g++)
        if (lo >= B.guard[g][0] && hi <= B.guard[g][1])
            return 1;
    return 0;
}

/* Which RAM block an address is in: a hole splits a block's mapping in
 * two, and the core has too few mappings for two holes in one. */
static int ram_block(uint32_t a)
{
    a = l2_canon(a);
    return a - L2_BASE < L2_SIZE ? 0 : a - L1P_BASE < L1_SIZE ? 1 :
           a - L1D_BASE < L1_SIZE ? 2 : a - SHRAM_BASE < SHRAM_SIZE ? 3 : 4;
}

/* Take [lo, hi) off the core's map, in both views of L2, together with
 * everything between it and a range already off in the same block. */
static int hz_unmap(uint32_t lo, uint32_t hi)
{
    unsigned g;

    for (g = 0; g < B.nguard; g++)
        if (ram_block(lo) == ram_block(B.guard[g][0]))
            break;
    if (g == B.nguard && B.nguard == 4)
        return 0;
    if (g < B.nguard) {
        lo = lo < B.guard[g][0] ? lo : B.guard[g][0];
        hi = hi > B.guard[g][1] ? hi : B.guard[g][1];
    }
    if (!c66x_unmap(B.core, lo, hi))
        return 0;
    B.guard[g][0] = lo;
    B.guard[g][1] = hi;
    if (B.horizon == HZ_ON && ram_block(lo) == 0)
        c66x_map_synced(B.core, lo, hi - lo, ram(lo), &B.next_due);
    B.nguard += g == B.nguard;
    B.hz_installs++;
    /* Off in one view only, the range still reads and writes right here,
     * but the other view would see it before its slots. */
    return lo - L2_BASE >= L2_SIZE ||
           c66x_unmap(B.core, lo - L2_BASE + L2_ALIAS, hi - L2_BASE + L2_ALIAS);
}

/* Whether all RAM the running McASPs' channels move, the sets they link to
 * included, is off the core's map. Between steps what is missing is taken
 * off. On the way it finds the channels that raise no interrupt: none of the
 * sets has one, and they only move words between RAM and their own FIFO. */
static int hz_guard(void)
{
    if (B.guard_failed)
        return 0;
    memset(B.hz_chain, 0, sizeof(B.hz_chain));
    B.hz_quiet = 0;
    for (unsigned i = 0; i < 6; i++) {
        unsigned set = i, seen[8], nseen = 0;
        int quiet = 1, ends = 0;

        if (!mcasp_event_live(i))
            continue;
        if (!(edma_word(EDMA_EER) >> i & 1)) {
            B.hz_quiet |= 1u << i;
            continue;
        }
        for (unsigned hop = 0; hop < 8; hop++) {
            uint32_t p[8], lo, hi;

            for (unsigned k = 0; k < 8; k++)
                p[k] = edma_word(EDMA_PARAM + set * 0x20 + 4 * k);
            quiet &= !(p[0] & EDMA_OPT_TCINTEN);
            for (int side = 0; side < 2; side++) {
                uint32_t at = side ? p[3] : p[1];
                int fifo = hz_side(at, p[2] & 0xFFFF, side);
                int16_t bidx = side ? p[4] >> 16 : p[4];
                int16_t cidx = side ? p[6] >> 16 : p[6];

                if ((p[7] & 0xFFFF) && hz_span(p[0], at, bidx, cidx, p[2] & 0xFFFF,
                                               p[2] >> 16, p[5] >> 16, p[7] & 0xFFFF,
                                               &lo, &hi) &&
                    !hz_covered(lo, hi) && (B.stepping || !hz_unmap(lo, hi))) {
                    B.guard_failed = !B.stepping;
                    B.guard_missed[0] = lo;
                    B.guard_missed[1] = hi;
                    return 0;
                }
                quiet &= fifo == (int)i || (fifo == -1 && ram(at));
            }
            seen[nseen++] = set;
            B.hz_chain[set / 32] |= 1u << set % 32;
            uint32_t link = p[5] & 0xFFFF;
            if (link < 0x4000 || link >= 0x4000 + 512 * 0x20) {
                ends = 1;
                break;
            }
            set = (link - 0x4000) / 0x20;
            unsigned k = 0;
            while (k < nseen && seen[k] != set)
                k++;
            if (k < nseen) {
                ends = 1;
                break;
            }
        }
        B.hz_quiet |= (unsigned)(quiet && ends) << i;
    }
    return 1;
}

/* The due cycle of direction i's first slot whose transfers raise a completion
 * interrupt, or that the dry run cannot follow, or that it does not reach. */
static uint64_t hz_direction(unsigned i, double frame)
{
    const mcasp_dir *d = mcasp_event_dir(i);
    hz_run r = { .i = i, .slot = d->slot, .count = d->count };
    unsigned s = HZ_SLOTS;

    if (!(B.hz_quiet >> i & 1)) {
        for (unsigned k = 0; k < 8; k++)
            r.p[k] = edma_word(EDMA_PARAM + i * 0x20 + 4 * k);
        for (s = 0; s < HZ_SLOTS && !hz_slot(&r) && !r.unsure; s++)
            ;
        B.hz_unsure += r.unsure;
    }
    return d->start + llround(frame * (d->slots_run + s) / d->slots);
}

/* The horizon from the present state: the earliest of the directions'; the
 * next slot due while the channels' RAM is still on the map. */
static uint64_t hz_predict(void)
{
    double frame = dsp_hz() / B.fs;
    uint64_t first = UINT64_MAX;
    int guarded = hz_guard();

    B.hz_preds++;
    for (unsigned i = 0; i < 6; i++) {
        uint64_t due = UINT64_MAX;

        if (mcasp_event_live(i))
            due = guarded ? hz_direction(i, frame) : mcasp_due(mcasp_event_dir(i), frame);
        first = due < first ? due : first;
    }
    return first;
}

/* The horizon, worked out again only when the core has changed what it
 * rests on or has reached it. */
static uint64_t hz_horizon(uint64_t now)
{
    if (B.hz_stale || now >= B.hz_at) {
        B.hz_at = hz_predict();
        B.hz_stale = 0;
    }
    return B.hz_at;
}

/* An EDMA write the horizon rests on: the event enables and the event set
 * register, in the global view or a region's, and the McASP channels'
 * parameter sets and the sets they link to. The QDMA copies and the
 * interrupt registers leave the McASPs' transfers as they are. */
static int hz_edma_moves(uint32_t addr)
{
    uint32_t off = addr - EDMA3_BASE, reg = ~0u;

    if (off >= 0x4000) {
        unsigned set = (off - 0x4000) / 0x20;

        return set < 6 || B.hz_chain[set / 32] >> set % 32 & 1;
    }
    if (off >= 0x1000 && off < 0x1080)
        reg = off - 0x1000;
    else if (off >= 0x2000 && off < 0x3000)
        reg = (off - 0x2000) % 0x200;
    return reg == 0x10 || reg == 0x20 || reg == 0x28 || reg == 0x30;
}

/* The core has written something the horizon rests on (the EDMA, a McASP's
 * GBLCTL, the PLL): a step running past the new one is cut short there. */
static void hz_moved(void)
{
    B.hz_moves++;
    if (B.horizon == HZ_OFF)
        return;
    B.hz_stale = 1;
    B.next_due = 0;
    if (B.horizon == HZ_ON && B.stepping) {
        uint64_t h = hz_horizon(c66x_get_cycle(B.core));

        if (h < B.step_end) {
            c66x_cut(B.core, h);
            B.step_end = h;
            B.hz_cuts++;
        }
    }
}

/* A RAM word a McASP channel moves, which the core reads or writes through
 * the bus: its slots are clocked up to the access first. */
static uint8_t *hz_guarded(uint32_t addr)
{
    uint32_t a = l2_canon(addr);

    for (unsigned g = 0; g < B.nguard; g++)
        if (a - B.guard[g][0] < B.guard[g][1] - B.guard[g][0]) {
            B.hz_guarded++;
            return ram(addr);
        }
    return NULL;
}

static int hz_off_map(uint32_t addr, uint32_t len)
{
    uint32_t a = l2_canon(addr);

    for (unsigned g = 0; g < B.nguard; g++)
        if (a >= B.guard[g][0] && a + len <= B.guard[g][1])
            return 1;
    return 0;
}

/* Before any access of the core's to the bus. */
static void hz_sync(void)
{
    if (B.horizon == HZ_ON && B.stepping)
        mcasp_catch_up(c66x_get_cycle(B.core));
}

/* An L2 window left off the core's RAM map, so that every access to it
 * comes here and each packet that reads or writes it is counted per
 * address. */
typedef struct l2_access {
    uint32_t addr, pc;
    int write;
    uint64_t n;
} l2_access;
static uint32_t watch_lo, watch_hi;
static l2_access *accesses;
static unsigned naccesses, accesses_cap;

static uint8_t *watched(uint32_t addr)
{
    uint32_t off = addr - (addr - L2_ALIAS < L2_SIZE ? L2_ALIAS : L2_BASE);

    return watch_hi && off >= watch_lo && off < watch_hi ? B.l2 + off : NULL;
}

static void count_access(uint32_t addr, int write)
{
    uint32_t pc = c66x_get_exec_pc(B.core);
    unsigned i;

    addr = L2_BASE + (addr - (addr - L2_ALIAS < L2_SIZE ? L2_ALIAS : L2_BASE));
    for (i = 0; i < naccesses; i++)
        if (accesses[i].addr == addr && accesses[i].pc == pc &&
            accesses[i].write == write)
            break;
    if (i == naccesses) {
        if (naccesses == accesses_cap)
            accesses = realloc(accesses, (accesses_cap = accesses_cap ?
                               2 * accesses_cap : 256) * sizeof(*accesses));
        accesses[naccesses++] = (l2_access){ addr, pc, write, 0 };
    }
    accesses[i].n++;
}

static int cmp_access(const void *a, const void *b)
{
    const l2_access *x = a, *y = b;

    if (x->addr != y->addr)
        return x->addr < y->addr ? -1 : 1;
    if (x->write != y->write)
        return x->write - y->write;
    return x->pc < y->pc ? -1 : x->pc > y->pc;
}

static int event_line(unsigned evt);
static void hpi_route(void);
static int load_ais(const c66x_ais *ais);
static void poll_init(void);

static int spi_enabled(void)
{
    return reg(SPI0_BASE + SPI_GCR1)->val & GCR1_ENABLE;
}

static void spi_irq(void)
{
    int line = event_line(EVT_SPI0_INT1);

    if (line)
        c66x_set_irq(B.core, line, (B.spi_flg & FLG_OVRNINTFLG) &&
                     (reg(SPI0_BASE + SPI_INT0)->val & INT0_OVRNINTENA));
}

/* SPIBUF read by the CPU or the DMA: what RXBUF holds moves up into it. */
static uint32_t spi_buf_read(void)
{
    uint32_t val = B.spi_buf;

    if (val & SPIBUF_RXEMPTY)
        return val;
    B.spi_reads++;
    if (B.spi_rxbuf_full) {
        B.spi_buf = B.spi_rxbuf | (val & SPIBUF_RXOVR);
        B.spi_rxbuf_full = 0;
    } else {
        B.spi_buf = SPIBUF_RXEMPTY | (val & SPIBUF_RXOVR);
        B.spi_flg &= ~FLG_RXINTFLG;
    }
    return val;
}

/* A receive DMA event for each word that reaches SPIBUF, as long as the DMA
 * takes it. */
static void spi_revt(void)
{
    while (!(B.spi_buf & SPIBUF_RXEMPTY) &&
           (reg(SPI0_BASE + SPI_INT0)->val & INT0_DMAREQEN)) {
        uint64_t reads = B.spi_reads;

        cdj_edma3_event(&B.edma, EVT_SPI0_RX);
        if (B.spi_reads == reads)
            break;
    }
}

/* A word the master clocks into SPI0. */
static void spi_receive(uint32_t word)
{
    if (B.spi_nrx < sizeof(B.spi_rx) / sizeof(B.spi_rx[0]))
        B.spi_rx[B.spi_nrx++] = word;
    if (!spi_enabled()) {
        B.spi_dropped++;
    } else if (B.spi_buf & SPIBUF_RXEMPTY) {
        B.spi_buf = word | (B.spi_buf & SPIBUF_RXOVR);
        B.spi_flg |= FLG_RXINTFLG;
        spi_revt();
    } else if (!B.spi_rxbuf_full) {
        B.spi_rxbuf = word;
        B.spi_rxbuf_full = 1;
    } else {
        B.spi_rxbuf = word;
        B.spi_buf |= SPIBUF_RXOVR;
        B.spi_flg |= FLG_OVRNINTFLG;
        B.spi_overruns++;
        spi_irq();
    }
}

/* What the flash shifts out while it takes a byte. */
static uint8_t flash_xfer(uint8_t in)
{
    unsigned n = B.flash_sent++;
    uint8_t out = 0xFF;

    if (!n) {
        B.flash_cmd = in;
        B.flash_at = 0;
        return out;
    }
    if (n < 4) {
        B.flash_at = B.flash_at << 8 | in;
        return out;
    }
    /* 0B has a dummy byte after the address */
    if (B.flash_cmd == 0x03 || (B.flash_cmd == 0x0B && n > 4)) {
        if (B.flash_at < B.flash_size)
            out = B.flash[B.flash_at];
        B.flash_at++;
    }
    return out;
}

/* The byte on the wire arrives when its time has come. */
static void flash_arrive(int now)
{
    if (B.flash_due && (now || c66x_get_cycle(B.core) >= B.flash_due)) {
        B.flash_due = 0;
        B.spi_buf = B.flash_byte;
    }
}

static void flash_write(uint32_t val)
{
    /* eight clocks of the module clock, half the core's, over PRESCALE + 1 */
    unsigned div = (reg(SPI0_BASE + SPI_FMT0)->val >> 8 & 0xFF) + 1;
    uint32_t on = GCR1_MASTER | GCR1_ENABLE;

    if ((reg(SPI0_BASE + SPI_GCR1)->val & on) != on)
        return;
    flash_arrive(1);
    B.flash_byte = flash_xfer(val);
    B.flash_due = c66x_get_cycle(B.core) + 8 * 2 * div;
}

static void spi_write(uint32_t addr, uint32_t val)
{
    if (addr == SPI0_BASE + SPI_GCR1 && !(val & GCR1_ENABLE)) {
        B.spi_buf = SPIBUF_RXEMPTY;
        B.spi_rxbuf_full = 0;
        B.spi_flg = 0;
        B.flash_sent = 0;
        B.flash_due = 0;
    } else if (addr == SPI0_BASE + SPI_FLG) {
        /* Clearing RXINTFLG before reading SPIBUF drops its word. */
        if (val & FLG_RXINTFLG)
            spi_buf_read();
        if (val & FLG_OVRNINTFLG)
            B.spi_buf &= ~SPIBUF_RXOVR;
        B.spi_flg &= ~(val & FLG_OVRNINTFLG);
    }
    spi_irq();
}

/* Modelled with a boot master only; without one the block is register memory,
 * its input levels those of -gpiohigh. */
static soc_gpio gpio;
static uint32_t gpio_high[SOC_GPIO_PAIRS];
#define GPIO_IN_DATA(pair) (SOC_GPIO_BASE + 0x20 + 0x28 * (pair))

/* The word clock at this cycle: low for the first half of a frame. A program
 * waits for its edge before it starts its McASPs' frame syncs. Worked out
 * when the pin is read, it costs a core that does not look at it nothing. */
static void word_clock(void)
{
    double frame = dsp_hz() / B.fs;

    soc_gpio_input(&gpio, B.wclk,
                   fmod(c66x_get_cycle(B.core), frame) >= frame / 2);
}

static uint32_t bus_read(void *opaque, uint32_t addr, unsigned size)
{
    uint8_t *host = watched(addr);

    if (host) {
        uint32_t val = 0;

        count_access(addr, 0);
        memcpy(&val, host, size < 4 ? size : 4);
        return val;
    }
    hz_sync();
    uint64_t pin_reads = B.pin_reads;
    B.pin_reads = 0;
    if ((host = hz_guarded(addr))) {
        uint32_t val = 0;

        memcpy(&val, host, size < 4 ? size : 4);
        return val;
    }
    reg_entry *r = reg(addr);
    uint32_t base, off, val = r->val;
    timer64 *t;
    unsigned n;

    r->modelled = 1;
    if (addr - EDMA3_BASE < EDMA3_SIZE)
        val = cdj_edma3_read(&B.edma, addr);
    else if ((t = timer_reg(addr, &off)) && off == TIM_TIM12)
        val = timer_count(t);
    else if ((t = timer_reg(addr, &off)) && off == TIM_TIM34)
        val = timer_count(t) >> 32;
    else if (addr == I2C0_BASE + I2C_ICSTR)
        val = ICSTR_IDLE;
    else if (addr == I2C0_BASE + I2C_ICDRR)
        val = 0;
    else if (addr == SPI0_BASE + SPI_BUF && B.flash) {
        /* a byte that was read stays there, with RXEMPTY set */
        flash_arrive(0);
        val = B.spi_buf;
        B.spi_buf |= SPIBUF_RXEMPTY;
    }
    else if (addr == SPI0_BASE + SPI_BUF) {
        val = spi_buf_read();
        spi_revt();
    }
    else if (addr == SPI0_BASE + SPI_FLG)
        val = B.spi_flg;
    else if (gpio.driven && soc_gpio_owns(addr)) {
        if (B.wclk >= 0)
            word_clock();
        val = soc_gpio_read(&gpio, addr);
        B.pin_reads = addr == B.pin_addr && val == B.pin_val ? pin_reads + 1 : 1;
        B.pin_addr = addr;
        B.pin_val = val;
    }
    else if (B.hpi_id && addr == UHPI_BASE)
        val = B.hpi_id;
    else if (B.hpi && addr - (UHPI_BASE + UHPI_HPIC) < UHPI_DSP_REGS)
        val = uhpi_dsp_read(B.hpi, addr - UHPI_BASE);
    else if (mcasp_reg(addr, &n, &off) && mcasp_gbl(off))
        val = B.gblctl[n];
    else if (mcasp_reg(addr, &n, &off) && mcasp_stat(off))
        val = 0;
    else if (psc_reg(addr, &base, &off) && off == PSC_PTSTAT)
        val = 0;
    else if (psc_reg(addr, &base, &off) && off - PSC_MDSTAT < 0x80)
        val = reg(base + PSC_MDCTL + (off - PSC_MDSTAT))->val & 0x1F;
    else
        r->modelled = 0;
    r->reads++;
    return val;
}

/* A listening socket on 127.0.0.1:port, -1 when it cannot be had. Its
 * connection holds room bytes that were not read yet, as far as the host lets
 * it; 0 for the host's own choice. */
static int link_listen(const char *port, int room)
{
    struct sockaddr_in a = { .sin_family = AF_INET,
                             .sin_port = htons(strtoul(port, NULL, 0)),
                             .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };
    int one = 1, s;

    sock_start();
    s = socket(AF_INET, SOCK_STREAM, 0);
    if (room)
        setsockopt(s, SOL_SOCKET, SO_RCVBUF, (void *)&room, sizeof(room));
    if (s < 0 || setsockopt(s, SOL_SOCKET, SO_REUSEADDR, (void *)&one, sizeof(one)) ||
        bind(s, (struct sockaddr *)&a, sizeof(a)) || listen(s, 1)) {
        perror(port);
        return -1;
    }
    return s;
}

/* The one connection to a listening socket, without delay on small writes. */
static int link_accept(int s)
{
    int one = 1, fd = accept(s, NULL, NULL);

    sock_close(s);
    if (fd >= 0)
        setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, (void *)&one, sizeof(one));
    return fd;
}

/* To the linked master; a socket it has closed ends the run. */
static void link_send(int fd, const uint8_t *buf, size_t len)
{
    if (B.spi_writer) {
        if (link_writer_send(B.spi_writer, fd, buf, len))
            B.spi_closed = 1;
        return;
    }
    while (len && !B.spi_closed) {
        ssize_t n = sock_send(fd, buf, len);

        if (n <= 0)
            B.spi_closed = 1;
        else {
            buf += n;
            len -= n;
        }
    }
}

static void spi_send_edge(void)
{
    if (B.spi_edge && B.spi_ready >= 0) {
        link_send(B.spi_ready, (const uint8_t *)&B.spi_edge, 1);
        B.spi_level = B.spi_edge;
    }
    B.spi_edge = 0;
}

static void bus_write(void *opaque, uint32_t addr, uint32_t val, unsigned size)
{
    uint8_t *host = watched(addr);

    if (host) {
        count_access(addr, 1);
        memcpy(host, &val, size < 4 ? size : 4);
        return;
    }
    hz_sync();
    B.pin_reads = 0;
    if ((host = hz_guarded(addr))) {
        memcpy(host, &val, size < 4 ? size : 4);
        return;
    }
    reg_entry *r = reg(addr);
    uint32_t off;
    timer64 *t;
    unsigned n;

    if (addr == GPIO_OUT_DATA45 && ((r->val ^ val) & SPI_READY)) {
        B.spi_edge = val & SPI_READY ? '1' : '0';
        /* A linked master gets the edge with the frame's cue (spi_transfer),
         * after the reply the DSP has already loaded for it. */
        if (B.spi_link < 0)
            spi_send_edge();
        if (B.nspi_sets || B.spi_link >= 0)
            B.spi_due = c66x_get_cycle(B.core) + dsp_hz() / 1000000 * SPI_FRAME_US;
    }
    r->val = val;
    r->writes++;
    if (gpio.driven && soc_gpio_owns(addr)) {
        r->modelled = 1;
        soc_gpio_write(&gpio, addr, val);
    }
    if (addr == SPI0_BASE + SPI_GCR1 || addr == SPI0_BASE + SPI_INT0 ||
        addr == SPI0_BASE + SPI_FLG) {
        r->modelled = 1;
        spi_write(addr, val);
    } else if (B.flash && (addr == SPI0_BASE + SPI_DAT0 || addr == SPI0_BASE + SPI_DAT1)) {
        r->modelled = 1;
        flash_write(val);
    } else if (addr - EDMA3_BASE < EDMA3_SIZE) {
        r->modelled = 1;
        cdj_edma3_write(&B.edma, addr, val);
        if (hz_edma_moves(addr))
            hz_moved();
    } else if (B.hpi && addr == UHPI_BASE + UHPI_HPIC) {
        r->modelled = 1;
        uhpi_dsp_write(B.hpi, val);
    } else if (B.hpi && addr - INTMUX1 < 12) {
        hpi_route();
    } else if ((t = timer_reg(addr, &off)) &&
               (off == TIM_TIM12 || off == TIM_TIM34 || off == TIM_TCR)) {
        r->modelled = 1;
        timer_write(t, off, val);
    } else if (addr == I2C0_BASE + I2C_ICMDR && (val & ICMDR_STT)) {
        i2c_flush();
        B.i2c_slave = reg(I2C0_BASE + I2C_ICSAR)->val;
    } else if (addr == I2C0_BASE + I2C_ICDXR) {
        r->modelled = 1;
        if (B.i2c_len < sizeof(B.i2c_msg))
            B.i2c_msg[B.i2c_len++] = val;
    } else if (mcasp_reg(addr, &n, &off) && mcasp_gbl(off)) {
        int was_rx = mcasp_running(n, 0), was_tx = mcasp_running(n, 1);

        r->modelled = 1;
        if (off == MCASP_RGBLCTL)
            B.gblctl[n] = (B.gblctl[n] & ~0xFFu) | (val & 0xFF);
        else if (off == MCASP_XGBLCTL)
            B.gblctl[n] = (B.gblctl[n] & ~0xFF00u) | (val & 0xFF00);
        else
            B.gblctl[n] = val;
        if (!was_rx && mcasp_running(n, 0))
            mcasp_setup(n, 0);
        if (!was_tx && mcasp_running(n, 1)) {
            mcasp_setup(n, 1);
            wav_open(n);
            mcasp_dma(n, 1);
        }
        hz_moved();
    } else if (addr - PLL0_BASE < 0x200) {
        hz_moved();
    }
    if (B.log)
        fprintf(B.log, "%08x %08x %08x %u\n", c66x_get_exec_pc(B.core),
                addr, val, size);
}

/* The CPU interrupt INTMUX1-3 route a system event to, 0 for none. */
static int event_line(unsigned evt)
{
    for (int line = C66X_INT_FIRST; line <= C66X_INT_LAST; line++) {
        uint32_t mux = reg(INTMUX1 + 4 * (line / 4 - 1))->val;

        if (((mux >> 8 * (line % 4)) & 0x7F) == evt)
            return line;
    }
    return 0;
}

static void share_seen(uint32_t addr);

/* The host's words go to RAM as stores the core did not make, and to
 * anything else as the core's own bus accesses. */
static uint32_t hpi_read(void *opaque, uint32_t addr)
{
    uint8_t *host = ram(addr);
    uint32_t val;

    if (!host)
        return bus_read(NULL, addr, 4);
    memcpy(&val, host, 4);
    share_seen(addr);
    return val;
}

static void hpi_write(void *opaque, uint32_t addr, uint32_t val)
{
    uint8_t *host = ram(addr);

    if (!host) {
        bus_write(NULL, addr, val, 4);
        return;
    }
    memcpy(host, &val, 4);
    c66x_invalidate(B.core, addr, 4);
}

/* Between two steps: the words the host has left go into L2, as hpi_write puts
 * them, and the blocks it looks at are shown as they are then. */
static void share_turn(void)
{
    uint32_t off, val, at = B.share_at;

    if (!B.share_on)
        return;
    while (hpi_share_take(B.share, &at, &off, &val))
        if (off < L2_SIZE)
            hpi_write(NULL, L2_BASE + off, val);
    hpi_share_show(B.share, B.l2, B.share_shown, B.share_nshown);
    if (at != B.share_at) {
        B.share_words += at - B.share_at;
        B.share_at = at;
        hpi_share_taken(B.share, at);
    }
}

/* The host has read a word by the stream: the next time it finds it shown. */
static void share_seen(uint32_t addr)
{
    uint32_t off = l2_canon(addr) - L2_BASE, block = off / HPI_SHARE_BLOCK;

    if (!B.share_on || B.hpi_held || off >= L2_SIZE || B.share->shown[block] ||
        B.share_nshown == sizeof(B.share_shown) / sizeof(*B.share_shown))
        return;
    B.share_shown[B.share_nshown++] = block;
    hpi_share_show(B.share, B.l2, B.share_shown, B.share_nshown);
    __atomic_store_n(&B.share->shown[block], 1, __ATOMIC_RELEASE);
}

static void share_live(int live)
{
    if (B.share_on)
        __atomic_store_n(&B.share->live, live, __ATOMIC_RELEASE);
}

/* The host asks for L2. Not while its accesses are written down, in a
 * recording or -watch's counts. */
static int hpi_offer(void *opaque, uint32_t *id)
{
    if (B.share || R.out || R.in || watch_hi || !(B.share = hpi_share_new(&B.share_id)))
        return 0;
    B.share_named = 1;
    *id = B.share_id;
    return 1;
}

static void hpi_joined(void *opaque, int joined)
{
    if (B.share_named)
        hpi_share_unname(B.share_id);
    B.share_named = 0;
    B.share_on = joined && B.share;
    share_live(!B.hpi_held);
}

/* DSPINT holds its CPU interrupt line while it is set. */
static void hpi_route(void)
{
    int line = B.hpi_dspint ? event_line(EVT_HPI_DSPINT) : 0;

    if (line == B.hpi_line)
        return;
    if (B.hpi_line)
        c66x_set_irq(B.core, B.hpi_line, 0);
    if (line)
        c66x_set_irq(B.core, line, 1);
    B.hpi_line = line;
}

static void hpi_dspint(void *opaque, int level)
{
    B.hpi_dspint = level;
    if (level && B.hpi_held) {
        B.hpi_started = B.hpi_entry;
        if (!B.hpi_preload)
            memcpy(&B.hpi_started, B.l2 + BOOT_WORD - L2_BASE, 4);
        uhpi_log(B.hpi, "start %08x", B.hpi_started);
        c66x_reset(B.core, B.hpi_started);
        B.hpi_held = 0;
        share_live(1);
        poll_init();
        /* the boot ROM acknowledges before it jumps */
        if (!B.hpi_preload) {
            uhpi_dsp_write(B.hpi, UHPI_HPIC_DSPINT);
            return;
        }
    }
    hpi_route();
}

/* A host that pulls the reset pin low holds the core, memory kept, until
 * the next DSPINT. */
static void hpi_reset(void *opaque, int level)
{
    if (level)
        return;
    B.hpi_held = 1;
    share_live(0);
    B.hpi_dspint = 0;
    hpi_route();
}

static void hpi_arrived(void *opaque, const uint8_t *bytes, size_t n)
{
    if (R.out)
        rec_write('H', bytes, n);
    /* what the host left in the ring before these is before them */
    share_turn();
}

/* What the recorded host had sent by now; the cycle it sends more at. */
static uint64_t rec_serve(uint64_t now)
{
    const rec_chunk *k;

    while ((k = rec_find('H', &R.hpi_at)) && k->cycle <= now) {
        uhpi_feed(B.hpi, (const uint8_t *)(k + 1), k->len);
        R.hpi_at += sizeof(*k) + k->len;
    }
    return k ? k->cycle : UINT64_MAX;
}

static int ais_command(void *opaque, const c66x_ais *one)
{
    return load_ais(one);
}

static void ais_start(void *opaque, uint32_t entry)
{
    B.hpi_entry = entry;
    c66x_reset(B.core, entry);
    B.ais_held = 0;
    poll_init();
}

/* The master's reset pin: low stops the core, to be started again by the
 * next jump. */
static void ais_reset(void *opaque, int level)
{
    if (!level)
        B.ais_held = 1;
}

/* The DSP's GPIO pins as the boot master's board wires them: what the
 * program drives goes to the master as a pin record, what the master drives
 * is read back as the pin's level. */
static void gpio_driven(void *opaque, unsigned pin, int level)
{
    if (B.ais && B.ais_cue && pin == B.ais_cue) {
        B.ais_driven = level;
        B.spi_due = c66x_get_cycle(B.core) + dsp_hz() / 1000000 * SPI_FRAME_US;
        return;
    }
    if (B.ais && !B.ais_cue && pin == AIS_UNTOLD)
        B.spi_due = c66x_get_cycle(B.core) + dsp_hz() / 1000000 * SPI_FRAME_US;
    else if (B.ais)
        aisboot_pin(B.ais, AISBOOT_PIN_GPIO + pin, level);
}

static void ais_frame(void *opaque, const uint8_t *words, unsigned n)
{
    if (n != B.spi_words)
        return;
    for (unsigned i = 0; i < n; i++)
        B.ais_frame[i] = words[2 * i] << 8 | words[2 * i + 1];
    B.ais_came++;
    B.ais_late = 0;
}

/* The boot master's turn, a moment after the cue: the DSP's words go out, the
 * master's latest frame comes in, and it is asked for the next, which it gets
 * those words for: the first it hears must be the DSP's own. Until its first
 * frame it sees each level the DSP drives, for it waits for one before it
 * takes an edge for a cue; then each time asked is an edge from the level it
 * saw last, also when the DSP's own in between were left out. */
static void ais_turn(int enabled)
{
    if (enabled) {
        B.spi_replied = 0;
        for (unsigned i = 0; i < B.spi_words; i++) {
            cdj_edma3_event(&B.edma, EVT_SPI0_TX);
            if (B.ais_came)
                spi_receive(B.ais_frame[i]);
        }
    }
    if (B.ais_came) {
        if (B.ais_late && B.ais_late++ < AIS_ASK_AGAIN)
            return;
        B.ais_level = !B.ais_level;
    } else {
        B.ais_level = B.ais_driven;
    }
    B.ais_late = 1;
    B.ais_asked++;
    aisboot_ask(B.ais, B.spi_reply, B.spi_words, AISBOOT_PIN_GPIO + B.ais_cue,
                B.ais_level);
}

/* A word the boot master clocks into SPI0 once the core runs. */
static void ais_spi(void *opaque, uint32_t word)
{
    spi_receive(word);
}

static void ais_pin(void *opaque, unsigned pin, int level)
{
    if (pin >= AISBOOT_PIN_GPIO)
        soc_gpio_input(&gpio, pin - AISBOOT_PIN_GPIO, level);
}

static const aisboot_ops ais_ops = { ais_command, ais_start, ais_reset,
                                     ais_pin, ais_spi, ais_frame };

/* RAM reads have no side effects, so the host may be offered them ahead. */
static int hpi_readable(void *opaque, uint32_t addr, uint32_t len)
{
    return ram(addr) && ram(addr + len - 4) &&
           ram(addr + len - 4) - ram(addr) == (ptrdiff_t)len - 4;
}

static const uhpi_ops hpi_ops = { hpi_read, hpi_write, hpi_dspint, hpi_reset,
                                  hpi_readable, hpi_arrived, hpi_offer, hpi_joined };

static uint8_t *edma_ram(void *chip, uint32_t addr)
{
    return ram(addr);
}

static void edma_stored(void *chip, uint32_t addr, uint32_t len)
{
    /* RAM off the core's map holds no decoded code. */
    if (B.nguard && hz_off_map(addr, len))
        return;
    c66x_invalidate(B.core, addr, len);
}

/* The scripted master: the words the schedule gives, word 127 the checksum
 * that makes the ones'-complement sum of the frame 0xFFFF. The DSP's reply
 * goes out on the same clocks. */
static void spi_scripted_frame(double t)
{
    uint32_t sum = 0;

    for (unsigned i = 0; i < B.nspi_sets; i++)
        if (B.spi_sets[i].at <= t)
            B.spi_frame[B.spi_sets[i].word] = B.spi_sets[i].val;
    for (unsigned i = 0; i < SPI_FRAME_WORDS - 1; i++)
        sum += B.spi_frame[i];
    while (sum >> 16)
        sum = (sum & 0xFFFF) + (sum >> 16);
    B.spi_frame[SPI_FRAME_WORDS - 1] = ~sum;
    for (unsigned i = 0; i < SPI_FRAME_WORDS; i++) {
        cdj_edma3_event(&B.edma, EVT_SPI0_TX);
        spi_receive(B.spi_frame[i]);
    }
}

/* The linked master's turn: the DSP's whole reply goes out ahead of the
 * clocks that will carry it, then the core waits for the master's words. */
static void spi_linked_frame(void)
{
    uint8_t wire[2 * SPI_MAX_WORDS];

    for (unsigned i = 0; i < B.spi_words; i++)
        cdj_edma3_event(&B.edma, EVT_SPI0_TX);
    for (unsigned i = 0; i < B.spi_replied; i++) {
        wire[2 * i] = B.spi_reply[i] >> 8;
        wire[2 * i + 1] = B.spi_reply[i];
    }
    link_send(B.spi_link, wire, 2 * B.spi_replied);
    spi_send_edge();
    B.spi_wanted = B.spi_words;
    B.free_got = 0;
}

/* -spifree's turn: the master's latest frame clocked in at once, and the
 * master cued again only when it has finished the frame before. */
static void spi_free_frame(void)
{
    uint8_t wire[2 * SPI_FRAME_WORDS];

    for (unsigned i = 0; i < SPI_FRAME_WORDS; i++) {
        cdj_edma3_event(&B.edma, EVT_SPI0_TX);
        spi_receive(B.free_frame[i]);
    }
    if (B.free_got < SPI_FRAME_WORDS) {
        B.spi_edge = 0;
        return;
    }
    for (unsigned i = 0; i < B.spi_replied; i++) {
        wire[2 * i] = B.spi_reply[i] >> 8;
        wire[2 * i + 1] = B.spi_reply[i];
    }
    link_send(B.spi_link, wire, 2 * B.spi_replied);
    B.spi_edge = B.spi_level == '1' ? '0' : '1';
    spi_send_edge();
    B.free_got = 0;
}

/* A word from the linked master: into SPI0 while the link is in step, and
 * the first SPI_FRAME_WORDS after each edge kept for -spifree. */
static void spi_link_word(uint32_t word)
{
    if (!B.free_have) {
        uint64_t reads = B.spi_reads;

        spi_receive(word);
        if (B.spi_wanted && B.spi_reads > reads)
            B.spi_wanted--;
    }
    if (!B.spi_free || B.free_got >= SPI_FRAME_WORDS)
        return;
    B.free_next[B.free_got++] = word;
    if (B.free_got == SPI_FRAME_WORDS) {
        memcpy(B.free_frame, B.free_next, sizeof(B.free_frame));
        B.free_have = 1;
    }
}

/* The linked master's words, each into SPI0 as it is clocked in. While the
 * receive DMA waits for its frame this blocks (up to SPI_LINK_WAIT_MS);
 * otherwise it takes only what has already arrived, so words past the frame
 * reach SPI0 at the core's next step, still before the DSP re-arms: the
 * master sends a frame faster than the core runs to its next cue. */
static void spi_link_receive(void)
{
    uint8_t buf[512];

    while (!B.spi_closed) {
        ssize_t n = sock_recv_within(B.spi_link, buf, sizeof(buf), B.spi_wanted ? SPI_LINK_WAIT_MS : 0);

        if (n == SOCK_NOTHING) {
            if (B.spi_wanted) {
                B.spi_stalls++;
                B.spi_wanted = 0;
            }
            break;
        }
        if (n <= 0) {
            B.spi_closed = 1;
            break;
        }
        for (ssize_t i = 0; i < n; i++) {
            if (B.spi_half < 0) {
                B.spi_half = buf[i];
                continue;
            }
            spi_link_word(B.spi_half << 8 | buf[i]);
            B.spi_half = -1;
        }
    }
}

/* The words the master clocked since the last cue, to -spirxlog. */
static void spi_rx_flush(double t)
{
    if (B.spi_rxlog && B.spi_nrx) {
        fprintf(B.spi_rxlog, "%.6f", t);
        for (unsigned i = 0; i < B.spi_nrx; i++)
            fprintf(B.spi_rxlog, " %04x", B.spi_rx[i]);
        fprintf(B.spi_rxlog, "\n");
    }
    B.spi_nrx = 0;
}

/* One frame per ready cue, while the DSP has SPI0 enabled with DMA. */
static void spi_transfer(void)
{
    double t = (double)c66x_get_cycle(B.core) / dsp_hz();
    int enabled = (reg(SPI0_BASE + SPI_GCR1)->val & GCR1_ENABLE) &&
                  (reg(SPI0_BASE + SPI_INT0)->val & INT0_DMAREQEN);

    if (B.free_have)
        spi_link_receive();
    B.spi_due = 0;
    spi_rx_flush(t);
    if (B.ais && B.ais_cue) {
        ais_turn(enabled);
        if (!enabled)
            return;
    } else if (!enabled || B.ais) {
        spi_send_edge();
        return;
    }
    if (!B.ais_cue) {
        B.spi_replied = 0;
        if (B.free_have)
            spi_free_frame();
        else if (B.spi_link >= 0)
            spi_linked_frame();
        else
            spi_scripted_frame(t);
    }
    B.spi_frames++;
    if (B.spi_log) {
        fprintf(B.spi_log, "%.6f", t);
        for (unsigned i = 0; i < B.spi_replied; i++)
            fprintf(B.spi_log, " %04x", B.spi_reply[i]);
        fprintf(B.spi_log, "\n");
    }
}

static void edma_write_port(void *chip, uint32_t addr, uint32_t val,
                            unsigned len)
{
    if (addr == SPI0_BASE + SPI_DAT1 && B.spi_replied < B.spi_words)
        B.spi_reply[B.spi_replied++] = val;
}

/* The McASP whose DMA data port addr is in, -1 for none. */
static int mcasp_port(uint32_t addr)
{
    unsigned n;
    uint32_t off;

    return mcasp_reg(addr, &n, &off) && off >= MCASP_DATA ? (int)n : -1;
}

static void edma_write_word(void *chip, uint32_t addr, uint32_t val)
{
    int n = mcasp_port(addr);

    B.port_words++;
    if (n >= 0)
        mcasp_port_write(n, val);
}

static uint32_t edma_read_word(void *chip, uint32_t addr)
{
    int n = mcasp_port(addr);

    if (n >= 0)
        return mcasp_port_read(n);
    if (addr == SPI0_BASE + SPI_BUF)
        return spi_buf_read();
    return bus_read(NULL, addr, 4);
}

static void edma_set_irq(void *chip, int level)
{
    int line = event_line(EVT_EDMA_CC0_INT1);

    /* A slot that raises it before the horizon is a miss. */
    if (level && !B.edma_level && B.catching && B.horizon != HZ_OFF) {
        B.hz_rises++;
        if (c66x_get_cycle(B.core) < B.hz_at && !B.hz_stale)
            B.hz_misses++;
    }
    B.edma_level = level;
    if (line)
        c66x_set_irq(B.core, line, level);
}

/* The whole file, gunzipped when it is gzip. */
static uint8_t *slurp(const char *path, size_t *len)
{
    gzFile f = gzopen(path, "rb");
    size_t cap = 1 << 20, n = 0;
    uint8_t *buf;
    int got;

    if (!f)
        return NULL;
    buf = malloc(cap);
    while ((got = gzread(f, buf + n, cap - n)) > 0) {
        n += got;
        if (n == cap)
            buf = realloc(buf, cap *= 2);
    }
    gzclose(f);
    if (got < 0) {
        free(buf);
        return NULL;
    }
    *len = n;
    return buf;
}

static int hexdigit(char c)
{
    return c >= '0' && c <= '9' ? c - '0' : c >= 'A' && c <= 'F' ? c - 'A' + 10 :
           c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
}

/* Not sscanf: glibc's measures the whole rest of the file on every call. */
static int hexbyte(const char *s)
{
    int hi = hexdigit(s[0]), lo = hexdigit(s[1]);

    return hi < 0 || lo < 0 ? -1 : hi << 4 | lo;
}

/* S1/S2/S3 records flattened over their lowest to highest address, gaps
 * 0xFF as in erased flash. Returns NULL when the text is not S-records. */
static uint8_t *srec_flatten(const uint8_t *text, size_t len, size_t *out_len)
{
    uint32_t lo = UINT32_MAX, hi = 0;
    uint8_t *img = NULL;

    for (int pass = 0; pass < 2; pass++) {
        const char *p = (const char *)text, *end = p + len;

        while (p < end) {
            const char *nl = memchr(p, '\n', end - p);
            const char *e = nl ? nl : end;
            int alen = p[0] == 'S' && e - p > 4 && p[1] >= '1' && p[1] <= '3'
                       ? p[1] - '0' + 1 : 0;
            int count = alen ? hexbyte(p + 2) : -1;

            if (alen && count > alen && e - p >= 4 + 2 * count) {
                uint32_t addr = 0;
                unsigned ndata = count - alen - 1;

                for (int i = 0; i < alen; i++)
                    addr = addr << 8 | hexbyte(p + 4 + 2 * i);
                if (pass == 0) {
                    lo = addr < lo ? addr : lo;
                    hi = addr + ndata > hi ? addr + ndata : hi;
                } else {
                    for (unsigned i = 0; i < ndata; i++)
                        img[addr - lo + i] = hexbyte(p + 4 + 2 * (alen + i));
                }
            }
            p = e + 1;
        }
        if (pass == 0) {
            if (lo >= hi)
                return NULL;
            img = malloc(hi - lo);
            memset(img, 0xFF, hi - lo);
        }
    }
    *out_len = hi - lo;
    return img;
}

static int load_ais(const c66x_ais *ais)
{
    for (unsigned i = 0; i < ais->ncmds; i++) {
        const c66x_ais_cmd *c = &ais->cmds[i];
        uint8_t *dst = ram(c->addr);

        switch (c->kind) {
        case C66X_AIS_LOAD:
            if (!dst || !ram(c->addr + c->size - 1)) {
                fprintf(stderr, "section 0x%08x+0x%x is outside RAM\n",
                        c->addr, c->size);
                return -1;
            }
            memcpy(dst, c->data, c->size);
            printf("load   0x%08x 0x%x\n", c->addr, c->size);
            break;
        case C66X_AIS_FILL:
            if (!dst || !ram(c->addr + c->size - 1) || (c->arg[0] & 3) != 2) {
                fprintf(stderr, "fill 0x%08x+0x%x type %u not supported\n",
                        c->addr, c->size, c->arg[0]);
                return -1;
            }
            for (uint32_t o = 0; o + 4 <= c->size; o += 4)
                memcpy(dst + o, &c->arg[1], 4);
            printf("fill   0x%08x 0x%x with 0x%08x\n", c->addr, c->size,
                   c->arg[1]);
            break;
        case C66X_AIS_SET: {
            unsigned size = 1u << (c->arg[0] & 3);

            if ((c->arg[0] & 3) == 3) {
                fprintf(stderr, "set 0x%08x: field type 0x%x not supported\n",
                        c->addr, c->arg[0]);
                return -1;
            }
            if (dst)
                memcpy(dst, &c->arg[1], size);
            else
                bus_write(NULL, c->addr, c->arg[1], size);
            printf("set    0x%08x = 0x%x (type 0x%x)\n", c->addr, c->arg[1],
                   c->arg[0]);
            break;
        }
        case C66X_AIS_EXEC:
            printf("exec   ROM function %u (", c->addr);
            for (unsigned a = 0; a < c->nargs; a++)
                printf("%s0x%x", a ? ", " : "", c->arg[a]);
            printf("): not run\n");
            break;
        }
    }
    return 0;
}

static int cmp_reg(const void *a, const void *b)
{
    const reg_entry *x = a, *y = b;

    return x->addr < y->addr ? -1 : x->addr > y->addr;
}

static void census(void)
{
    qsort(B.regs, B.nregs, sizeof(*B.regs), cmp_reg);
    printf("census:\n");
    for (unsigned i = 0; i < B.nregs; i++) {
        const reg_entry *r = &B.regs[i];

        if (!r->reads && !r->writes)
            continue;
        printf("%c %08x %-20s r%-8" PRIu64 " w%-6" PRIu64
               " first pc %08x last 0x%08x\n", r->modelled ? ' ' : '!',
               r->addr, block_name(r->addr), r->reads, r->writes,
               r->first_pc, r->val);
    }
}

static uint32_t until_pc, count_pc;
static uint64_t until_cycle, count_n;

/* Time in one interrupt's service: from its vector to the packet at the
 * IRP it was entered with, nested interrupts included. */
static unsigned isr_line;
static uint32_t isr_return;
static uint64_t isr_entered, isr_count, isr_cycles, isr_max;

static void trace(c66x_core *c, void *opaque, uint32_t pc)
{
    uint64_t now = c66x_get_cycle(c);

    if (pc == until_pc && !until_cycle)
        until_cycle = now;
    if (pc == count_pc)
        count_n++;
    if (!isr_line)
        return;
    uint32_t vector = (c66x_get_creg(c, 5) & ~0x3FFu) + 0x20 * isr_line;

    if (!isr_entered && pc == vector) {
        isr_entered = now;
        isr_return = c66x_get_creg(c, 6);
    } else if (isr_entered && pc == isr_return) {
        uint64_t took = now - isr_entered;

        isr_count++;
        isr_cycles += took;
        isr_max = took > isr_max ? took : isr_max;
        isr_entered = 0;
    }
}

/* A -pcmin / -pcmout list: mcasp.serializer.slot, comma separated. */
static int parse_lanes(const char *arg, pcm_lane *lane, unsigned *count)
{
    unsigned n = 0;
    int used;

    while (*arg) {
        pcm_lane *l = &lane[n];

        if (n == PCM_LANES ||
            sscanf(arg, "%u.%u.%u%n", &l->mcasp, &l->ser, &l->slot, &used) < 3 ||
            l->mcasp > 2 || l->ser >= MCASP_SERIALIZERS || l->slot >= 32 ||
            (arg[used] && arg[used] != ','))
            return -1;
        n++;
        arg += used + (arg[used] == ',');
    }
    *count = n;
    return n ? 0 : -1;
}

/* -gpiohigh's list of <bank>.<bit> pins into gpio_high. */
static int parse_gpio_high(const char *arg)
{
    unsigned bank, bit;
    int used;

    do {
        if (sscanf(arg, "%u.%u%n", &bank, &bit, &used) < 2 || bank >= SOC_GPIO_PAIRS * 2 ||
            bit >= 16 || (arg[used] && arg[used] != ','))
            return -1;
        gpio_high[bank / 2] |= 1u << (bank % 2 * 16 + bit);
        arg += used;
    } while (*arg++);
    return 0;
}

/* The head of the one loop in L2 that a signature matches, 0 for none or
 * for more than one. */
static uint32_t find_poll_loop(void)
{
    const poll_sig *sigs = ngiven_poll_sigs ? given_poll_sigs : builtin_poll_sigs;
    unsigned n = ngiven_poll_sigs ? ngiven_poll_sigs
                                  : sizeof(builtin_poll_sigs) / sizeof(builtin_poll_sigs[0]);
    uint32_t found = 0;

    for (unsigned s = 0; s < n; s++) {
        const poll_sig *sig = &sigs[s];

        for (uint32_t at = 0; at + sig->len <= L2_SIZE; at += 4) {
            unsigned k;

            for (k = 0; k < sig->nw; k++) {
                uint32_t w;

                memcpy(&w, B.l2 + at + sig->w[k].off, 4);
                if (w != sig->w[k].word)
                    break;
            }
            if (k < sig->nw)
                continue;
            if (found)
                return 0;
            found = L2_BASE + at;
            B.poll_len = sig->len;
        }
    }
    return found;
}

/* Outside the interrupt (CSR.GIE set: entry clears it, the handler never
 * sets it) once the loop has been reached, with no enabled interrupt
 * waiting. The loop never returns, so from then on the
 * interrupted code is always the loop or a routine it calls. */
static int polling(c66x_core *c)
{
    if (!B.poll_reached) {
        if (c66x_get_pc(c) - B.poll_head >= B.poll_len)
            return 0;
        B.poll_reached = 1;
    }
    return (c66x_get_creg(c, 1) & 1) && c66x_skippable(c) &&
           !(c66x_get_creg(c, 2) & c66x_get_creg(c, 4) & ~0xFu);
}

/* Cycles between two reads of a pin in a loop that only waits for it. */
#define PIN_LOOP_CYCLES 64
/* How long such a loop rests at a time, unless the master sends something. */
#define PIN_NAP_MS 10

/* Whether the last `ran` cycles went into reading one pin that did not change,
 * and only the boot master can change it: no host port is there and the pin
 * is not the word clock's. An interrupt that could be taken would have been. */
static int pin_wait(c66x_core *c, uint64_t ran)
{
    return B.pollskip && B.ais && !B.hpi && B.wclk < 0 && B.pin_reads &&
           B.pin_reads * PIN_LOOP_CYCLES >= ran &&
           c66x_skippable(c);
}

/* The AIS script in an image file, which *file holds the bytes of. */
static int read_ais(const char *path, uint8_t **file, c66x_ais *ais)
{
    size_t len, flat_len;
    uint8_t *buf = slurp(path, &len);

    if (!buf) {
        fprintf(stderr, "cannot read %s\n", path);
        return -1;
    }
    uint8_t *flat = srec_flatten(buf, len, &flat_len);
    if (flat) {
        free(buf);
        buf = flat;
        len = flat_len;
    }
    long at = c66x_ais_find(buf, len);
    if (at < 0 || c66x_ais_parse(ais, buf + at, len - at)) {
        fprintf(stderr, "%s: no AIS script that ends in a jump\n", path);
        return -1;
    }
    printf("AIS at +0x%lx: %u commands, %u CRC requests, entry 0x%08x\n",
           at, ais->ncmds, ais->crc_requests, ais->entry);
    *file = buf;
    return 0;
}

/* -pollskip, once the program is in L2: a program without the loop runs on
 * unskipped. */
static void poll_init(void)
{
    if (B.pollskip && !(B.poll_head = find_poll_loop()))
        fprintf(stderr, "-pollskip: no single idle loop the runner knows "
                "in L2; running without it\n");
}

typedef struct hot_pc { uint32_t pc; uint64_t n; } hot_pc;

static int cmp_hot(const void *a, const void *b)
{
    const hot_pc *x = a, *y = b;

    return x->n < y->n ? 1 : x->n > y->n ? -1 : 0;
}

/* The host clocks when the core first runs, from which the pace counts. */
static void pace_start(uint64_t now)
{
    B.host_start = B.pace_host = host_s(CLOCK_MONOTONIC);
    B.cpu_start = B.pace_cpu = host_s(CLOCK_PROCESS_CPUTIME_ID);
    B.start_cycle = B.pace_cycle = now;
    B.pace_next = now + (uint64_t)(B.pace_every * dsp_hz());
}

/* -pace: the stretch since the line before. A pace under 1 with most of a
 * core is the core's own speed; with little of one, the host's other work
 * or the waits took the rest. */
static void pace_line(uint64_t now)
{
    double host = host_s(CLOCK_MONOTONIC), cpu = host_s(CLOCK_PROCESS_CPUTIME_ID);
    double dsp = (double)(now - B.pace_cycle) / dsp_hz(), dt = host - B.pace_host;

    printf("pace: %.1f DSP s in %.1f host s: %.3f DSP s per host s over the last %.1f,"
           " %.2f of a core, %.2f host s waiting for pcm in, %" PRIu64 " frames on silence\n",
           (double)(now - B.start_cycle) / dsp_hz(), host - B.host_start,
           dt > 0 ? dsp / dt : 0, dsp, dt > 0 ? (cpu - B.pace_cpu) / dt : 0,
           B.pcm_waited - B.pace_waited, B.pcm_silent);
    fflush(stdout);
    B.pace_host = host;
    B.pace_cpu = cpu;
    B.pace_waited = B.pcm_waited;
    B.pace_cycle = now;
    B.pace_next = now + (uint64_t)(B.pace_every * dsp_hz());
}

/* SIGTERM or SIGINT ends the run where it is, with the exit report and the
 * JIT profile written, instead of killing the process. */
static volatile sig_atomic_t stop_asked;

static void stop_signal(int sig)
{
    (void)sig;
    stop_asked = 1;
}

int main(int argc, char **argv)
{
    uint64_t max_cycles = 500000000ull;
    int budget_given = 0;
    unsigned sdram_mib = 64, nhot = 0;
    int pollskip = 0, spithread = 0;
    const char *path = NULL;
    FILE *dump = NULL;
    const char *link_port = NULL, *ready_port = NULL, *pcm_port = NULL;
    const char *hpi_port = NULL, *hpi_verify = NULL;
    FILE *hpi_log = NULL;
    int hpiboot = 0;
    const char *ais_port = NULL, *ais_image = NULL, *replay = NULL;
    FILE *ais_log = NULL;

    B.osc_hz = 22579200;
    B.fs = 44100;
    B.wclk = -1;
    B.spi_buf = SPIBUF_RXEMPTY;
    B.spi_link = B.spi_ready = B.spi_half = B.pcm = -1;
    B.pace_every = -1;
    B.host_start = -1;
    B.spi_words = SPI_FRAME_WORDS;

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "-c") && i + 1 < argc) {
            max_cycles = strtoull(argv[++i], NULL, 0);
            budget_given = 1;
        } else if (!strcmp(argv[i], "-sdram") && i + 1 < argc)
            sdram_mib = strtoul(argv[++i], NULL, 0);
        else if (!strcmp(argv[i], "-osc") && i + 1 < argc)
            B.osc_hz = strtoull(argv[++i], NULL, 0);
        else if (!strcmp(argv[i], "-until") && i + 1 < argc)
            until_pc = strtoul(argv[++i], NULL, 16);
        else if (!strcmp(argv[i], "-count") && i + 1 < argc)
            count_pc = strtoul(argv[++i], NULL, 16);
        else if (!strcmp(argv[i], "-aiscue") && i + 1 < argc)
            B.ais_cue = strtoul(argv[++i], NULL, 0);
        else if (!strcmp(argv[i], "-fs") && i + 1 < argc)
            B.fs = strtod(argv[++i], NULL);
        else if (!strcmp(argv[i], "-wclk") && i + 1 < argc)
            B.wclk = atoi(argv[++i]);
        else if (!strcmp(argv[i], "-wav") && i + 1 < argc)
            B.wav_prefix = argv[++i];
        else if (!strcmp(argv[i], "-tone") && i + 1 < argc &&
                 B.ntones < sizeof(B.tones) / sizeof(B.tones[0])) {
            tone *t = &B.tones[B.ntones++];
            double dbfs = 0;

            if (sscanf(argv[++i], "%u.%u.%u:%lf:%lf", &t->mcasp, &t->ser,
                       &t->slot, &t->hz, &dbfs) < 4) {
                fprintf(stderr, "-tone mcasp.serializer.slot:Hz[:dBFS]\n");
                return 2;
            }
            t->amp = pow(10, dbfs / 20);
        } else if (!strcmp(argv[i], "-spi") && i + 1 < argc &&
                   B.nspi_sets < sizeof(B.spi_sets) / sizeof(B.spi_sets[0])) {
            spi_set *w = &B.spi_sets[B.nspi_sets++];
            unsigned val;

            w->at = 0;
            if (sscanf(argv[++i], "%u=%i@%lf", &w->word, &val, &w->at) < 2 ||
                w->word >= SPI_FRAME_WORDS - 1) {
                fprintf(stderr, "-spi word=value[@seconds], word < 127\n");
                return 2;
            }
            w->val = val;
        } else if (!strcmp(argv[i], "-spilink") && i + 1 < argc)
            link_port = argv[++i];
        else if (!strcmp(argv[i], "-pcmlink") && i + 1 < argc)
            pcm_port = argv[++i];
        else if (!strcmp(argv[i], "-rxleft"))
            B.rx_left = 1;
        else if (!strcmp(argv[i], "-pcmwait") && i + 1 < argc)
            pcm_wait_ms = atoi(argv[++i]);
        else if (!strcmp(argv[i], "-pace") && i + 1 < argc)
            B.pace_every = atof(argv[++i]);
        else if ((!strcmp(argv[i], "-pcmin") || !strcmp(argv[i], "-pcmout")) &&
                 i + 1 < argc) {
            int in = !strcmp(argv[i], "-pcmin");

            if (parse_lanes(argv[i + 1], in ? B.pcm_in_lane : B.pcm_out_lane,
                            in ? &B.pcm_nin : &B.pcm_nlout)) {
                fprintf(stderr, "%s mcasp.serializer.slot[,...], at most %u\n",
                        argv[i], PCM_LANES);
                return 2;
            }
            i++;
        }
        else if (!strcmp(argv[i], "-hpilink") && i + 1 < argc)
            hpi_port = argv[++i];
        else if (!strcmp(argv[i], "-aisboot") && i + 1 < argc)
            ais_port = argv[++i];
        else if (!strcmp(argv[i], "-aisimage") && i + 1 < argc)
            ais_image = argv[++i];
        else if (!strcmp(argv[i], "-aislog") && i + 1 < argc) {
            ais_log = fopen(argv[++i], "w");
            if (!ais_log) {
                perror(argv[i]);
                return 1;
            }
            setvbuf(ais_log, NULL, _IOLBF, 0);
        } else if (!strcmp(argv[i], "-record") && i + 1 < argc) {
            R.out = fopen(argv[++i], "wb");
            if (!R.out) {
                perror(argv[i]);
                return 1;
            }
        } else if (!strcmp(argv[i], "-replay") && i + 1 < argc)
            replay = argv[++i];
        else if (!strcmp(argv[i], "-hpiboot"))
            hpiboot = 1;
        else if (!strcmp(argv[i], "-hpipreload"))
            B.hpi_preload = 1;
        else if (!strcmp(argv[i], "-hpiid") && i + 1 < argc)
            B.hpi_id = strtoul(argv[++i], NULL, 0);
        else if (!strcmp(argv[i], "-hpiverify") && i + 1 < argc)
            hpi_verify = argv[++i];
        else if (!strcmp(argv[i], "-hpilog") && i + 1 < argc) {
            hpi_log = fopen(argv[++i], "w");
            if (!hpi_log) {
                perror(argv[i]);
                return 1;
            }
            setvbuf(hpi_log, NULL, _IOLBF, 0);
        }
        else if (!strcmp(argv[i], "-spiwords") && i + 1 < argc) {
            B.spi_words = strtoul(argv[++i], NULL, 0);
            if (B.spi_words < 2 || B.spi_words > SPI_MAX_WORDS) {
                fprintf(stderr, "-spiwords n, 2 <= n <= %d\n", SPI_MAX_WORDS);
                return 2;
            }
        } else if (!strcmp(argv[i], "-gpiohigh") && i + 1 < argc) {
            if (parse_gpio_high(argv[++i])) {
                fprintf(stderr, "-gpiohigh bank.bit[,...]\n");
                return 2;
            }
        } else if (!strcmp(argv[i], "-spiflash") && i + 1 < argc) {
            if (!(B.flash = slurp(argv[++i], &B.flash_size))) {
                fprintf(stderr, "cannot read %s\n", argv[i]);
                return 1;
            }
        } else if (!strcmp(argv[i], "-window") && i + 1 < argc) {
            if (!(B.window = fpga_window_open(argv[++i])))
                return 1;
        } else if (!strcmp(argv[i], "-spifree"))
            B.spi_free = 1;
        else if (!strcmp(argv[i], "-spithread"))
            spithread = 1;
        else if (!strcmp(argv[i], "-spiready") && i + 1 < argc)
            ready_port = argv[++i];
        else if (!strcmp(argv[i], "-spilog") && i + 1 < argc) {
            B.spi_log = fopen(argv[++i], "w");
            if (!B.spi_log) {
                perror(argv[i]);
                return 1;
            }
            /* Readable while a linked run is going. */
            setvbuf(B.spi_log, NULL, _IOLBF, 0);
        } else if (!strcmp(argv[i], "-spirxlog") && i + 1 < argc) {
            B.spi_rxlog = fopen(argv[++i], "w");
            if (!B.spi_rxlog) {
                perror(argv[i]);
                return 1;
            }
            setvbuf(B.spi_rxlog, NULL, _IOLBF, 0);
        } else if (!strcmp(argv[i], "-dump") && i + 1 < argc) {
            dump = fopen(argv[++i], "wb");
            if (!dump) {
                perror(argv[i]);
                return 1;
            }
        } else if (!strcmp(argv[i], "-watch") && i + 1 < argc) {
            if (sscanf(argv[++i], "%x-%x", &watch_lo, &watch_hi) != 2 ||
                watch_lo < L2_BASE || watch_hi > L2_BASE + L2_SIZE ||
                watch_lo >= watch_hi) {
                fprintf(stderr, "-watch lo-hi: an L2 range, hex\n");
                return 2;
            }
            watch_lo -= L2_BASE;
            watch_hi -= L2_BASE;
        } else if (!strcmp(argv[i], "-pollsig") && i + 1 < argc) {
            if (parse_poll_sig(argv[++i])) {
                fprintf(stderr, "-pollsig len:offset=word[,offset=word...]: "
                        "at most 4 words, 8 signatures\n");
                return 2;
            }
        } else if (!strcmp(argv[i], "-pollskip"))
            pollskip = 1;
        else if (!strcmp(argv[i], "-horizon") && i + 1 < argc) {
            static const char *const mode[] = { "off", "shadow", "on" };

            for (B.horizon = 0; B.horizon < 3 && strcmp(argv[i + 1], mode[B.horizon]);
                 B.horizon++)
                ;
            if (B.horizon == 3) {
                fprintf(stderr, "-horizon off|shadow|on\n");
                return 2;
            }
            i++;
        }
        else if (!strcmp(argv[i], "-isr") && i + 1 < argc)
            isr_line = strtoul(argv[++i], NULL, 0);
        else if (!strcmp(argv[i], "-hot") && i + 1 < argc)
            nhot = strtoul(argv[++i], NULL, 0);
        else if (!strcmp(argv[i], "-log") && i + 1 < argc) {
            B.log = fopen(argv[++i], "w");
            if (!B.log) {
                perror(argv[i]);
                return 1;
            }
        } else
            path = argv[i];
    }
    if (!path && !hpiboot && !ais_port) {
        fprintf(stderr, "usage: c6747run [-c cycles] [-sdram MiB] [-osc Hz] "
                "[-fs Hz] [-wclk pin] [-until pc] [-count pc] [-log file] [-hot n] [-isr line]\n"
                "                [-tone mcasp.ser.slot:Hz[:dBFS]]... "
                "[-wav prefix] [-watch lo-hi]\n"
                "                [-spi word=value[@s]]... [-spilink port] "
                "[-spiready port]\n"
                "                [-spifree] [-spithread] [-gpiohigh pins] [-pcmlink port] [-pcmwait ms] [-rxleft] [-pcmin lanes] [-pcmout lanes] [-spilog file] [-spirxlog file] [-dump file] [-pollskip] [-pollsig len:off=word,...]\n"
                "                [-horizon off|shadow|on] [-pace s]\n"
                "                [-hpilink port] [-hpiboot] [-hpipreload] [-hpiverify image] [-hpiid value] "
                "[-hpilog file] [-aisboot port] [-aisimage image] [-aislog file] [-aiscue gpio] "
                "[-record file] [-replay file] <image>\n");
        return 2;
    }
    if (((hpiboot && !replay) || hpi_verify || hpi_log) && !hpi_port) {
        fprintf(stderr, "-hpiboot, -hpiverify and -hpilog need -hpilink, or -hpiboot a -replay\n");
        return 2;
    }
    if (B.hpi_preload && !hpi_port && !replay) {
        fprintf(stderr, "-hpipreload needs -hpilink or -replay\n");
        return 2;
    }
    if (B.wclk != -1 && (!ais_port || B.wclk < 0 || B.wclk >= SOC_GPIO_PINS)) {
        fprintf(stderr, "-wclk needs -aisboot and a pin below %d\n", SOC_GPIO_PINS);
        return 2;
    }
    if ((ais_image || ais_log || B.ais_cue) && !ais_port) {
        fprintf(stderr, "-aisimage, -aislog and -aiscue need -aisboot\n");
        return 2;
    }
    if (ais_port && (path || hpiboot || B.hpi_preload)) {
        fprintf(stderr, "-aisboot reads no image and is not -hpiboot or -hpipreload\n");
        return 2;
    }
    if (hpiboot && (path || B.hpi_preload)) {
        fprintf(stderr, "-hpiboot reads no image and is not -hpipreload\n");
        return 2;
    }
    /* A DSP with a host on a wire runs until the host hangs up. */
    if (!budget_given && (hpi_port || ais_port))
        max_cycles = UINT64_MAX;
    if (B.hpi_preload && !path) {
        fprintf(stderr, "-hpipreload needs an <image>\n");
        return 2;
    }
    if (replay && ((!path && !hpiboot) || hpi_port || pcm_port || link_port || R.out)) {
        fprintf(stderr, "-replay needs an <image> or -hpiboot and takes the place of the links\n");
        return 2;
    }
    B.pcm_on = pcm_port || replay;
    if (!B.pcm_on && (B.pcm_nin || B.pcm_nlout)) {
        fprintf(stderr, "-pcmin and -pcmout need -pcmlink or -replay\n");
        return 2;
    }
    if (B.pcm_on && !B.pcm_nin)
        for (unsigned k = 0; k < 8; k++)
            B.pcm_in_lane[B.pcm_nin++] = (pcm_lane){ 1, k / 2, k % 2 };
    if (B.pcm_on && !B.pcm_nlout)
        for (unsigned k = 0; k < 2; k++)
            B.pcm_out_lane[B.pcm_nlout++] = (pcm_lane){ 1, 5, k };
    if (B.pace_every < 0)
        B.pace_every = pcm_port ? 10 : 0;
    if (link_port && B.nspi_sets) {
        fprintf(stderr, "-spilink and -spi are two masters; give one\n");
        return 2;
    }
    if (B.horizon != HZ_OFF && watch_hi) {
        fprintf(stderr, "-watch and -horizon both take RAM off the map; give one\n");
        return 2;
    }

    uint8_t *file = NULL, *verify_file = NULL;
    c66x_ais ais = { 0 }, verify_ais;

    if (path && read_ais(path, &file, &ais))
        return 1;
    if (hpi_verify && read_ais(hpi_verify, &verify_file, &verify_ais))
        return 1;

    B.sdram_size = sdram_mib << 20;
    B.l2 = calloc(1, L2_SIZE);
    B.l1p = calloc(1, L1_SIZE);
    B.l1d = calloc(1, L1_SIZE);
    B.shram = calloc(1, SHRAM_SIZE);
    B.sdram = calloc(1, B.sdram_size);

    c66x_bus bus = { NULL, bus_read, bus_write };
    c66x_core *c = c66x_new(&bus);
    B.core = c;
    for (unsigned pair = 0; pair < SOC_GPIO_PAIRS; pair++)
        if (gpio_high[pair])
            reg(GPIO_IN_DATA(pair))->val = gpio_high[pair];
    B.edma = (CdjEdma3){ .ram = edma_ram, .stored = edma_stored,
                         .write_word = edma_write_word,
                         .read_word = edma_read_word,
                         .write_port = edma_write_port,
                         .set_irq = edma_set_irq };
    if (path && load_ais(&ais))
        return 1;
    free(file);
    B.pollskip = pollskip;
    B.hpi_entry = ais.entry;
    if (watch_hi) {
        c66x_map_ram(c, L2_BASE, watch_lo, B.l2);
        c66x_map_ram(c, L2_BASE + watch_hi, L2_SIZE - watch_hi,
                     B.l2 + watch_hi);
        c66x_map_ram(c, L2_ALIAS, watch_lo, B.l2);
        c66x_map_ram(c, L2_ALIAS + watch_hi, L2_SIZE - watch_hi,
                     B.l2 + watch_hi);
    } else {
        c66x_map_ram(c, L2_BASE, L2_SIZE, B.l2);
        c66x_map_ram(c, L2_ALIAS, L2_SIZE, B.l2);
    }
    c66x_map_ram(c, L1P_BASE, L1_SIZE, B.l1p);
    c66x_map_ram(c, L1D_BASE, L1_SIZE, B.l1d);
    c66x_map_ram(c, SHRAM_BASE, SHRAM_SIZE, B.shram);
    c66x_map_ram(c, SDRAM_BASE, B.sdram_size, B.sdram);
    if (B.window)
        c66x_map_ram(c, FPGA_BASE, FPGA_WINDOW_SIZE, (uint8_t *)B.window->word);
    if (ais_port)
        B.ais_held = 1;
    else if (hpiboot || B.hpi_preload)
        B.hpi_held = 1;
    else {
        c66x_reset(c, ais.entry);
        poll_init();
    }
    if (until_pc || count_pc || isr_line)
        c66x_set_trace(c, trace, NULL);
    if (link_port || ready_port || pcm_port) {
        int ls = link_port ? link_listen(link_port, 0) : -1;
        int rs = ready_port ? link_listen(ready_port, 0) : -1;
        int ps = pcm_port ? link_listen(pcm_port, 4 * B.pcm_nin * PCM_LAG_FRAMES) : -1;

        if ((link_port && ls < 0) || (ready_port && rs < 0) || (pcm_port && ps < 0))
            return 1;
        fprintf(stderr, "waiting for the SPI master on%s%s%s%s\n",
                link_port ? " port " : "", link_port ? link_port : "",
                ready_port ? ", ready on port " : "", ready_port ? ready_port : "");
        if ((link_port && (B.spi_link = link_accept(ls)) < 0) ||
            (ready_port && (B.spi_ready = link_accept(rs)) < 0)) {
            perror("accept");
            return 1;
        }
        if (spithread) {
            static link_writer writer;

            if (link_writer_start(&writer, &stop_asked))
                fprintf(stderr, "no thread for the SPI link: the core sends itself\n");
            else
                B.spi_writer = &writer;
        }
        if (pcm_port) {
            fprintf(stderr, "waiting for the audio on port %s\n", pcm_port);
            if ((B.pcm = link_accept(ps)) < 0) {
                perror("accept");
                return 1;
            }
        }
    }
    if (ais_port) {
        int as = link_listen(ais_port, 0), fd;

        if (as < 0)
            return 1;
        fprintf(stderr, "waiting for the AIS boot master on port %s\n", ais_port);
        if ((fd = link_accept(as)) < 0) {
            perror("accept");
            return 1;
        }
        soc_gpio_init(&gpio, gpio_driven, NULL);
        B.ais = aisboot_new(&ais_ops, NULL, fd, ais_log);
        if (ais_image) {
            size_t len;
            uint8_t *img = slurp(ais_image, &len);
            long at = img ? c66x_ais_find(img, len) : -1;

            if (at < 0) {
                fprintf(stderr, "%s: no AIS script\n", ais_image);
                return 1;
            }
            aisboot_set_crcs(B.ais, img + at, len - at);
            free(img);
        }
    }
    if (hpi_port) {
        int hs = link_listen(hpi_port, 0), fd;

        if (hs < 0)
            return 1;
        fprintf(stderr, "waiting for the HPI host on port %s\n", hpi_port);
        if ((fd = link_accept(hs)) < 0) {
            perror("accept");
            return 1;
        }
        B.hpi = uhpi_new(&hpi_ops, NULL, fd, hpi_log);
        if (hpiboot)
            uhpi_boot_rom(B.hpi);
        if (hpi_verify)
            uhpi_verify(B.hpi, &verify_ais);
    }
    if (replay) {
        R.in = slurp(replay, &R.len);
        if (!R.in) {
            fprintf(stderr, "cannot read %s\n", replay);
            return 1;
        }
        B.hpi = uhpi_new(&hpi_ops, NULL, -1, NULL);
        /* the recorded host loaded the program */
        if (hpiboot)
            uhpi_boot_rom(B.hpi);
    }

    signal(SIGTERM, stop_signal);
    signal(SIGINT, stop_signal);

    hot_pc *hot = NULL;
    unsigned nh = 0, hcap = 0;
    uint64_t total = 0;
    c66x_stop stop = C66X_STOP_BUDGET;
    int waits = 0;              /* the core did nothing but wait for a pin */

    while (total < max_cycles && !stop_asked) {
        uint64_t ran = 0;

        /* A held core waits for the host's jump or DSPINT as long as it takes. */
        if (B.ais && aisboot_serve(B.ais, B.ais_held ? 100 : 0) < 0) {
            if (!B.hpi || B.ais_held) {
                B.ais_closed = 1;
                break;
            }
            aisboot_close(B.ais);
            B.ais = NULL;
        }
        if (B.hpi && !R.in && (B.hpi_closed || uhpi_serve(B.hpi, B.hpi_held ? 100 : 0) < 0)) {
            B.hpi_closed = 1;
            break;
        }
        share_turn();

        uint64_t now = c66x_get_cycle(c), due;
        uint64_t host_due = R.in ? rec_serve(now) : UINT64_MAX;

        if (B.hpi_held || B.ais_held) {
            if (R.in)
                break;          /* the recording ends before it starts the core */
            continue;
        }
        if (B.host_start < 0)
            pace_start(now);
        else if (B.pace_every > 0 && now >= B.pace_next)
            pace_line(now);
        B.hz_iters++;
        if (B.horizon == HZ_ON) {
            mcasp_catch_up(now);
            due = hz_horizon(now);
        } else {
            due = mcasp_clock();
            if (B.horizon == HZ_SHADOW)
                hz_horizon(now);
        }

        if (B.spi_due && B.spi_due <= now)
            spi_transfer();
        /* Running free, the master's words are only wanted at a cue. */
        if (B.spi_link >= 0 && !B.free_have)
            spi_link_receive();
        if (B.spi_closed)
            break;
        if (B.spi_due && B.spi_due < due)
            due = B.spi_due;
        if (host_due < due)
            due = host_due;
        uint64_t budget = due - now;

        if (B.window) {
            uint64_t lag = dsp_hz() / 1000000 * (FPGA_WINDOW_LAG / 1000);

            fpga_window_meet(B.window, FPGA_SIDE_DSP, (double)now / dsp_hz() * 1e9);
            if (budget > lag)
                budget = lag;
        }
        /* -hot samples where steps end. With no slot to run to, a core that
         * polls a pin its host drives still needs the links served. */
        if ((B.horizon != HZ_ON || nhot || due == UINT64_MAX || waits) && budget > SAMPLE_CYCLES)
            budget = SAMPLE_CYCLES;
        if (B.horizon == HZ_ON && budget > max_cycles - total)
            budget = max_cycles - total;

        if (B.poll_head && budget && polling(c)) {
            if (budget > max_cycles - total)
                budget = max_cycles - total;
            c66x_skip_cycles(c, budget);
            total += budget;
            B.poll_skipped += budget;
            continue;
        }

        B.stepping = 1;
        B.pin_reads = 0;
        B.step_end = now + (budget ? budget : 1);
        c66x_cut_on_return(c, B.horizon == HZ_ON && B.poll_head);
        stop = c66x_step(c, budget ? budget : 1, &ran);
        B.stepping = 0;
        total += ran;
        /* An idle core is waiting for an interrupt, the host's among them. */
        if (stop == C66X_STOP_IDLE && (B.hpi || B.ais) && c66x_skippable(c)) {
            if (B.hpi && !R.in)
                uhpi_serve(B.hpi, 1);
            if (B.ais && aisboot_serve(B.ais, B.hpi ? 0 : 1) < 0 && !B.hpi) {
                B.ais_closed = 1;
                break;
            }
            c66x_skip_cycles(c, budget);
            total += budget;
            continue;
        }
        if (stop != C66X_STOP_BUDGET || until_cycle)
            break;
        if ((waits = pin_wait(c, ran))) {
            double from = host_s(CLOCK_MONOTONIC);

            if (aisboot_serve(B.ais, PIN_NAP_MS) < 0) {
                B.ais_closed = 1;
                break;
            }
            B.pin_waited += host_s(CLOCK_MONOTONIC) - from;
        }
        if (!nhot)
            continue;
        uint32_t pc = c66x_get_exec_pc(c);
        unsigned k;
        for (k = 0; k < nh && hot[k].pc != pc; k++)
            ;
        if (k == nh) {
            if (nh == hcap)
                hot = realloc(hot, (hcap = hcap ? 2 * hcap : 1024) * sizeof(*hot));
            hot[nh++] = (hot_pc){ pc, 0 };
        }
        hot[k].n++;
    }

    if (B.window)
        fpga_window_meet(B.window, FPGA_SIDE_DSP, FPGA_WINDOW_GONE);
    if (B.spi_writer)
        link_writer_stop(B.spi_writer, (int[]){ B.spi_link, B.spi_ready }, 2);
    if (R.out) {
        rec_flush_frames();
        fclose(R.out);
    }
    /* The slots the control clocks before its last step: all due before
     * the cycle the run ends at. */
    if (B.horizon == HZ_ON)
        mcasp_catch_up(c66x_get_cycle(c) - 1);
    if (B.share_named)
        hpi_share_unname(B.share_id);
    static const char *const why[] = { "budget", "idle", "undefined instruction",
                                       "hook", "fault" };
    printf("stop: %s after %" PRIu64 " cycles, pc 0x%08x (packet 0x%08x)\n",
           why[stop], total, c66x_get_pc(c), c66x_get_exec_pc(c));
    if (until_cycle)
        printf("reached 0x%08x at cycle %" PRIu64 "\n", until_pc, until_cycle);
    if (count_pc)
        printf("0x%08x ran %" PRIu64 " times\n", count_pc, count_n);
    if (B.spi_closed)
        printf("the SPI master hung up\n");
    if (B.hpi_closed)
        printf("the HPI host hung up\n");
    if (B.ais_closed)
        printf("the AIS boot master hung up\n");
    if (B.share_on)
        printf("UHPI host: L2 shared, %" PRIu64 " words of it written, %u blocks shown\n", B.share_words, B.share_nshown);
    if (B.hpi && hpi_verify)
        uhpi_verify_report(B.hpi, B.hpi_started);
    if (B.poll_head)
        printf("main loop 0x%08x: %" PRIu64 " cycles skipped\n", B.poll_head,
               B.poll_skipped);
    if (B.pin_waited)
        printf("waited for a pin: %.1f host s slept\n", B.pin_waited);
    if (B.horizon != HZ_OFF) {
        printf("horizon %s: %" PRIu64 " runner iterations, %" PRIu64
               " horizons worked out (%" PRIu64 " ended at a transfer the dry run"
               " cannot follow), %" PRIu64 " of %" PRIu64 " slot interrupts before"
               " the horizon, %" PRIu64 " steps cut short, %" PRIu64
               " accesses at the bus to RAM off the map%s\n",
               B.horizon == HZ_ON ? "on" : "shadow", B.hz_iters, B.hz_preds,
               B.hz_unsure, B.hz_misses, B.hz_rises, B.hz_cuts, B.hz_guarded,
               B.guard_failed ? "; the channels' RAM could not all be taken off,"
               " so every slot was a horizon" : "");
        for (unsigned g = 0; g < B.nguard; g++)
            printf("horizon: 0x%08x-0x%08x off the map\n", B.guard[g][0],
                   B.guard[g][1]);
        if (B.guard_failed)
            printf("horizon: 0x%08x-0x%08x could not be taken off\n",
                   B.guard_missed[0], B.guard_missed[1]);
    }
    if (stop == C66X_STOP_UNDEF || stop == C66X_STOP_FAULT)
        printf("trap pc 0x%08x\n", c66x_trap_pc(c));
    printf("IER 0x%08x CSR 0x%08x ISTP 0x%08x\n", c66x_get_creg(c, 4),
           c66x_get_creg(c, 1), c66x_get_creg(c, 5));
    c66x_stats st;
    c66x_get_stats(c, &st);
    printf("%" PRIu64 " interrupts taken", st.interrupts);
    for (int line = C66X_INT_FIRST; line <= C66X_INT_LAST; line++)
        if (st.irq_edges[line])
            printf(", INT%d %u edges", line, st.irq_edges[line]);
    printf("\n");
    if (nhot) {
        qsort(hot, nh, sizeof(*hot), cmp_hot);
        for (unsigned k = 0; k < nh && k < nhot; k++)
            printf("hot %08x %" PRIu64 "\n", hot[k].pc, hot[k].n);
    }
    i2c_flush();
    printf("dsp clock %" PRIu64 " Hz\n", dsp_hz());
    for (unsigned n = 0; n < 3; n++)
        for (int tx = 0; tx < 2; tx++) {
            mcasp_dir *d = tx ? &B.tx[n] : &B.rx[n];

            if (d->frames)
                printf("mcasp%u %s: %u serializers x %u slots (mask 0x%x), "
                       "FIFO %u event %u, from cycle %" PRIu64 ", %" PRIu64
                       " frames, %" PRIu64 " words over/underrun\n", n,
                       tx ? "tx" : "rx", d->nser, d->slots, d->active,
                       d->depth, d->numevt, d->start, d->frames, d->xruns);
        }
    for (unsigned n = 0; n < 3; n++)
        if (B.wav[n].f) {
            wav_header(&B.wav[n]);
            fclose(B.wav[n].f);
        }
    spi_rx_flush((double)c66x_get_cycle(B.core) / dsp_hz());
    if (B.spi_frames)
        printf("spi: %" PRIu64 " frames sent, last reply %u words; %" PRIu64
               " words while SPI0 was disabled, %" PRIu64 " overruns, %" PRIu64
               " frames not clocked in time\n", B.spi_frames, B.spi_replied,
               B.spi_dropped, B.spi_overruns, B.spi_stalls);
    if (B.ais_asked)
        printf("spi: the boot master was asked for %" PRIu64 " frames and clocked %"
               PRIu64 "\n", B.ais_asked, B.ais_came);
    if (B.pcm >= 0) {
        printf("pcm: %" PRIu64 " frames in waited for in vain, %" PRIu64 " dropped behind, %" PRIu64
               " frames out not taken\n", B.pcm_starved, B.pcm_dropped, B.pcm_lost);
        /* Left open, Windows resets it and the listener loses what it has not read. */
        sock_close(B.pcm);
    }
    if (B.host_start >= 0) {
        double host = host_s(CLOCK_MONOTONIC) - B.host_start;
        double cpu = host_s(CLOCK_PROCESS_CPUTIME_ID) - B.cpu_start;
        double dsp = (double)(c66x_get_cycle(c) - B.start_cycle) / dsp_hz();

        printf("host: %.1f DSP s in %.1f host s since the core started, %.3f DSP s per"
               " host s, %.2f of a core; %.1f host s waiting for pcm in, %" PRIu64
               " frames on silence from a quiet sender\n", dsp, host,
               host > 0 ? dsp / host : 0, host > 0 ? cpu / host : 0, B.pcm_waited,
               B.pcm_silent);
    }
    if (B.spi_log)
        fclose(B.spi_log);
    if (B.spi_rxlog)
        fclose(B.spi_rxlog);
    if (B.hpi)
        uhpi_close(B.hpi);
    if (B.ais)
        aisboot_close(B.ais);
    if (isr_count) {
        double run_s = (double)total / dsp_hz();

        printf("INT%u: %" PRIu64 " services, %.0f cycles mean, %" PRIu64
               " max; %.1f Mcycles per second of run (%.1f%% of the core)\n",
               isr_line, isr_count, (double)isr_cycles / isr_count, isr_max,
               isr_cycles / run_s / 1e6, 100.0 * isr_cycles / total);
    }
    char jit[512];
    c66x_jit_report(c, jit, sizeof(jit));
    if (*jit)
        printf("%s\n", jit);
    printf("edma: %" PRIu64 " events, %" PRIu64 " transfers complete, %"
           PRIu64 " words to a peripheral port\n", B.edma.events,
           B.edma.completions, B.port_words);
    qsort(accesses, naccesses, sizeof(*accesses), cmp_access);
    for (unsigned i = 0; i < naccesses; i++)
        printf("%s %08x by %08x x%" PRIu64 "\n",
               accesses[i].write ? "write" : "read", accesses[i].addr,
               accesses[i].pc, accesses[i].n);
    if (dump) {
        fwrite(B.l2, 1, L2_SIZE, dump);
        fwrite(B.shram, 1, SHRAM_SIZE, dump);
        fclose(dump);
    }
    census();
    if (B.log)
        fclose(B.log);
    /* Writes C66X_JIT_PROFILE's profile, the DSP module generator's input. */
    c66x_free(c);
    return 0;
}
