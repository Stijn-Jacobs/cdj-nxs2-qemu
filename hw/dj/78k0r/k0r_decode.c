/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 78K0R instruction decoder: bytes to a k0r_insn, after the instruction maps
 * of the instruction manual (tables 5-7 to 5-10), and back to text.
 *
 * The first byte selects the instruction or one of three further maps (0x61,
 * 0x71, 0x31). 0x11 is the ES: prefix, taken here as part of the instruction
 * it extends. In two places the manual's format list (table 5-6) prints
 * another byte than its map: SUB C,A as 61 30, which is SUBC X,A, and
 * MOVW AX,ES:[DE+byte] as 11 A4, which is INC saddr. The map is right.
 */
#include "k0r_priv.h"

typedef struct dec {
    const uint8_t *p;
    unsigned pos;
    int far;                /* has an operand that ES: can extend          */
} dec;

static uint8_t u8(dec *d)
{
    return d->p[d->pos++];
}

static uint16_t u16(dec *d)
{
    uint16_t v = d->p[d->pos] | d->p[d->pos + 1] << 8;

    d->pos += 2;
    return v;
}

static k0r_opnd r8(unsigned n)
{
    return (k0r_opnd){ .kind = OK_REG8, .reg = n };
}

static k0r_opnd r16(unsigned n)
{
    return (k0r_opnd){ .kind = OK_REG16, .reg = n };
}

static k0r_opnd imm(uint32_t v)
{
    return (k0r_opnd){ .kind = OK_IMM, .disp = v };
}

static k0r_opnd fixed(uint32_t addr)
{
    return (k0r_opnd){ .kind = OK_MEM, .base = BR_FIXED, .disp = addr };
}

/* saddr covers 0xFFE20 to 0xFFF1F: the byte is the low half of the address,
 * and values below 0x20 are the first SFRs. */
static k0r_opnd saddr(dec *d)
{
    uint8_t v = u8(d);

    return fixed((v < 0x20 ? 0xFFF00 : 0xFFE00) | v);
}

static k0r_opnd sfr(dec *d)
{
    return fixed(0xFFF00 | u8(d));
}

static k0r_opnd mem(dec *d, unsigned base, uint32_t disp)
{
    d->far |= base != BR_SP;
    return (k0r_opnd){ .kind = OK_MEM, .base = base, .disp = disp };
}

static k0r_opnd addr16(dec *d)
{
    return mem(d, BR_ABS, u16(d));
}

static k0r_opnd based(dec *d, unsigned base)
{
    k0r_opnd m = mem(d, base, u8(d));

    m.byte = 1;
    return m;
}

static k0r_opnd indexed(dec *d, unsigned base)
{
    return mem(d, base, u16(d));
}

static void set(k0r_insn *in, unsigned op, k0r_opnd dst, k0r_opnd src)
{
    in->op = op;
    in->dst = dst;
    in->src = src;
}

static void set1(k0r_insn *in, unsigned op, k0r_opnd dst)
{
    set(in, op, dst, (k0r_opnd){ 0 });
}

static void setw(k0r_insn *in, unsigned op, k0r_opnd dst, k0r_opnd src)
{
    set(in, op, dst, src);
    in->word = 1;
}

/* A branch by displacement counts from the end of the instruction, so this
 * comes last. */
static void rel8(dec *d, k0r_insn *in)
{
    int8_t disp = u8(d);

    in->target = (in->pc + d->pos + disp) & K0R_ADDR_MASK;
}

static void rel16(dec *d, k0r_insn *in)
{
    int16_t disp = u16(d);

    in->target = (in->pc + d->pos + disp) & K0R_ADDR_MASK;
}

static void abs20(dec *d, k0r_insn *in)
{
    uint32_t low = u16(d);

    in->target = low | (u8(d) & 0xF) << 16;
}

/* The memory operands of columns 9 to F of rows 8 to B: MOV and MOVW between
 * memory and A or AX. */
static k0r_opnd column(dec *d, unsigned low)
{
    switch (low) {
    case 0x8: return based(d, BR_SP);
    case 0x9: return mem(d, BR_DE, 0);
    case 0xA: return based(d, BR_DE);
    case 0xB: return mem(d, BR_HL, 0);
    case 0xC: return based(d, BR_HL);
    case 0xD: return saddr(d);
    case 0xE: return sfr(d);
    default:  return addr16(d);
    }
}

/* Columns A to F of rows 0 to 7: the eight 8-bit operations. */
static void alu(dec *d, k0r_insn *in, unsigned op, unsigned low)
{
    switch (low) {
    case 0xA:
        in->dst = saddr(d);
        set(in, op, in->dst, imm(u8(d)));
        in->clocks = op == OP_CMP ? 1 : 2;
        break;
    case 0xB: set(in, op, r8(R_A), saddr(d)); break;
    case 0xC: set(in, op, r8(R_A), imm(u8(d))); break;
    case 0xD: set(in, op, r8(R_A), mem(d, BR_HL, 0)); break;
    case 0xE: set(in, op, r8(R_A), based(d, BR_HL)); break;
    case 0xF: set(in, op, r8(R_A), addr16(d)); break;
    }
}

/* ADDW, SUBW and CMPW: columns 2 to 7 of rows 0, 2 and 4. */
static void aluw(dec *d, k0r_insn *in, unsigned op, unsigned low)
{
    k0r_opnd src;

    switch (low) {
    case 2:  src = addr16(d); break;
    case 4:  src = imm(u16(d)); break;
    case 6:  src = saddr(d); break;
    default: src = r16(low >> 1); break;
    }
    setw(in, op, r16(RP_AX), src);
}

/* word[B], word[C] and word[BC] for A and AX. */
static int indexed_move(dec *d, k0r_insn *in, uint8_t b)
{
    k0r_opnd m;

    switch (b) {
    case 0x18: m = indexed(d, BR_B); set(in, OP_MOV, m, r8(R_A)); break;
    case 0x28: m = indexed(d, BR_C); set(in, OP_MOV, m, r8(R_A)); break;
    case 0x48: m = indexed(d, BR_BC); set(in, OP_MOV, m, r8(R_A)); break;
    case 0x09: m = indexed(d, BR_B); set(in, OP_MOV, r8(R_A), m); break;
    case 0x29: m = indexed(d, BR_C); set(in, OP_MOV, r8(R_A), m); break;
    case 0x49: m = indexed(d, BR_BC); set(in, OP_MOV, r8(R_A), m); break;
    case 0x19: m = indexed(d, BR_B); set(in, OP_MOV, m, imm(u8(d))); break;
    case 0x38: m = indexed(d, BR_C); set(in, OP_MOV, m, imm(u8(d))); break;
    case 0x39: m = indexed(d, BR_BC); set(in, OP_MOV, m, imm(u8(d))); break;
    case 0x58: m = indexed(d, BR_B); setw(in, OP_MOVW, m, r16(RP_AX)); break;
    case 0x68: m = indexed(d, BR_C); setw(in, OP_MOVW, m, r16(RP_AX)); break;
    case 0x78: m = indexed(d, BR_BC); setw(in, OP_MOVW, m, r16(RP_AX)); break;
    case 0x59: m = indexed(d, BR_B); setw(in, OP_MOVW, r16(RP_AX), m); break;
    case 0x69: m = indexed(d, BR_C); setw(in, OP_MOVW, r16(RP_AX), m); break;
    case 0x79: m = indexed(d, BR_BC); setw(in, OP_MOVW, r16(RP_AX), m); break;
    default:   return 0;
    }
    return 1;
}

/* The map behind 0x61. */
static int map2(dec *d, k0r_insn *in)
{
    static const uint8_t skips[4] = { OP_SKC, OP_SKNC, OP_SKZ, OP_SKNZ };
    uint8_t b = u8(d);
    unsigned high = b >> 4, low = b & 15;

    if (high < 8 && low != 9) {
        if (low < 8) {
            set(in, OP_ADD + high, r8(low), r8(R_A));
        } else {
            set(in, OP_ADD + high, r8(R_A), r8(low & 7));
        }
        return 1;
    }
    if (high >= 8 && (low == 0 || low == 2)) {
        set(in, OP_ADD + (high & 7), r8(R_A), mem(d, low ? BR_HL_C : BR_HL_B, 0));
        return 1;
    }
    if (high >= 8 && low >= 4 && low <= 7) {
        in->op = OP_CALLT;
        in->target = 0x80 + (low - 4) * 0x10 + (high - 8) * 2;
        in->clocks = 5;
        return 1;
    }
    if (high == 8 && low >= 0xA) {
        set(in, OP_XCH, r8(R_A), r8(low & 7));
        return 1;
    }
    switch (b) {
    case 0x09: setw(in, OP_ADDW, r16(RP_AX), based(d, BR_HL)); break;
    case 0x29: setw(in, OP_SUBW, r16(RP_AX), based(d, BR_HL)); break;
    case 0x49: setw(in, OP_CMPW, r16(RP_AX), based(d, BR_HL)); break;
    case 0x59: set1(in, OP_INC, based(d, BR_HL)); in->clocks = 2; break;
    case 0x69: set1(in, OP_DEC, based(d, BR_HL)); in->clocks = 2; break;
    case 0x79: setw(in, OP_INCW, based(d, BR_HL), imm(1)); in->clocks = 2; break;
    case 0x89: setw(in, OP_DECW, based(d, BR_HL), imm(1)); in->clocks = 2; break;

    case 0xA8: set(in, OP_XCH, r8(R_A), saddr(d)); in->clocks = 2; break;
    case 0xA9: set(in, OP_XCH, r8(R_A), mem(d, BR_HL_C, 0)); in->clocks = 2; break;
    case 0xAA: set(in, OP_XCH, r8(R_A), addr16(d)); in->clocks = 2; break;
    case 0xAB: set(in, OP_XCH, r8(R_A), sfr(d)); in->clocks = 2; break;
    case 0xAC: set(in, OP_XCH, r8(R_A), mem(d, BR_HL, 0)); in->clocks = 2; break;
    case 0xAD: set(in, OP_XCH, r8(R_A), based(d, BR_HL)); in->clocks = 2; break;
    case 0xAE: set(in, OP_XCH, r8(R_A), mem(d, BR_DE, 0)); in->clocks = 2; break;
    case 0xAF: set(in, OP_XCH, r8(R_A), based(d, BR_DE)); in->clocks = 2; break;
    case 0xB9: set(in, OP_XCH, r8(R_A), mem(d, BR_HL_B, 0)); in->clocks = 2; break;

    case 0xB8: set(in, OP_MOV, fixed(K0R_ADDR_ES), saddr(d)); break;
    case 0xC9: set(in, OP_MOV, r8(R_A), mem(d, BR_HL_B, 0)); break;
    case 0xD9: set(in, OP_MOV, mem(d, BR_HL_B, 0), r8(R_A)); break;
    case 0xE9: set(in, OP_MOV, r8(R_A), mem(d, BR_HL_C, 0)); break;
    case 0xF9: set(in, OP_MOV, mem(d, BR_HL_C, 0), r8(R_A)); break;
    case 0xCE: set(in, OP_MOVS, based(d, BR_HL), r8(R_X)); break;
    case 0xDE: set(in, OP_CMPS, r8(R_X), based(d, BR_HL)); break;

    case 0xC3: in->op = OP_BH; in->clocks = 2; rel8(d, in); break;
    case 0xD3: in->op = OP_BNH; in->clocks = 2; rel8(d, in); break;
    case 0xE3: in->op = OP_SKH; in->hold = 1; break;
    case 0xF3: in->op = OP_SKNH; in->hold = 1; break;
    case 0xC8: case 0xD8: case 0xE8: case 0xF8:
        in->op = skips[high & 3];
        in->hold = 1;
        break;

    case 0xCA: case 0xDA: case 0xEA: case 0xFA:
        set1(in, OP_CALL, r16(high & 3));
        in->clocks = 3;
        break;
    case 0xCB: set1(in, OP_BR, r16(RP_AX)); in->clocks = 3; break;
    case 0xCC: in->op = OP_BRK; in->clocks = 5; break;
    case 0xEC: in->op = OP_RETB; in->clocks = 6; in->hold = 1; break;
    case 0xFC: in->op = OP_RETI; in->clocks = 6; in->hold = 1; break;
    case 0xCD: set1(in, OP_POP, fixed(K0R_ADDR_PSW)); in->clocks = 3; in->hold = 1; break;
    case 0xDD: set1(in, OP_PUSH, fixed(K0R_ADDR_PSW)); break;

    case 0xDB: set(in, OP_ROR, r8(R_A), imm(1)); break;
    case 0xEB: set(in, OP_ROL, r8(R_A), imm(1)); break;
    case 0xFB: set(in, OP_RORC, r8(R_A), imm(1)); break;
    case 0xDC: set(in, OP_ROLC, r8(R_A), imm(1)); break;
    case 0xEE: set(in, OP_ROLWC, r16(RP_AX), imm(1)); break;
    case 0xFE: set(in, OP_ROLWC, r16(RP_BC), imm(1)); break;

    case 0xED: in->op = OP_HALT; in->clocks = 3; break;
    case 0xFD: in->op = OP_STOP; in->clocks = 3; break;
    case 0xCF: case 0xDF: case 0xEF: case 0xFF:
        in->op = OP_SEL;
        in->bit = high & 3;
        break;
    default:
        return 0;
    }
    return 1;
}

/* The map behind 0x71: bit instructions. */
static int map3(dec *d, k0r_insn *in)
{
    static const uint8_t ops[8] = {
        0, OP_MOV1, OP_SET1, OP_CLR1, OP_MOV1, OP_AND1, OP_OR1, OP_XOR1,
    };
    uint8_t b = u8(d);
    unsigned low = b & 7;
    k0r_opnd m;

    in->bit = b >> 4 & 7;
    if (!low) {
        switch (b & 0x88) {
        case 0x00: set1(in, OP_SET1, addr16(d)); in->clocks = 2; return 1;
        case 0x08: set1(in, OP_CLR1, addr16(d)); in->clocks = 2; return 1;
        }
        switch (b) {
        case 0x80: in->op = OP_SET1; return 1;
        case 0x88: in->op = OP_CLR1; return 1;
        case 0xC0: in->op = OP_NOT1; return 1;
        }
        return 0;
    }
    /* Columns 1-7 are saddr and [HL], columns 9-F sfr and A. */
    if (b & 0x80) {
        m = b & 8 ? r8(R_A) : mem(d, BR_HL, 0);
    } else {
        m = b & 8 ? sfr(d) : saddr(d);
    }
    if (low <= 3) {
        set1(in, ops[low], m);
        if (m.kind == OK_MEM) {
            in->clocks = 2;
            if (m.base == BR_FIXED && m.disp == K0R_ADDR_PSW) {
                in->clocks = 4;
                in->hold = 1;
                if (in->bit == 7 && low != 1) {
                    set1(in, low == 2 ? OP_EI : OP_DI, (k0r_opnd){ 0 });
                }
            }
        }
    } else {
        set(in, ops[low], (k0r_opnd){ 0 }, m);
    }
    return 1;
}

/* The map behind 0x31: branches on a bit, and shifts by a count. */
static int map4(dec *d, k0r_insn *in)
{
    static const struct { uint8_t op, word, reg; } shifts[9] = {
        { OP_SHL, 0, R_C }, { OP_SHL, 0, R_B }, { OP_SHL, 0, R_A },
        { OP_SHR, 0, R_A }, { OP_SAR, 0, R_A },
        { OP_SHLW, 1, RP_BC }, { OP_SHLW, 1, RP_AX },
        { OP_SHRW, 1, RP_AX }, { OP_SARW, 1, RP_AX },
    };
    static const uint8_t ops[3] = { OP_BTCLR, OP_BT, OP_BF };
    uint8_t b = u8(d);
    unsigned high = b >> 4, low = b & 15;
    k0r_opnd m;

    if (low >= 7) {
        int word = shifts[low - 7].word;

        if (!high || (!word && high > 7)) {
            return 0;
        }
        in->bit = high;
        set(in, shifts[low - 7].op, word ? r16(shifts[low - 7].reg) : r8(shifts[low - 7].reg),
            imm(high));
        return 1;
    }
    if (low == 6) {
        return 0;
    }
    in->bit = high & 7;
    if (low & 1) {
        m = high & 8 ? mem(d, BR_HL, 0) : r8(R_A);
    } else {
        m = high & 8 ? sfr(d) : saddr(d);
    }
    set1(in, ops[low >> 1], m);
    in->clocks = 3;
    in->hold = in->op == OP_BTCLR && in->dst.kind == OK_MEM &&
               in->dst.base == BR_FIXED && in->dst.disp == K0R_ADDR_PSW;
    rel8(d, in);
    return 1;
}

static int map1(dec *d, k0r_insn *in)
{
    static const uint8_t unary[3] = { OP_CMP0, OP_ONEB, OP_CLRB };
    uint8_t b = u8(d);
    unsigned high = b >> 4, low = b & 15;
    k0r_opnd m;

    if (high < 8 && low >= 0xA) {
        alu(d, in, OP_ADD + high, low);
        return 1;
    }
    if (indexed_move(d, in, b)) {
        return 1;
    }
    switch (high) {
    case 0x0: case 0x2: case 0x4:
        if (low >= 2 && low <= 7) {
            aluw(d, in, high == 0 ? OP_ADDW : high == 2 ? OP_SUBW : OP_CMPW, low);
            return 1;
        }
        break;
    case 0x1:
        if (low >= 2 && low <= 7) {
            if (low & 1) {
                setw(in, OP_MOVW, r16(RP_AX), r16(low >> 1));
            } else {
                setw(in, OP_MOVW, r16(low >> 1), r16(RP_AX));
            }
            return 1;
        }
        break;
    case 0x3:
        if (low <= 7 && !(low & 1)) {
            setw(in, OP_MOVW, r16(low >> 1), imm(u16(d)));
            return 1;
        }
        if (low >= 3 && low <= 7) {
            setw(in, OP_XCHW, r16(RP_AX), r16(low >> 1));
            return 1;
        }
        break;
    case 0x5:
        if (low <= 7) {
            set(in, OP_MOV, r8(low), imm(u8(d)));
            return 1;
        }
        break;
    case 0x6: case 0x7:
        if (low <= 7 && low != R_A) {
            if (high == 6) {
                set(in, OP_MOV, r8(R_A), r8(low));
            } else {
                set(in, OP_MOV, r8(low), r8(R_A));
            }
            return 1;
        }
        break;
    case 0x8: case 0x9:
        if (low <= 7) {
            set1(in, high == 8 ? OP_INC : OP_DEC, r8(low));
            return 1;
        }
        m = column(d, low);
        if (high == 8) {
            set(in, OP_MOV, r8(R_A), m);
        } else {
            set(in, OP_MOV, m, r8(R_A));
        }
        break;
    case 0xA: case 0xB:
        if (low >= 8) {
            m = column(d, low);
            if (high == 0xA) {
                setw(in, OP_MOVW, r16(RP_AX), m);
            } else {
                setw(in, OP_MOVW, m, r16(RP_AX));
            }
            return 1;
        }
        if (low & 1) {
            setw(in, high == 0xA ? OP_INCW : OP_DECW, r16(low >> 1), imm(1));
            return 1;
        }
        in->clocks = 2;
        m = low < 4 ? addr16(d) : saddr(d);
        if (low == 2 || low == 6) {
            setw(in, high == 0xA ? OP_INCW : OP_DECW, m, imm(1));
        } else {
            set1(in, high == 0xA ? OP_INC : OP_DEC, m);
        }
        return 1;
    case 0xC:
        if (low <= 7) {
            setw(in, low & 1 ? OP_PUSH : OP_POP, r16(low >> 1), (k0r_opnd){ 0 });
            return 1;
        }
        break;
    case 0xD: case 0xE: case 0xF:
        if (low <= 3) {
            set1(in, unary[high - 0xD], r8(low));
            return 1;
        }
        if (low == 4) {
            set1(in, unary[high - 0xD], saddr(d));
            return 1;
        }
        if (low == 5) {
            set1(in, unary[high - 0xD], addr16(d));
            return 1;
        }
        if (low >= 8 && low <= 0xB) {
            static const uint8_t byte_reg[3] = { R_X, R_B, R_C };

            m = low & 1 ? addr16(d) : saddr(d);
            if (low < 0xA) {
                set(in, OP_MOV, r8(byte_reg[high - 0xD]), m);
            } else {
                setw(in, OP_MOVW, r16(high - 0xD + RP_BC), m);
            }
            return 1;
        }
        break;
    }
    if (high == 8 || high == 9) {
        if (high == 9 && low == 0xE && in->dst.disp == K0R_ADDR_PSW) {
            in->clocks = 3;
            in->hold = 1;
        }
        return 1;
    }

    switch (b) {
    case 0x00: in->op = OP_NOP; break;
    case 0x01: setw(in, OP_ADDW, r16(RP_AX), r16(RP_AX)); break;
    case 0x08: set(in, OP_XCH, r8(R_A), r8(R_X)); break;
    case 0x10: setw(in, OP_ADDW, fixed(K0R_ADDR_SPL), imm(u8(d))); break;
    case 0x20: setw(in, OP_SUBW, fixed(K0R_ADDR_SPL), imm(u8(d))); break;
    case 0x31: return map4(d, in);
    case 0x40: m = addr16(d); set(in, OP_CMP, m, imm(u8(d))); break;
    case 0x41: set(in, OP_MOV, fixed(K0R_ADDR_ES), imm(u8(d))); break;
    case 0x61: return map2(d, in);
    case 0x71: return map3(d, in);

    case 0xC8: m = based(d, BR_SP); set(in, OP_MOV, m, imm(u8(d))); break;
    case 0xC9: m = saddr(d); setw(in, OP_MOVW, m, imm(u16(d))); break;
    case 0xCA: m = based(d, BR_DE); set(in, OP_MOV, m, imm(u8(d))); break;
    case 0xCB: m = sfr(d); setw(in, OP_MOVW, m, imm(u16(d))); break;
    case 0xCC: m = based(d, BR_HL); set(in, OP_MOV, m, imm(u8(d))); break;
    case 0xCD: m = saddr(d); set(in, OP_MOV, m, imm(u8(d))); break;
    case 0xCE:
        m = sfr(d);
        set(in, OP_MOV, m, imm(u8(d)));
        if (m.disp == K0R_ADDR_PSW) {
            in->clocks = 3;
            in->hold = 1;
        }
        break;
    case 0xCF: m = addr16(d); set(in, OP_MOV, m, imm(u8(d))); break;

    case 0xD6: set1(in, OP_MULU, r8(R_X)); break;
    case 0xD7: in->op = OP_RET; in->clocks = 6; break;
    case 0xE6: case 0xE7: setw(in, OP_ONEW, r16(low & 1), (k0r_opnd){ 0 }); break;
    case 0xF6: case 0xF7: setw(in, OP_CLRW, r16(low & 1), (k0r_opnd){ 0 }); break;

    case 0xDC: in->op = OP_BC; in->clocks = 2; rel8(d, in); break;
    case 0xDD: in->op = OP_BZ; in->clocks = 2; rel8(d, in); break;
    case 0xDE: in->op = OP_BNC; in->clocks = 2; rel8(d, in); break;
    case 0xDF: in->op = OP_BNZ; in->clocks = 2; rel8(d, in); break;
    case 0xEC: in->op = OP_BR; in->clocks = 3; abs20(d, in); break;
    case 0xED: in->op = OP_BR; in->clocks = 3; in->target = u16(d); break;
    case 0xEE: in->op = OP_BR; in->clocks = 3; rel16(d, in); break;
    case 0xEF: in->op = OP_BR; in->clocks = 3; rel8(d, in); break;
    case 0xFC: in->op = OP_CALL; in->clocks = 3; abs20(d, in); break;
    case 0xFD: in->op = OP_CALL; in->clocks = 3; in->target = u16(d); break;
    case 0xFE: in->op = OP_CALL; in->clocks = 3; rel16(d, in); break;
    default:
        return 0;
    }
    return 1;
}

unsigned k0r_decode(const uint8_t *p, uint32_t pc, k0r_insn *in)
{
    dec d = { .p = p };

    memset(in, 0, sizeof(*in));
    in->pc = pc;
    in->clocks = 1;
    if (p[0] == 0x11) {
        in->es = 1;
        d.pos = 1;
    }
    /* The prefix goes with the operands the manual lists it for only. */
    if (!map1(&d, in) || (in->es && !d.far)) {
        return 0;
    }
    in->clocks += in->es;
    in->len = d.pos;
    return in->len;
}

static const char *const op_name[OP_COUNT] = {
    [OP_ADD] = "ADD", [OP_ADDC] = "ADDC", [OP_SUB] = "SUB", [OP_SUBC] = "SUBC",
    [OP_CMP] = "CMP", [OP_AND] = "AND", [OP_OR] = "OR", [OP_XOR] = "XOR",
    [OP_MOV] = "MOV", [OP_XCH] = "XCH", [OP_ONEB] = "ONEB", [OP_CLRB] = "CLRB",
    [OP_MOVS] = "MOVS", [OP_CMP0] = "CMP0", [OP_CMPS] = "CMPS",
    [OP_MOVW] = "MOVW", [OP_XCHW] = "XCHW", [OP_ONEW] = "ONEW",
    [OP_CLRW] = "CLRW", [OP_ADDW] = "ADDW", [OP_SUBW] = "SUBW",
    [OP_CMPW] = "CMPW", [OP_MULU] = "MULU", [OP_INC] = "INC", [OP_DEC] = "DEC",
    [OP_INCW] = "INCW", [OP_DECW] = "DECW", [OP_SHR] = "SHR",
    [OP_SHRW] = "SHRW", [OP_SHL] = "SHL", [OP_SHLW] = "SHLW", [OP_SAR] = "SAR",
    [OP_SARW] = "SARW", [OP_ROR] = "ROR", [OP_ROL] = "ROL", [OP_RORC] = "RORC",
    [OP_ROLC] = "ROLC", [OP_ROLWC] = "ROLWC", [OP_MOV1] = "MOV1",
    [OP_AND1] = "AND1", [OP_OR1] = "OR1", [OP_XOR1] = "XOR1",
    [OP_SET1] = "SET1", [OP_CLR1] = "CLR1", [OP_NOT1] = "NOT1",
    [OP_CALL] = "CALL", [OP_CALLT] = "CALLT", [OP_BRK] = "BRK",
    [OP_RET] = "RET", [OP_RETI] = "RETI", [OP_RETB] = "RETB",
    [OP_PUSH] = "PUSH", [OP_POP] = "POP", [OP_BR] = "BR", [OP_BC] = "BC",
    [OP_BNC] = "BNC", [OP_BZ] = "BZ", [OP_BNZ] = "BNZ", [OP_BH] = "BH",
    [OP_BNH] = "BNH", [OP_BT] = "BT", [OP_BF] = "BF", [OP_BTCLR] = "BTCLR",
    [OP_SKC] = "SKC", [OP_SKNC] = "SKNC", [OP_SKZ] = "SKZ",
    [OP_SKNZ] = "SKNZ", [OP_SKH] = "SKH", [OP_SKNH] = "SKNH",
    [OP_SEL] = "SEL", [OP_NOP] = "NOP", [OP_EI] = "EI", [OP_DI] = "DI",
    [OP_HALT] = "HALT", [OP_STOP] = "STOP",
};

static int is_bit_op(unsigned op)
{
    return (op >= OP_MOV1 && op <= OP_NOT1) || (op >= OP_BT && op <= OP_BTCLR);
}

static const char *cpu_register(uint32_t addr)
{
    switch (addr) {
    case K0R_ADDR_SPL: return "SP";
    case K0R_ADDR_PSW: return "PSW";
    case K0R_ADDR_CS:  return "CS";
    case K0R_ADDR_ES:  return "ES";
    }
    return NULL;
}

static void format_operand(const k0r_insn *in, const k0r_opnd *o, char *s,
                           size_t size, k0r_symbol sym)
{
    static const char r8_name[] = "XACBEDLH";
    static const char *const r16_name[4] = { "AX", "BC", "DE", "HL" };
    static const char *const base_name[] = {
        [BR_DE] = "DE", [BR_HL] = "HL", [BR_SP] = "SP", [BR_B] = "B",
        [BR_C] = "C", [BR_BC] = "BC", [BR_HL_B] = "HL+B", [BR_HL_C] = "HL+C",
    };
    const char *es = in->es ? "ES:" : "", *name = NULL;
    uint32_t addr = o->base == BR_ABS ? K0R_DATA_BANK | o->disp : o->disp;

    switch (o->kind) {
    case OK_NONE:
        snprintf(s, size, "CY");
        return;
    case OK_REG8:
        snprintf(s, size, "%c", r8_name[o->reg]);
        return;
    case OK_REG16:
        snprintf(s, size, "%s", r16_name[o->reg]);
        return;
    case OK_IMM:
        snprintf(s, size, in->op >= OP_SHR && in->op <= OP_ROLWC ? "%u" : "#0x%X", o->disp);
        return;
    }
    switch (o->base) {
    case BR_FIXED: case BR_ABS:
        if (!in->es) {
            name = cpu_register(addr);
            name = name || !sym ? name : sym(addr);
        }
        if (name) {
            snprintf(s, size, "%s", name);
        } else if (o->base == BR_FIXED) {
            snprintf(s, size, "0x%05X", o->disp);
        } else {
            snprintf(s, size, "%s!0x%04X", es, o->disp);
        }
        return;
    case BR_B: case BR_C: case BR_BC:
        snprintf(s, size, "%s0x%04X[%s]", es, o->disp, base_name[o->base]);
        return;
    }
    if (o->byte) {
        snprintf(s, size, "%s[%s+0x%X]", es, base_name[o->base], o->disp);
    } else {
        snprintf(s, size, "%s[%s]", es, base_name[o->base]);
    }
}

void k0r_format(const k0r_insn *in, char *text, size_t size, k0r_symbol sym)
{
    char dst[48] = "", src[48] = "", bit[4] = "";
    int two = in->src.kind != OK_NONE;

    if (in->dst.kind != OK_NONE) {
        format_operand(in, &in->dst, dst, sizeof(dst), sym);
    }
    if (two) {
        format_operand(in, &in->src, src, sizeof(src), sym);
    }
    if (is_bit_op(in->op)) {
        snprintf(bit, sizeof(bit), ".%u", in->bit & 7);
        if (in->op >= OP_BT) {
            snprintf(text, size, "%s %s%s, $0x%05X", op_name[in->op], dst, bit, in->target);
        } else if (two) {
            snprintf(text, size, "%s CY, %s%s", op_name[in->op], src, bit);
        } else if (in->dst.kind == OK_NONE) {
            snprintf(text, size, "%s CY", op_name[in->op]);
        } else {
            snprintf(text, size, "%s %s%s%s", op_name[in->op], dst, bit,
                     in->op == OP_MOV1 ? ", CY" : "");
        }
        return;
    }
    switch (in->op) {
    case OP_INCW: case OP_DECW:
        two = 0;
        break;
    case OP_CALLT:
        snprintf(text, size, "CALLT [0x%04X]", in->target);
        return;
    case OP_SEL:
        snprintf(text, size, "SEL RB%u", in->bit);
        return;
    case OP_CALL: case OP_BR: case OP_BC: case OP_BNC: case OP_BZ: case OP_BNZ:
    case OP_BH: case OP_BNH:
        if (in->dst.kind == OK_NONE) {
            snprintf(text, size, "%s 0x%05X", op_name[in->op], in->target);
            return;
        }
        break;
    }
    snprintf(text, size, "%s%s%s%s%s", op_name[in->op], *dst ? " " : "", dst,
             two ? ", " : "", two ? src : "");
}

static k0r_flow flow_of(const k0r_insn *in)
{
    int reg = in->dst.kind != OK_NONE;

    switch (in->op) {
    case OP_CALL:  return reg ? K0R_FLOW_CALL_REG : K0R_FLOW_CALL;
    case OP_BR:    return reg ? K0R_FLOW_JUMP_REG : K0R_FLOW_JUMP;
    case OP_CALLT: return K0R_FLOW_CALL_TABLE;
    case OP_RET: case OP_RETI: case OP_RETB:
        return K0R_FLOW_RETURN;
    }
    if (in->op >= OP_BC && in->op <= OP_BTCLR) {
        return K0R_FLOW_BRANCH;
    }
    if (in->op >= OP_SKC && in->op <= OP_SKNH) {
        return K0R_FLOW_SKIP;
    }
    return K0R_FLOW_NEXT;
}

/* Whether the instruction reads its first operand, and whether it writes it. */
static void dst_use(const k0r_insn *in, k0r_ref *r)
{
    r->reads = r->writes = 1;
    switch (in->op) {
    case OP_MOV: case OP_MOVW: case OP_ONEB: case OP_CLRB: case OP_MOVS:
    case OP_POP:
        r->reads = 0;
        break;
    case OP_CMP: case OP_CMP0: case OP_CMPS: case OP_BT: case OP_BF:
    case OP_PUSH:
        r->writes = 0;
        break;
    }
}

static void add_ref(const k0r_insn *in, const k0r_opnd *o, k0r_info *info, int dst)
{
    k0r_ref *r;

    if (o->kind != OK_MEM || (o->base != BR_FIXED && o->base != BR_ABS)) {
        return;
    }
    r = &info->ref[info->nref++];
    r->addr = o->base == BR_ABS && !in->es ? K0R_DATA_BANK | o->disp : o->disp;
    r->es = in->es;
    r->size = in->word ? 2 : 1;
    if (dst) {
        dst_use(in, r);
    } else {
        r->reads = 1;
        r->writes = in->op == OP_XCH;
    }
}

unsigned k0r_disas(const uint8_t *bytes, uint32_t pc, char *text, size_t size,
                   k0r_info *info, k0r_symbol sym)
{
    k0r_insn in;

    if (!k0r_decode(bytes, pc, &in)) {
        return 0;
    }
    if (text) {
        k0r_format(&in, text, size, sym);
    }
    if (info) {
        memset(info, 0, sizeof(*info));
        info->flow = flow_of(&in);
        info->target = in.target;
        add_ref(&in, &in.dst, info, 1);
        add_ref(&in, &in.src, info, 0);
    }
    return in.len;
}
