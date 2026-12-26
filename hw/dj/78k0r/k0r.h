/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Renesas 78K0R core library -- public interface.
 *
 * An instruction interpreter for the 78K0R CPU, the 16-bit controller that
 * leads the DJM-850 and the DJM-900nexus and helps in the DJM-2000. Written
 * from Renesas' "78K0R Microcontrollers User's Manual: Instructions"
 * (R01US0029EJ0600, formerly U17792). The core owns the registers, the
 * instruction set and the interrupt sequence; everything in the 1 MiB
 * address space that is not mapped as host memory, the SFRs first of all,
 * goes through the bus. No QEMU dependency: the same objects link into the
 * offline runner and a machine.
 */
#ifndef K0R_H
#define K0R_H

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

typedef struct k0r_core k0r_core;

/* Anything the core does not map as host memory. Sizes are 1 or 2 bytes; a
 * 2-byte access is always at an even address. ack is called when the core
 * accepts the request it was given with k0r_set_irq, so the interrupt
 * controller can clear its flag. */
typedef struct k0r_bus {
    void     *opaque;
    uint32_t (*read)(void *opaque, uint32_t addr, unsigned size);
    void     (*write)(void *opaque, uint32_t addr, uint32_t val, unsigned size);
    void     (*ack)(void *opaque, unsigned vec);
} k0r_bus;

typedef enum k0r_stop {
    K0R_STOP_BUDGET = 0,    /* ran the whole budget                        */
    K0R_STOP_HALT,          /* in HALT with no request to wake it          */
    K0R_STOP_STOP,          /* the same in STOP                            */
    K0R_STOP_UNDEF,         /* no decoding for the bytes at k0r_trap_pc()  */
    K0R_STOP_FETCH,         /* no program memory at k0r_trap_pc()          */
    K0R_STOP_BREAK,         /* reached the address given to k0r_set_break  */
} k0r_stop;

/* Register numbers for k0r_get_reg/k0r_set_reg. The pairs are the ones of the
 * bank that PSW selects. */
enum {
    K0R_AX, K0R_BC, K0R_DE, K0R_HL, K0R_SP, K0R_PSW, K0R_ES, K0R_CS, K0R_PC,
};

/* PSW bits. */
enum {
    K0R_CY   = 1u << 0, K0R_ISP0 = 1u << 1, K0R_ISP1 = 1u << 2,
    K0R_RBS0 = 1u << 3, K0R_AC   = 1u << 4, K0R_RBS1 = 1u << 5,
    K0R_Z    = 1u << 6, K0R_IE   = 1u << 7,
};

/* The registers every 78K0R has at a fixed address (manual, table 3-3). The
 * core answers for these itself. */
enum {
    K0R_ADDR_SPL = 0xFFFF8, K0R_ADDR_SPH = 0xFFFF9, K0R_ADDR_PSW = 0xFFFFA,
    K0R_ADDR_CS  = 0xFFFFC, K0R_ADDR_ES  = 0xFFFFD,
};

k0r_core *k0r_new(const k0r_bus *bus);
void      k0r_free(k0r_core *c);

/* Host memory the core reads and writes directly. base and size are
 * multiples of 256. The page at 0xFFE00 has to be RAM: the general registers
 * live at 0xFFEE0 to 0xFFEFF. */
void k0r_map_ram(k0r_core *c, uint32_t base, uint32_t size, uint8_t *host);
/* Host memory the core reads directly but writes through the bus: the flash
 * and its mirror. Reading it as data costs the extra clocks of flash. */
void k0r_map_rom(k0r_core *c, uint32_t base, uint32_t size,
                 const uint8_t *host);

/* Reset: PSW 0x06, ES 0x0F, CS 0, PC from the vector at 0. */
void     k0r_reset(k0r_core *c);
k0r_stop k0r_step(k0r_core *c, uint64_t budget, uint64_t *executed);

/* Makes k0r_step return after the current instruction. */
void k0r_yield(k0r_core *c);

/* Makes k0r_step return once the clock count reaches clocks (0: no limit). */
void k0r_set_deadline(k0r_core *c, uint64_t clocks);

/* The unmasked request that comes first (vec: address of its vector, level:
 * priority 0-3, 0 the highest), or vec < 0 for none. It ends HALT and STOP
 * whatever PSW says; the core takes it when IE is set and level is not above
 * ISP, then calls bus->ack. */
void k0r_set_irq(k0r_core *c, int vec, unsigned level);

/* Holds a request back until the next instruction is done, as writing an
 * interrupt control register does. For the bus's write. */
void k0r_hold_irq(k0r_core *c);

/* CPU clocks since reset, counted after the manual's operation list. Time
 * spent in HALT is added with k0r_skip_clocks. */
uint64_t k0r_clocks(const k0r_core *c);
void     k0r_skip_clocks(k0r_core *c, uint64_t n);

uint32_t k0r_get_reg(const k0r_core *c, unsigned reg);
void     k0r_set_reg(k0r_core *c, unsigned reg, uint32_t val);
uint32_t k0r_trap_pc(const k0r_core *c);

/* The address of the instruction being executed, for the bus. */
uint32_t k0r_insn_pc(const k0r_core *c);

/* Memory as the core sees it (host memory, its own registers or the bus). */
uint32_t k0r_read(k0r_core *c, uint32_t addr, unsigned size);
void     k0r_write(k0r_core *c, uint32_t addr, uint32_t val, unsigned size);

/* Names an address in a listing, or returns NULL. */
typedef const char *(*k0r_symbol)(uint32_t addr);

/* One line per executed instruction to f while the clock count lies in
 * [from, to). NULL stops it. */
void k0r_set_trace(k0r_core *c, FILE *f, uint64_t from, uint64_t to,
                   k0r_symbol sym);

/* Stop before executing the instruction at pc (0 clears). */
void k0r_set_break(k0r_core *c, uint32_t pc);

#define K0R_MAX_INSN 5

/* What the instruction does to the flow of the program. */
typedef enum k0r_flow {
    K0R_FLOW_NEXT,          /* goes on behind it                           */
    K0R_FLOW_SKIP,          /* goes on behind it or behind the next one    */
    K0R_FLOW_BRANCH,        /* goes on behind it or at target              */
    K0R_FLOW_JUMP,          /* goes on at target                           */
    K0R_FLOW_JUMP_REG,      /* goes on where AX says                       */
    K0R_FLOW_CALL,          /* calls target                                */
    K0R_FLOW_CALL_REG,      /* calls where a register pair says            */
    K0R_FLOW_CALL_TABLE,    /* calls what the table entry at target holds  */
    K0R_FLOW_RETURN,
} k0r_flow;

/* A data address the instruction names itself, without a base register. */
typedef struct k0r_ref {
    uint32_t addr;          /* 20 bits; bits 19-16 are ES's when es is set */
    uint8_t  size, es, reads, writes;
} k0r_ref;

typedef struct k0r_info {
    k0r_flow flow;
    uint32_t target;
    unsigned nref;
    k0r_ref  ref[2];
} k0r_info;

/* Decodes the instruction in bytes[] (K0R_MAX_INSN valid bytes) at address
 * pc: returns its length, 0 if it has no decoding. Writes its text in the
 * manual's notation to text and its flow and addresses to info when they are
 * not NULL. */
unsigned k0r_disas(const uint8_t *bytes, uint32_t pc, char *text, size_t size,
                   k0r_info *info, k0r_symbol sym);

#endif
