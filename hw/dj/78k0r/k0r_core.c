/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * 78K0R core: registers, memory map, the interrupt sequence and the step
 * loop. Instruction semantics are in k0r_exec.c. Clocks are those of the
 * manual's operation list; the ones a register written just before costs as an
 * address (manual, 7.2.5) are not counted.
 */
#include "k0r_priv.h"
#include <stdlib.h>

#define PAGE_MASK ((1u << K0R_PAGE_BITS) - 1)

/* From the end of the interrupted instruction to the first one of the handler
 * (hardware manual U18432, figure 17-8). */
#define IRQ_CLOCKS 6

k0r_core *k0r_new(const k0r_bus *bus)
{
    k0r_core *c = calloc(1, sizeof(*c));

    c->bus = *bus;
    c->irq_vec = -1;
    return c;
}

void k0r_free(k0r_core *c)
{
    free(c);
}

void k0r_map_ram(k0r_core *c, uint32_t base, uint32_t size, uint8_t *host)
{
    for (uint32_t off = 0; off < size; off += 1u << K0R_PAGE_BITS) {
        uint32_t page = (base + off) >> K0R_PAGE_BITS;

        c->rd[page] = host + off;
        c->wr[page] = host + off;
        if (page == K0R_GPR_BASE >> K0R_PAGE_BITS) {
            c->gpr = host + off + (K0R_GPR_BASE & PAGE_MASK);
        }
    }
}

void k0r_map_rom(k0r_core *c, uint32_t base, uint32_t size,
                 const uint8_t *host)
{
    for (uint32_t off = 0; off < size; off += 1u << K0R_PAGE_BITS) {
        c->rd[(base + off) >> K0R_PAGE_BITS] = host + off;
        c->wr[(base + off) >> K0R_PAGE_BITS] = NULL;
    }
}

/* SP, PSW, CS and ES at their fixed addresses: 1 when addr is one. */
static int cpu_register_read(k0r_core *c, uint32_t addr, uint32_t *val)
{
    switch (addr) {
    case K0R_ADDR_SPL: *val = c->sp & 0xFF; return 1;
    case K0R_ADDR_SPH: *val = c->sp >> 8; return 1;
    case K0R_ADDR_PSW: *val = c->psw; return 1;
    case K0R_ADDR_CS:  *val = c->cs; return 1;
    case K0R_ADDR_ES:  *val = c->es; return 1;
    }
    return 0;
}

static int cpu_register_write(k0r_core *c, uint32_t addr, uint8_t val)
{
    switch (addr) {
    case K0R_ADDR_SPL: c->sp = (c->sp & 0xFF00) | (val & 0xFE); return 1;
    case K0R_ADDR_SPH: c->sp = (c->sp & 0x00FF) | val << 8; return 1;
    case K0R_ADDR_PSW: c->psw = val; return 1;
    case K0R_ADDR_CS:  c->cs = val & 0xF; return 1;
    case K0R_ADDR_ES:  c->es = val & 0xF; return 1;
    }
    return 0;
}

uint32_t k0r_read(k0r_core *c, uint32_t addr, unsigned size)
{
    const uint8_t *p;
    uint32_t val, high;

    addr &= size == 2 ? K0R_ADDR_MASK & ~1u : K0R_ADDR_MASK;
    p = c->rd[addr >> K0R_PAGE_BITS];
    if (p) {
        c->flash_data |= !c->wr[addr >> K0R_PAGE_BITS];
        p += addr & PAGE_MASK;
        return size == 1 ? p[0] : p[0] | p[1] << 8;
    }
    if (cpu_register_read(c, addr, &val)) {
        if (size == 2 && cpu_register_read(c, addr + 1, &high)) {
            val |= high << 8;
        }
        return val;
    }
    return c->bus.read(c->bus.opaque, addr, size) & (size == 1 ? 0xFF : 0xFFFF);
}

void k0r_write(k0r_core *c, uint32_t addr, uint32_t val, unsigned size)
{
    uint8_t *p;

    addr &= size == 2 ? K0R_ADDR_MASK & ~1u : K0R_ADDR_MASK;
    val &= size == 1 ? 0xFF : 0xFFFF;
    p = c->wr[addr >> K0R_PAGE_BITS];
    if (p) {
        p += addr & PAGE_MASK;
        p[0] = val;
        if (size == 2) {
            p[1] = val >> 8;
        }
        return;
    }
    if (cpu_register_write(c, addr, val)) {
        if (size == 2) {
            cpu_register_write(c, addr + 1, val >> 8);
        }
        return;
    }
    c->bus.write(c->bus.opaque, addr, val, size);
}

void k0r_push16(k0r_core *c, uint16_t val)
{
    c->sp -= 2;
    k0r_write(c, K0R_DATA_BANK | c->sp, val, 2);
}

uint16_t k0r_pop16(k0r_core *c)
{
    uint16_t val = k0r_read(c, K0R_DATA_BANK | c->sp, 2);

    c->sp += 2;
    return val;
}

/* The 4-byte frame: PC, then PSW in the byte above PC's top four bits. */
void k0r_interrupt(k0r_core *c, uint32_t vec, uint32_t ret_pc)
{
    k0r_push16(c, c->psw << 8 | (ret_pc >> 16 & 0xF));
    k0r_push16(c, ret_pc);
    c->psw &= ~K0R_IE;
    c->pc = k0r_read(c, vec, 2);
    c->flash_data = 0;
}

void k0r_reset(k0r_core *c)
{
    memset(c->gpr, 0, 32);
    c->sp = 0;
    c->psw = K0R_ISP1 | K0R_ISP0;
    c->es = 0xF;
    c->cs = 0;
    c->irq_vec = -1;
    c->hold = 0;
    c->sleeping = 0;
    c->pc = k0r_read(c, 0, 2);
}

void k0r_set_irq(k0r_core *c, int vec, unsigned level)
{
    c->irq_vec = vec;
    c->irq_level = level;
}

void k0r_hold_irq(k0r_core *c)
{
    c->hold = 1;
}

static int irq_acceptable(const k0r_core *c)
{
    return c->irq_vec >= 0 && !c->hold && (c->psw & K0R_IE) &&
           c->irq_level <= (unsigned)(c->psw >> 1 & 3);
}

/* While a request of level n is served ISP is n - 1 (0 for level 0), so only
 * higher ones get through once the handler sets IE. */
static void take_irq(k0r_core *c)
{
    int vec = c->irq_vec;
    unsigned isp = c->irq_level ? c->irq_level - 1 : 0;

    c->irq_vec = -1;
    k0r_interrupt(c, vec, c->pc);
    c->psw = (c->psw & ~(K0R_ISP1 | K0R_ISP0)) | isp << 1;
    c->clocks += IRQ_CLOCKS;
    if (c->bus.ack) {
        c->bus.ack(c->bus.opaque, vec);
    }
}

/* Program runs from flash, RAM and the external area. The mirror and the
 * SFRs hold none. */
k0r_stop k0r_fetch(k0r_core *c, uint32_t pc, k0r_insn *in)
{
    uint8_t bytes[K0R_MAX_INSN] = { 0 };
    unsigned n;

    for (n = 0; n < K0R_MAX_INSN; n++) {
        uint32_t addr = (pc + n) & K0R_ADDR_MASK, page = addr >> K0R_PAGE_BITS;

        if (!c->rd[page] || (addr >= K0R_DATA_BANK && !c->wr[page])) {
            break;
        }
        bytes[n] = c->rd[page][addr & PAGE_MASK];
    }
    c->trap_pc = pc;
    if (!n || k0r_decode(bytes, pc, in) > n) {
        return K0R_STOP_FETCH;
    }
    if (!in->len) {
        return K0R_STOP_UNDEF;
    }
    return K0R_STOP_BUDGET;
}

static void trace_insn(k0r_core *c, const k0r_insn *in)
{
    char text[96];

    if (c->clocks < c->trace_from || c->clocks >= c->trace_to) {
        return;
    }
    k0r_format(in, text, sizeof(text), c->trace_sym);
    fprintf(c->trace, "%05x %-32s ax=%04x bc=%04x de=%04x hl=%04x sp=%04x psw=%02x es=%x\n",
            in->pc, text, k0r_get16(c, RP_AX), k0r_get16(c, RP_BC), k0r_get16(c, RP_DE),
            k0r_get16(c, RP_HL), c->sp, c->psw, c->es);
}

k0r_stop k0r_step(k0r_core *c, uint64_t budget, uint64_t *executed)
{
    uint64_t n = 0;
    k0r_stop why = K0R_STOP_BUDGET;

    c->yield = 0;
    while (n < budget && !c->yield &&
           (!c->deadline || c->clocks < c->deadline)) {
        k0r_insn in;

        if (c->sleeping) {
            if (c->irq_vec < 0) {
                why = c->sleeping == OP_STOP ? K0R_STOP_STOP : K0R_STOP_HALT;
                break;
            }
            c->sleeping = 0;
        }
        if (irq_acceptable(c)) {
            take_irq(c);
        }
        if (c->brk && c->pc == c->brk && !c->brk_skip) {
            c->brk_skip = 1;
            why = K0R_STOP_BREAK;
            break;
        }
        c->brk_skip = 0;
        why = k0r_fetch(c, c->pc, &in);
        if (why) {
            break;
        }
        if (c->trace) {
            trace_insn(c, &in);
        }
        c->insn_pc = in.pc;
        why = k0r_exec(c, &in);
        if (why) {
            break;
        }
        n++;
    }
    if (executed) {
        *executed = n;
    }
    return why;
}

void k0r_yield(k0r_core *c)
{
    c->yield = 1;
}

void k0r_set_deadline(k0r_core *c, uint64_t clocks)
{
    c->deadline = clocks;
}

uint64_t k0r_clocks(const k0r_core *c)
{
    return c->clocks;
}

void k0r_skip_clocks(k0r_core *c, uint64_t n)
{
    c->clocks += n;
}

uint32_t k0r_get_reg(const k0r_core *c, unsigned reg)
{
    switch (reg) {
    case K0R_AX: case K0R_BC: case K0R_DE: case K0R_HL:
        return k0r_get16((k0r_core *)c, reg - K0R_AX);
    case K0R_SP:  return c->sp;
    case K0R_PSW: return c->psw;
    case K0R_ES:  return c->es;
    case K0R_CS:  return c->cs;
    case K0R_PC:  return c->pc;
    }
    return 0;
}

void k0r_set_reg(k0r_core *c, unsigned reg, uint32_t val)
{
    switch (reg) {
    case K0R_AX: case K0R_BC: case K0R_DE: case K0R_HL:
        k0r_set16(c, reg - K0R_AX, val);
        break;
    case K0R_SP:  c->sp = val & 0xFFFE; break;
    case K0R_PSW: c->psw = val; break;
    case K0R_ES:  c->es = val & 0xF; break;
    case K0R_CS:  c->cs = val & 0xF; break;
    case K0R_PC:  c->pc = val & K0R_ADDR_MASK; break;
    }
}

uint32_t k0r_trap_pc(const k0r_core *c)
{
    return c->trap_pc;
}

uint32_t k0r_insn_pc(const k0r_core *c)
{
    return c->insn_pc;
}

void k0r_set_trace(k0r_core *c, FILE *f, uint64_t from, uint64_t to,
                   k0r_symbol sym)
{
    c->trace = f;
    c->trace_from = from;
    c->trace_to = to;
    c->trace_sym = sym;
}

void k0r_set_break(k0r_core *c, uint32_t pc)
{
    c->brk = pc;
    c->brk_skip = 0;
}
