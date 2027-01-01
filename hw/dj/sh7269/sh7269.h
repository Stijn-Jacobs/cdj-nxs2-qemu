/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Renesas SH7269 (SH-2A, big-endian): the on-chip blocks every SH7269 board
 * shares. Register addresses and bit names are the hardware manual's
 * (R01UH0048EJ0300); a board maps the blocks it uses and wires their pins.
 */
#ifndef SH7269_H
#define SH7269_H
#include "qemu/osdep.h"
#include "qemu/units.h"
#include "qemu/timer.h"
#include "qemu/thread.h"
#include "qemu/error-report.h"
#include "qapi/error.h"
#include "cpu.h"
#include "hw/core/sysbus.h"
#include "hw/core/boards.h"
#include "hw/core/loader.h"
#include "hw/core/irq.h"
#include "hw/misc/unimp.h"
#include "system/system.h"
#include "system/reset.h"
#include "system/address-spaces.h"
#include "system/physmem.h"
#include "chardev/char-fe.h"
#include "migration/vmstate.h"

/* P0, the peripheral clock of CMT, MTU2, SCIF and ADC: CMCOR 4165 at P0/8
 * is the 1 ms tick of both SH7269 firmwares on these boards. */
#define SH7269_P0_HZ        33333333

/*
 * Interrupts (sh7269_irq.c). Delivery carries one vector in
 * env.sh2a_irq_vector, so sources queue here and are presented one at a
 * time, highest level first.
 */
typedef struct Sh7269IrqOptions {
    bool fifo;          /* strict arrival order, unconditional ack */
    bool no_kick;       /* do not kick the vCPU when presenting */
    bool debug;
} Sh7269IrqOptions;

void sh7269_irq_init(SuperHCPU *cpu, const Sh7269IrqOptions *opt);
void sh7269_irq_raise(uint16_t vec, uint8_t level);
void sh7269_irq_ack(uint16_t vec);
unsigned sh7269_irq_refused(void);

/* INTC at 0xFFFE0800 (sh7269_intc.c): the priority a source's IPR field
 * holds now, 0 when it is masked or has no field. */
void sh7269_intc_init(MemoryRegion *sysmem);
uint8_t sh7269_intc_level(uint16_t vec);
/* The level on the pin IRQ<n>. An edge ICR1 selects requests vector 64 + n,
 * while the pin has its IRQ function. */
void sh7269_intc_irq_pin(unsigned n, bool level, bool selected);

/*
 * Raise at the source's IPR level. A level of 0 masks the source, as on the
 * chip; the request is dropped, not held.
 */
static inline void sh7269_irq_raise_ipr(uint16_t vec)
{
    uint8_t level = sh7269_intc_level(vec);

    if (level) {
        sh7269_irq_raise(vec, level);
    }
}

/* CMT at 0xFFFEC000 (sh7269_cmt.c), channels 0 and 1. */
typedef struct Sh7269CmtOptions {
    unsigned speed_pct;         /* 100 = the chip's rate */
    uint8_t cmi0_level;         /* 0: from IPR12 */
    bool debug;
} Sh7269CmtOptions;

void sh7269_cmt_init(MemoryRegion *sysmem, const Sh7269CmtOptions *opt);

/*
 * Ports A to J at 0xFFFE3800 (sh7269_port.c), 0x20 bytes each: control
 * registers CR7..CR0, then IOR1/IOR0, DR1/DR0 and PR1/PR0. A pin is
 * (port letter - 'A') * 32 + bit, port I does not exist. PR reads an output
 * pin's data bit and an input pin's level.
 */
#define SH7269_PIN(port, bit)   ((((port) - 'A') << 5) | (bit))

typedef struct Sh7269Port Sh7269Port;

/* Maps the ports named, e.g. "F" or "ABCDEFGHJ". */
Sh7269Port *sh7269_port_init(MemoryRegion *sysmem, const char *ports);
/* The level an output pin drives, as a qemu_irq for the board to connect. */
void sh7269_port_connect(Sh7269Port *s, unsigned pin, qemu_irq out);
/* An input pin's level; a board input sets it, the default is low. */
void sh7269_port_set_input(Sh7269Port *s, unsigned pin, bool level);
qemu_irq sh7269_port_input(Sh7269Port *s, unsigned pin);
/* The pin a name like "pg0" means, or -1. */
int sh7269_port_pin(const char *name);
/* Wires every pin that has a chardev p<port><bit> (pj13, pf0) out of the
 * machine, one byte '0' or '1' per edge each way. */
void sh7269_port_attach_chardevs(Sh7269Port *s);

/*
 * DMAC at 0xFFFE1000 (sh7269_dmac.c), 16 channels. A channel whose CHCR.RS
 * selects DMARS moves a unit only while the peripheral named there requests
 * one; a peripheral registers its DMARS code (MID << 2 | RID) and calls
 * sh7269_dmac_request() when its request may have come up. Auto-request
 * channels, and DMARS codes no peripheral registered, run to the end at
 * once.
 */
typedef struct Sh7269Dmac Sh7269Dmac;

typedef struct Sh7269DmaXfer {
    unsigned ch;
    uint32_t chcr;
    uint32_t sar0, dar0;        /* where the transfer started */
    uint32_t sar, dar;          /* where it stopped */
    uint32_t units;
    unsigned unit;              /* bytes per unit */
} Sh7269DmaXfer;

typedef enum {
    SH7269_DMA_ENGINE,          /* the DMAC moves the data */
    SH7269_DMA_MOVED,           /* the board moved it: finish the transfer */
    SH7269_DMA_WAIT,            /* the board finishes it later */
} Sh7269DmaClaim;

/* What a board adds to the DMAC, all optional. */
typedef struct Sh7269DmacBoard {
    void *opaque;
    /* The CHCR a run sees; a board may keep a transfer it accepted alive. */
    uint32_t (*run_chcr)(void *opaque, unsigned ch, uint32_t chcr);
    /* The channel cannot run (DE or DME clear, TE set). */
    void (*idle)(void *opaque, unsigned ch);
    /* The guest wrote CHCR with DE clear. */
    void (*de_cleared)(void *opaque, unsigned ch);
    /* Before the engine; may move the data itself and advance SAR/DAR,
     * which are stored back when it answers WAIT. */
    Sh7269DmaClaim (*claim)(void *opaque, unsigned ch, uint32_t chcr,
                            uint32_t *sar, uint32_t *dar, uint32_t *units);
    /* After TE is set and the reload applied, before DEI. */
    void (*done)(void *opaque, const Sh7269DmaXfer *x);
    uint8_t dei_level;          /* 0: from IPR06..IPR09 */
    bool clear_de;              /* DE drops with TE at the end */
} Sh7269DmacBoard;

typedef struct Sh7269DmaPeer {
    /* Units the peripheral would move now. */
    uint32_t (*ready)(void *opaque);
    void *opaque;
} Sh7269DmaPeer;

Sh7269Dmac *sh7269_dmac_init(MemoryRegion *sysmem, SuperHCPU *cpu,
                             const Sh7269DmacBoard *board);
void sh7269_dmac_peer(Sh7269Dmac *s, uint8_t dmars, const Sh7269DmaPeer *p);
void sh7269_dmac_request(Sh7269Dmac *s, uint8_t dmars);
void sh7269_dmac_run(Sh7269Dmac *s, unsigned ch);
/* An enabled channel is set to this code: its interrupt is the DMAC's, not
 * the CPU's. */
bool sh7269_dmac_selected(Sh7269Dmac *s, uint8_t dmars);
/* The bytes that channel has still to move; 0 without one. */
uint32_t sh7269_dmac_left(Sh7269Dmac *s, uint8_t dmars);
/* Units a peripheral moves in one go between buf and the memory end of the
 * channel set to its code, reloads and DEI included. Returns how many the
 * channel took; 0 when it is not one plain run of memory. */
uint32_t sh7269_dmac_stream(Sh7269Dmac *s, uint8_t dmars, uint8_t *buf,
                            uint32_t units, unsigned unit, bool to_memory);
uint32_t sh7269_dmac_reg(Sh7269Dmac *s, unsigned ch, unsigned reg);

/* DMAC registers of one channel, for sh7269_dmac_reg. */
enum { SH7269_SAR, SH7269_DAR, SH7269_TCR, SH7269_CHCR };

/* DEI0..DEI15 are vectors 108..168 in steps of 4 (manual table 7.4). */
#define SH7269_DEI_VECTOR(ch)   (108 + (ch) * 4)

/*
 * RSPI (sh7269_rspi.c). A master with an SPI slave on its wire: each frame
 * written to SPDR is shifted out and the slave's answer lands in the receive
 * FIFO. SPE frames the transfer: the slave is selected while SPE is set.
 */
typedef struct Sh7269SpiSlave {
    void (*select)(void *opaque, bool on);
    uint8_t (*xfer)(void *opaque, uint8_t mosi);
    void *opaque;
} Sh7269SpiSlave;

typedef struct Sh7269Rspi Sh7269Rspi;

Sh7269Rspi *sh7269_rspi_init(MemoryRegion *sysmem, hwaddr base, unsigned ch,
                             Sh7269Dmac *dmac);
void sh7269_rspi_attach(Sh7269Rspi *s, const Sh7269SpiSlave *slave);
const uint8_t *sh7269_rspi_regs(Sh7269Rspi *s);

/* A serial NOR flash on an RSPI (sh7269_spiflash.c), backed by a buffer. */
void sh7269_spiflash_attach(Sh7269Rspi *rspi, uint8_t *data, uint32_t size,
                            const uint8_t jedec[3]);

/*
 * SCIF (sh7269_scif.c) in clocked synchronous mode. A master clocks a byte
 * for each byte written to SCFTDR; a slave moves bytes only when its peer
 * clocks them. The link is the chardev: what the SCIF shifts out goes to
 * it, and what it sends is what the SCIF shifts in.
 */
typedef struct Sh7269Scif Sh7269Scif;

Sh7269Scif *sh7269_scif_init(MemoryRegion *sysmem, hwaddr base, unsigned ch,
                             Sh7269Dmac *dmac, Chardev *chr);

/* A board's far end in place of the chardev: it gets each byte the SCIF
 * shifts out and hands back what comes in with sh7269_scif_receive. */
typedef struct Sh7269ScifPeer {
    void (*send)(void *opaque, uint8_t byte);
    void *opaque;
} Sh7269ScifPeer;

void sh7269_scif_set_peer(Sh7269Scif *s, const Sh7269ScifPeer *peer);
void sh7269_scif_receive(Sh7269Scif *s, const uint8_t *buf, int size);

/*
 * SSIF0-5 at 0xFFFF0000 (sh7269_ssif.c), the audio ports. A clock the board
 * does not have is 0, and a channel set to it never moves a word.
 */
typedef struct Sh7269Ssif Sh7269Ssif;

typedef struct Sh7269SsifClocks {
    uint32_t x1_hz, clk_hz;     /* AUDIO_X1 and AUDIO_CLK, for a master */
    uint32_t outside_fs;        /* frames a second a slave is clocked at */
} Sh7269SsifClocks;

/* The far end of one channel, in 32-bit FIFO words, n at a time. */
typedef struct Sh7269SsifPeer {
    void (*send)(void *opaque, const uint32_t *words, uint32_t n);
    void (*receive)(void *opaque, uint32_t *words, uint32_t n);
    void *opaque;
} Sh7269SsifPeer;

Sh7269Ssif *sh7269_ssif_init(MemoryRegion *sysmem, Sh7269Dmac *dmac,
                             const Sh7269SsifClocks *clocks);
void sh7269_ssif_set_peer(Sh7269Ssif *s, unsigned ch,
                          const Sh7269SsifPeer *peer);

/* MTU2 at 0xFFFE4000 (sh7269_mtu2.c): channel 2's phase counting, its
 * encoder on the chardev mtu2.2. */
typedef struct Sh7269Mtu2 Sh7269Mtu2;

Sh7269Mtu2 *sh7269_mtu2_init(MemoryRegion *sysmem);

/* ADC at 0xE8005800 (sh7269_adc.c), AN0-AN7 on the chardevs adc.<n>. */
typedef struct Sh7269Adc Sh7269Adc;

Sh7269Adc *sh7269_adc_init(MemoryRegion *sysmem);

/*
 * IIC3 (sh7269_iic3.c), master mode. Each channel is a QEMU I2C bus, so a
 * board hangs its devices on it with i2c_slave_create_simple().
 */
typedef struct I2CBus I2CBus;
I2CBus *sh7269_iic3_init(MemoryRegion *sysmem, hwaddr base, unsigned ch);

#endif
