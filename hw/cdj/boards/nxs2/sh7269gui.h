/* SPDX-License-Identifier: GPL-2.0-or-later */
/* The CDJ-2000NXS2 display board (sh7269gui.c) and its device files
 * (sh7269_*.c): what one file uses of another. */
#ifndef SH7269GUI_H
#define SH7269GUI_H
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
#include "hw/misc/unimp.h"
#include "system/system.h"
#include "system/reset.h"
#include "system/address-spaces.h"
#include "system/physmem.h"
#include "chardev/char-fe.h"
#include "ui/console.h"
#include "ui/input.h"
#include "migration/vmstate.h"

typedef struct {
    CharFrontend chr;
    bool present;
    GByteArray *rx;                  /* bytes from the peer, not yet consumed */
    GArray *rx_hash;                 /* one hash per COMPLETE frame in rx */
    GHashTable *rx_count;            /* hash -> how many copies are in rx */
    unsigned dedup_dropped;          /* frames evicted as duplicates */
    unsigned dupcap_dropped;         /* frames collapsed by the dup cap */
    unsigned fresh_dropped;          /* heartbeats superseded by newer ones */
    uint8_t last_hb[4096];           /* newest pure heartbeat seen (FRESH) */
    bool have_hb;
    unsigned fifo_dropped;           /* frames evicted from the front */
    uint64_t rx_in_bytes;            /* bytes the socket has delivered */
    unsigned rx_in_bucket[60];       /* ... per second of virtual time */
    unsigned poll_bucket[60];        /* can_receive calls per second   */
    /* Host time at the first event of each virtual second, to tell a stalled
     * guest from a stalled process. */
    int64_t rx_wall[60];             /* host ms at first arrival that second */
    int64_t poll_wall[60];           /* host ms at first poll that second    */
    /* migrated: rx and rx_hash as flat buffers */
    uint8_t *mig_rx;
    uint32_t mig_rx_len;
    uint32_t *mig_hash;
    uint32_t mig_hash_len;
} SpiLink;

extern SpiLink spilink;

/*
 * SPI is not a queue: whatever the slave has armed when the master clocks a
 * frame is what it gets. MAIN sends far faster than the GUI reads, so only
 * the most recent frames are kept.
 */
#define SPILINK_FRAME       4096

void spilink_init(void);
int64_t spilink_idle_ms(void);
void spilink_hash_sync(void);
bool spilink_is_heartbeat(const uint8_t *f);
void spilink_consume_hashes(uint32_t n);
void spilink_rxdump(const uint8_t *p, uint32_t n);
void gui_wall_report(const char *what, const int64_t *wall, size_t n);

#define SH2A_IRQ_QUEUE_LEN  32

typedef struct {
    uint16_t vec;
    uint8_t level;
    bool used;
} Sh2aIrq;

struct Sh2aIrqQueue {
    Sh2aIrq q[SH2A_IRQ_QUEUE_LEN];
    unsigned head, tail;
    QEMUTimer *pump;
    SuperHCPU *cpu;
    unsigned dropped;
    uint16_t cur_vec;        /* vector last handed to the CPU */
    uint8_t cur_level;
    bool cur_valid;          /* ... and not yet taken or cancelled */
    unsigned stolen;         /* foreign acknowledgements refused */
    unsigned presented;
    int64_t present_ns;
    int64_t warn_ns;
    unsigned warned_stuck;
};

extern struct Sh2aIrqQueue sh2a_irq;

void sh2a_ack(SuperHCPU *cpu, uint16_t vec);
void sh2a_raise(SuperHCPU *cpu, uint16_t vec, uint8_t level);

/* LCD frame memory; the DMAC marks a new frame when a transfer lands here. */
#define SH7269_LCD_BASE     0x2C000000
#define SH7269_LCD_SIZE     (4 * MiB)

void lcd_mark_dirty(void);
void lcd_init(MemoryRegion *sysmem, MemoryRegion *sdram);
void vdc_init(MemoryRegion *sysmem);
void vdcsys_init(MemoryRegion *sysmem, SuperHCPU *cpu);

void cmt_init(MemoryRegion *sysmem, SuperHCPU *cpu);
void portf_init(MemoryRegion *sysmem, SuperHCPU *cpu);
void rspi_init(MemoryRegion *sysmem);
int64_t rspi_xfer_ns(uint32_t words);
void intc_init(MemoryRegion *sysmem);

void dmac_init(MemoryRegion *sysmem, SuperHCPU *cpu);

#define GUI_LOADTAB_MAX     20
struct GuiCode {
    uint32_t dest, size;
};
extern struct GuiCode gui_code[GUI_LOADTAB_MAX];
extern unsigned gui_code_n;

void gui_mpoke_init(void);
void gui_clock_dt_init(void);
void gui_frame_ms_init(void);

#endif
