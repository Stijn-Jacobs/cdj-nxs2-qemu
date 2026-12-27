/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 78K0R instruction semantics, after chapters 5 and 6 of the instruction
 * manual. Where the manual calls a flag undefined (AC after the 16-bit
 * operations) it is left alone.
 */
#include "k0r_priv.h"

/* Clocks a data read from flash costs on top of the listed ones, and what a
 * taken branch adds. */
#define FLASH_CLOCKS 3
#define TAKEN_CLOCKS 2

static uint32_t address(k0r_core *c, const k0r_insn *in, const k0r_opnd *o)
{
    uint32_t base = in->es ? (uint32_t)c->es << 16 : K0R_DATA_BANK;

    switch (o->base) {
    case BR_FIXED: return o->disp;
    case BR_DE:    base += k0r_get16(c, RP_DE); break;
    case BR_HL:    base += k0r_get16(c, RP_HL); break;
    case BR_SP:    base = K0R_DATA_BANK + c->sp; break;
    case BR_B:     base += *k0r_reg8(c, R_B); break;
    case BR_C:     base += *k0r_reg8(c, R_C); break;
    case BR_BC:    base += k0r_get16(c, RP_BC); break;
    case BR_HL_B:  base += k0r_get16(c, RP_HL) + *k0r_reg8(c, R_B); break;
    case BR_HL_C:  base += k0r_get16(c, RP_HL) + *k0r_reg8(c, R_C); break;
    }
    return (base + o->disp) & K0R_ADDR_MASK;
}

static uint32_t load(k0r_core *c, const k0r_insn *in, const k0r_opnd *o)
{
    switch (o->kind) {
    case OK_REG8:  return *k0r_reg8(c, o->reg);
    case OK_REG16: return k0r_get16(c, o->reg);
    case OK_MEM:   return k0r_read(c, address(c, in, o), in->word ? 2 : 1);
    default:       return o->disp;
    }
}

static void store(k0r_core *c, const k0r_insn *in, const k0r_opnd *o, uint32_t val)
{
    switch (o->kind) {
    case OK_REG8:  *k0r_reg8(c, o->reg) = val; break;
    case OK_REG16: k0r_set16(c, o->reg, val); break;
    case OK_MEM:   k0r_write(c, address(c, in, o), val, in->word ? 2 : 1); break;
    }
}

static void set_flag(k0r_core *c, unsigned flag, int on)
{
    c->psw = on ? c->psw | flag : c->psw & ~flag;
}

static int carry(const k0r_core *c)
{
    return c->psw & K0R_CY;
}

/* Z and CY from a sum or difference that keeps its carry or borrow above the
 * operand's top bit. */
static uint32_t arith(k0r_core *c, uint32_t res, unsigned bits)
{
    uint32_t mask = (1u << bits) - 1;

    set_flag(c, K0R_Z, !(res & mask));
    set_flag(c, K0R_CY, res >> bits & 1);
    return res & mask;
}

static uint32_t arith8(k0r_core *c, uint32_t a, uint32_t b, uint32_t res)
{
    set_flag(c, K0R_AC, (a ^ b ^ res) & 0x10);
    return arith(c, res, 8);
}

static void alu(k0r_core *c, const k0r_insn *in)
{
    uint32_t a = load(c, in, &in->dst), b = load(c, in, &in->src), res = 0;

    switch (in->op) {
    case OP_ADD:  res = arith8(c, a, b, a + b); break;
    case OP_ADDC: res = arith8(c, a, b, a + b + carry(c)); break;
    case OP_SUB:  res = arith8(c, a, b, a - b); break;
    case OP_SUBC: res = arith8(c, a, b, a - b - carry(c)); break;
    case OP_CMP:  arith8(c, a, b, a - b); return;
    case OP_AND:  res = a & b; break;
    case OP_OR:   res = a | b; break;
    case OP_XOR:  res = a ^ b; break;
    }
    set_flag(c, K0R_Z, !res);
    store(c, in, &in->dst, res);
}

static void step8(k0r_core *c, const k0r_insn *in, int delta)
{
    uint32_t a = load(c, in, &in->dst), res = (a + delta) & 0xFF;

    set_flag(c, K0R_Z, !res);
    set_flag(c, K0R_AC, (a ^ res) & 0x10);
    store(c, in, &in->dst, res);
}

static void shift(k0r_core *c, const k0r_insn *in)
{
    unsigned n = in->bit, bits = in->dst.kind == OK_REG16 ? 16 : 8;
    uint32_t v = load(c, in, &in->dst);

    switch (in->op) {
    case OP_SHL: case OP_SHLW:
        v <<= n;
        set_flag(c, K0R_CY, v >> bits & 1);
        break;
    case OP_SAR: case OP_SARW:
        if (v >> (bits - 1)) {
            v |= ~0u << bits;
        }
        /* fall through */
    default:
        set_flag(c, K0R_CY, v >> (n - 1) & 1);
        v >>= n;
        break;
    }
    store(c, in, &in->dst, v);
}

static void rotate(k0r_core *c, const k0r_insn *in)
{
    unsigned bits = in->dst.kind == OK_REG16 ? 16 : 8;
    uint32_t v = load(c, in, &in->dst);
    unsigned low = v & 1, high = v >> (bits - 1), cy = carry(c);

    switch (in->op) {
    case OP_ROR:  v = v >> 1 | low << 7; break;
    case OP_RORC: v = v >> 1 | cy << 7; break;
    case OP_ROL:  v = v << 1 | high; break;
    default:      v = v << 1 | cy; break;
    }
    set_flag(c, K0R_CY, in->op == OP_ROR || in->op == OP_RORC ? low : high);
    store(c, in, &in->dst, v);
}

static void bit_op(k0r_core *c, const k0r_insn *in)
{
    unsigned mask = 1u << in->bit;
    int cy = carry(c), bit;

    if (in->src.kind != OK_NONE) {
        bit = !!(load(c, in, &in->src) & mask);
        switch (in->op) {
        case OP_MOV1: cy = bit; break;
        case OP_AND1: cy &= bit; break;
        case OP_OR1:  cy |= bit; break;
        case OP_XOR1: cy ^= bit; break;
        }
        set_flag(c, K0R_CY, cy);
        return;
    }
    bit = in->op == OP_SET1 || (in->op == OP_MOV1 && cy);
    if (in->dst.kind == OK_NONE) {
        set_flag(c, K0R_CY, in->op == OP_NOT1 ? !cy : bit);
    } else {
        uint32_t v = load(c, in, &in->dst);

        store(c, in, &in->dst, bit ? v | mask : v & ~mask);
    }
}

static int condition(const k0r_core *c, unsigned op)
{
    int cy = !!(c->psw & K0R_CY), z = !!(c->psw & K0R_Z);

    switch (op) {
    case OP_BC: case OP_SKC:   return cy;
    case OP_BNC: case OP_SKNC: return !cy;
    case OP_BZ: case OP_SKZ:   return z;
    case OP_BNZ: case OP_SKNZ: return !z;
    case OP_BH: case OP_SKH:   return !(z || cy);
    default:                   return z || cy;
    }
}

static void branch(k0r_core *c, const k0r_insn *in)
{
    c->pc = in->target;
    c->clocks += TAKEN_CLOCKS;
}

static void branch_on_bit(k0r_core *c, const k0r_insn *in)
{
    uint32_t v = load(c, in, &in->dst), mask = 1u << in->bit;

    if (!(v & mask) != (in->op == OP_BF)) {
        return;
    }
    if (in->op == OP_BTCLR) {
        store(c, in, &in->dst, v & ~mask);
    }
    branch(c, in);
}

static void call(k0r_core *c, const k0r_insn *in, uint32_t target)
{
    uint32_t ret = in->pc + in->len;

    k0r_push16(c, ret >> 16 & 0xF);
    k0r_push16(c, ret);
    c->pc = target & K0R_ADDR_MASK;
}

/* A skipped instruction costs one clock, two with the ES: prefix. */
static k0r_stop skip(k0r_core *c)
{
    k0r_insn next;
    k0r_stop why = k0r_fetch(c, c->pc, &next);

    if (!why) {
        c->pc = (c->pc + next.len) & K0R_ADDR_MASK;
        c->clocks += 1 + next.es;
    }
    return why;
}

k0r_stop k0r_exec(k0r_core *c, const k0r_insn *in)
{
    uint8_t a = *k0r_reg8(c, R_A);
    uint32_t v, w;
    k0r_stop why = K0R_STOP_BUDGET;

    c->flash_data = 0;
    c->hold = in->hold;
    c->pc = (in->pc + in->len) & K0R_ADDR_MASK;
    c->clocks += in->clocks;

    switch (in->op) {
    case OP_ADD: case OP_ADDC: case OP_SUB: case OP_SUBC: case OP_CMP:
    case OP_AND: case OP_OR: case OP_XOR:
        alu(c, in);
        break;
    case OP_MOV: case OP_MOVW:
        store(c, in, &in->dst, load(c, in, &in->src));
        break;
    case OP_XCH: case OP_XCHW:
        v = load(c, in, &in->dst);
        w = load(c, in, &in->src);
        store(c, in, &in->dst, w);
        store(c, in, &in->src, v);
        break;
    case OP_ONEB: case OP_ONEW:
        store(c, in, &in->dst, 1);
        break;
    case OP_CLRB: case OP_CLRW:
        store(c, in, &in->dst, 0);
        break;
    case OP_MOVS:
        v = load(c, in, &in->src);
        store(c, in, &in->dst, v);
        set_flag(c, K0R_Z, !v);
        set_flag(c, K0R_CY, !v || !a);
        break;
    case OP_CMP0:
        arith8(c, load(c, in, &in->dst), 0, load(c, in, &in->dst));
        break;
    case OP_CMPS:
        v = load(c, in, &in->dst);
        w = load(c, in, &in->src);
        arith8(c, v, w, v - w);
        set_flag(c, K0R_CY, v != w || !a || !v);
        break;
    case OP_ADDW:
        v = load(c, in, &in->dst);
        w = v + load(c, in, &in->src);
        store(c, in, &in->dst, in->dst.kind == OK_MEM ? w : arith(c, w, 16));
        break;
    case OP_SUBW:
        v = load(c, in, &in->dst);
        w = v - load(c, in, &in->src);
        store(c, in, &in->dst, in->dst.kind == OK_MEM ? w : arith(c, w, 16));
        break;
    case OP_CMPW:
        arith(c, load(c, in, &in->dst) - load(c, in, &in->src), 16);
        break;
    case OP_MULU:
        k0r_set16(c, RP_AX, a * *k0r_reg8(c, R_X));
        break;
    case OP_INC:
        step8(c, in, 1);
        break;
    case OP_DEC:
        step8(c, in, -1);
        break;
    case OP_INCW:
        store(c, in, &in->dst, load(c, in, &in->dst) + 1);
        break;
    case OP_DECW:
        store(c, in, &in->dst, load(c, in, &in->dst) - 1);
        break;
    case OP_SHR: case OP_SHRW: case OP_SHL: case OP_SHLW: case OP_SAR:
    case OP_SARW:
        shift(c, in);
        break;
    case OP_ROR: case OP_ROL: case OP_RORC: case OP_ROLC: case OP_ROLWC:
        rotate(c, in);
        break;
    case OP_MOV1: case OP_AND1: case OP_OR1: case OP_XOR1: case OP_SET1:
    case OP_CLR1: case OP_NOT1:
        bit_op(c, in);
        break;

    case OP_CALL:
        if (in->dst.kind == OK_REG16) {
            call(c, in, (uint32_t)c->cs << 16 | k0r_get16(c, in->dst.reg));
        } else {
            call(c, in, in->target);
        }
        break;
    case OP_CALLT:
        call(c, in, k0r_read(c, in->target, 2));
        /* Its five clocks include the read of the table. */
        c->flash_data = 0;
        break;
    case OP_BRK:
        k0r_interrupt(c, K0R_VEC_BRK, c->pc);
        break;
    case OP_RET:
        v = k0r_pop16(c);
        c->pc = v | (k0r_pop16(c) & 0xF) << 16;
        break;
    case OP_RETI: case OP_RETB:
        v = k0r_pop16(c);
        w = k0r_pop16(c);
        c->pc = v | (w & 0xF) << 16;
        c->psw = w >> 8;
        break;
    case OP_PUSH:
        if (in->dst.kind == OK_REG16) {
            k0r_push16(c, k0r_get16(c, in->dst.reg));
        } else {
            k0r_push16(c, c->psw << 8);
        }
        break;
    case OP_POP:
        v = k0r_pop16(c);
        if (in->dst.kind == OK_REG16) {
            k0r_set16(c, in->dst.reg, v);
        } else {
            c->psw = v >> 8;
        }
        break;
    case OP_BR:
        if (in->dst.kind == OK_REG16) {
            c->pc = (uint32_t)c->cs << 16 | k0r_get16(c, RP_AX);
        } else {
            c->pc = in->target;
        }
        break;
    case OP_BC: case OP_BNC: case OP_BZ: case OP_BNZ: case OP_BH: case OP_BNH:
        if (condition(c, in->op)) {
            branch(c, in);
        }
        break;
    case OP_BT: case OP_BF: case OP_BTCLR:
        branch_on_bit(c, in);
        break;
    case OP_SKC: case OP_SKNC: case OP_SKZ: case OP_SKNZ: case OP_SKH:
    case OP_SKNH:
        if (condition(c, in->op)) {
            why = skip(c);
        }
        break;

    case OP_SEL:
        set_flag(c, K0R_RBS0, in->bit & 1);
        set_flag(c, K0R_RBS1, in->bit & 2);
        break;
    case OP_EI:
        c->psw |= K0R_IE;
        break;
    case OP_DI:
        c->psw &= ~K0R_IE;
        break;
    case OP_HALT: case OP_STOP:
        c->sleeping = in->op;
        break;
    }
    if (c->flash_data) {
        c->clocks += FLASH_CLOCKS;
        /* BT and BF on a bit in flash take 7 clocks when they branch and 6
         * when not, one less than the sum. */
        if ((in->op == OP_BT || in->op == OP_BF) && c->pc != in->pc + in->len) {
            c->clocks--;
        }
    }
    return why;
}
