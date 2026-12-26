/* SPDX-License-Identifier: GPL-2.0-or-later */
/* 78K0R core internals, shared by k0r_core.c, k0r_decode.c and k0r_exec.c. */
#ifndef K0R_PRIV_H
#define K0R_PRIV_H

#include "k0r.h"
#include <string.h>

#define K0R_PAGE_BITS 8
#define K0R_PAGES     (1u << (20 - K0R_PAGE_BITS))
#define K0R_ADDR_MASK 0xFFFFFu
#define K0R_DATA_BANK 0xF0000u      /* of 16-bit data addresses, no ES:    */
#define K0R_GPR_BASE  0xFFEE0u
#define K0R_VEC_BRK   0x0007Eu

enum { OK_NONE, OK_REG8, OK_REG16, OK_MEM, OK_IMM };

/* Numbered as the 3-bit and 2-bit register fields. */
enum { R_X, R_A, R_C, R_B, R_E, R_D, R_L, R_H };
enum { RP_AX, RP_BC, RP_DE, RP_HL };

/* What is added to the displacement of a memory operand. FIXED is a saddr or
 * SFR: a whole 20-bit address that ES: does not touch. */
enum {
    BR_FIXED, BR_ABS, BR_DE, BR_HL, BR_SP, BR_B, BR_C, BR_BC, BR_HL_B, BR_HL_C,
};

typedef struct k0r_opnd {
    uint8_t  kind;
    uint8_t  reg;           /* REG8: R_*, REG16: RP_*                      */
    uint8_t  base;          /* MEM: BR_*                                   */
    uint8_t  byte;          /* MEM: has a displacement byte, even if 0     */
    uint32_t disp;          /* MEM: displacement or address; IMM: value    */
} k0r_opnd;

enum k0r_op {
    /* The eight 8-bit operations, in the order of the instruction map. */
    OP_ADD, OP_ADDC, OP_SUB, OP_SUBC, OP_CMP, OP_AND, OP_OR, OP_XOR,
    OP_MOV, OP_XCH, OP_ONEB, OP_CLRB, OP_MOVS, OP_CMP0, OP_CMPS,
    OP_MOVW, OP_XCHW, OP_ONEW, OP_CLRW, OP_ADDW, OP_SUBW, OP_CMPW, OP_MULU,
    OP_INC, OP_DEC, OP_INCW, OP_DECW,
    OP_SHR, OP_SHRW, OP_SHL, OP_SHLW, OP_SAR, OP_SARW,
    OP_ROR, OP_ROL, OP_RORC, OP_ROLC, OP_ROLWC,
    OP_MOV1, OP_AND1, OP_OR1, OP_XOR1, OP_SET1, OP_CLR1, OP_NOT1,
    OP_CALL, OP_CALLT, OP_BRK, OP_RET, OP_RETI, OP_RETB,
    OP_PUSH, OP_POP, OP_BR,
    OP_BC, OP_BNC, OP_BZ, OP_BNZ, OP_BH, OP_BNH, OP_BT, OP_BF, OP_BTCLR,
    OP_SKC, OP_SKNC, OP_SKZ, OP_SKNZ, OP_SKH, OP_SKNH,
    OP_SEL, OP_NOP, OP_EI, OP_DI, OP_HALT, OP_STOP,
    OP_COUNT,
};

/* The bit operand of the bit instructions is dst or src, the other one being
 * OK_NONE for CY. */
typedef struct k0r_insn {
    uint32_t pc, target;
    uint8_t  len, op;
    uint8_t  es;            /* has the ES: prefix                          */
    uint8_t  word;          /* its memory operand is 16 bits wide          */
    uint8_t  bit;           /* bit number; shift count; register bank      */
    uint8_t  clocks;        /* when not branching, data not in flash       */
    uint8_t  hold;          /* holds interrupt requests back               */
    k0r_opnd dst, src;
} k0r_insn;

struct k0r_core {
    uint8_t *gpr;           /* host memory of 0xFFEE0                      */
    uint16_t sp;
    uint8_t  psw, es, cs;
    uint32_t pc, insn_pc;

    int      irq_vec;
    unsigned irq_level;
    int      hold;          /* the last instruction holds requests back    */
    int      sleeping;      /* 0, OP_HALT or OP_STOP                       */
    int      flash_data;    /* this instruction read data from flash       */
    int      yield;
    uint32_t brk, trap_pc;
    int      brk_skip;      /* resuming from the break address             */
    uint64_t clocks, deadline;

    FILE      *trace;
    k0r_symbol trace_sym;
    uint64_t   trace_from, trace_to;

    const uint8_t *rd[K0R_PAGES];
    uint8_t       *wr[K0R_PAGES];
    k0r_bus bus;
};

/* k0r_decode.c */
unsigned k0r_decode(const uint8_t *p, uint32_t pc, k0r_insn *in);
void     k0r_format(const k0r_insn *in, char *text, size_t size,
                    k0r_symbol sym);

/* k0r_exec.c: runs one decoded instruction and sets c->pc. Returns 0, or the
 * reason why a skipped instruction could not be stepped over. */
k0r_stop k0r_exec(k0r_core *c, const k0r_insn *in);

/* k0r_core.c */
k0r_stop k0r_fetch(k0r_core *c, uint32_t pc, k0r_insn *in);
void     k0r_push16(k0r_core *c, uint16_t val);
uint16_t k0r_pop16(k0r_core *c);
void     k0r_interrupt(k0r_core *c, uint32_t vec, uint32_t ret_pc);

/* Four banks of eight registers, bank 0 at the top. */
static inline uint8_t *k0r_reg8(k0r_core *c, unsigned r)
{
    unsigned bank = (c->psw & K0R_RBS1 ? 2 : 0) | (c->psw & K0R_RBS0 ? 1 : 0);

    return c->gpr + (3 - bank) * 8 + r;
}

static inline uint16_t k0r_get16(k0r_core *c, unsigned rp)
{
    const uint8_t *p = k0r_reg8(c, rp * 2);

    return p[0] | p[1] << 8;
}

static inline void k0r_set16(k0r_core *c, unsigned rp, uint16_t val)
{
    uint8_t *p = k0r_reg8(c, rp * 2);

    p[0] = val;
    p[1] = val >> 8;
}

#endif
