/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Minimal x86_64 basic-block JIT for DSP56371 (SysV AMD64 ABI).
 *
 * dsp56300_core.h includes this with DSP_JIT_TYPES_ONLY for DspJitState, and
 * dsp56300_core.c includes it whole, after the interpreter, on x86-64 hosts
 * (DSP_JIT_X64). The generated code is SysV on Windows too: the entry and the
 * C helpers it calls are declared DSP_JIT_ABI, so the compiler converts at
 * the border (argument registers, and rdi, rsi and xmm6-15, which Win64
 * callers expect back).
 *
 * A block is up to DSP_JIT_BLOCK_MAX straight-line instructions compiled to
 * host code, plus one branch; whatever it does not compile (REP, the idle
 * loop, I/O space, instructions it has no emitter for) runs on the
 * interpreter, dsp_exec_c(). The block table follows P-RAM: a write there
 * marks the JIT stale (dsp_jit_invalidate) and every block is dropped before
 * the next one runs. CDJ_DSP_NOJIT=1 keeps the interpreter alone.
 */
#ifdef DSP_JIT_TYPES_ONLY
#ifndef DSP56300_JIT_TYPES_H
#define DSP56300_JIT_TYPES_H

#define DSP_JIT_BUF_SIZE   (2048u * 1024u)
#define DSP_JIT_BLOCK_MAX  16u

#define DSP_JIT_ABI __attribute__((sysv_abi))

typedef int (DSP_JIT_ABI *DspJitEnterFn)(Dsp56300 *d, int32_t budget,
                                         uint32_t loop_trig, int32_t stop_sp,
                                         void *entry);

typedef struct {
    uint8_t *code;
    size_t cap;
    size_t used;
    size_t preamble_used;
    void *blocks[DSP_PRAM_SIZE];
    DspJitEnterFn enter;
    uint8_t *exit_done;     /* rc = 1: normal return (budget=0 / yield / stop) */
    uint8_t *exit_slow;     /* rc = 3: step_one / loop_trig / idle_pc */
    uint8_t *exit_halt;     /* rc = 0: JMP24 DSP_BOOT_ROM halt */
    uint8_t *stub_compile;  /* rc = 2: uncompiled target block */
    uint8_t *sub_ccr56;     /* rcx=acc56, edx=pre_cvl -> updates sr */
    uint8_t *sub_ccr_logic; /* edx=a1 (24-bit) -> updates sr (V,Z,N) */
    uint8_t *sub_agu_mod;   /* edi=r, esi=m, edx=delta -> eax=new_r */
    uint8_t *sub_read_acc;  /* rsi=acc -> eax=limited24 */
    int32_t rem_budget;
    uint32_t cur_loop_trig;
    uint32_t tmp_ea;
    uint32_t tmp_vx;
    uint32_t tmp_vy;
    uint32_t tmp_ax;
    uint32_t tmp_ay;
    uint32_t tmp_sr;
    bool enabled;
    bool init_done;
    bool stale;             /* P-RAM written since the blocks were compiled */
} DspJitState;

#endif /* DSP56300_JIT_TYPES_H */
#else /* !DSP_JIT_TYPES_ONLY */
#ifndef DSP56300_JIT_X64_H
#define DSP56300_JIT_X64_H

#ifdef _WIN32
#include <windows.h>
#else
#include <sys/mman.h>
#endif

/* Host GPR assignments (SysV AMD64) */
enum {
    JR_RAX = 0, JR_RCX = 1, JR_RDX = 2, JR_RBX = 3,
    JR_RSP = 4, JR_RBP = 5, JR_RSI = 6, JR_RDI = 7,
    JR_R8  = 8, JR_R9  = 9, JR_R10 = 10, JR_R11 = 11,
    JR_R12 = 12, JR_R13 = 13, JR_R14 = 14, JR_R15 = 15,
};

/* Condition codes (x86 Jcc/SETcc encoding low 4 bits) */
enum {
    JCC_O  = 0x0, JCC_NO = 0x1, JCC_B  = 0x2, JCC_AE = 0x3,
    JCC_E  = 0x4, JCC_NE = 0x5, JCC_BE = 0x6, JCC_A  = 0x7,
    JCC_S  = 0x8, JCC_NS = 0x9, JCC_P  = 0xA, JCC_NP = 0xB,
    JCC_L  = 0xC, JCC_GE = 0xD, JCC_LE = 0xE, JCC_G  = 0xF,
};

/* Pinned state registers inside JIT:
 *   rbx  = Dsp56300 *d
 *   r12d = int32_t budget
 *   r13d = uint32_t loop_trig
 *   r14  = d->jit.blocks (void **)
 *   r15d = int32_t stop_sp
 */
#define JIT_D_REG      JR_RBX
#define JIT_BUDGET_REG JR_R12
#define JIT_LTRIG_REG  JR_R13
#define JIT_TBL_REG    JR_R14
#define JIT_STOPSP_REG JR_R15

typedef struct {
    uint8_t *cur;
    uint8_t *end;
    bool overflow;
} JitEmit;

static inline void je_u8(JitEmit *e, uint8_t v)
{
    if (__builtin_expect(e->cur < e->end, 1)) {
        *e->cur++ = v;
    } else {
        e->overflow = true;
    }
}

static inline void je_u32(JitEmit *e, uint32_t v)
{
    if (__builtin_expect(e->cur + 4 <= e->end, 1)) {
        memcpy(e->cur, &v, 4);
        e->cur += 4;
    } else {
        e->overflow = true;
    }
}

static inline void je_u64(JitEmit *e, uint64_t v)
{
    if (__builtin_expect(e->cur + 8 <= e->end, 1)) {
        memcpy(e->cur, &v, 8);
        e->cur += 8;
    } else {
        e->overflow = true;
    }
}

static inline void je_rex(JitEmit *e, bool w, unsigned r, unsigned x, unsigned b)
{
    uint8_t v = 0x40u | (w ? 8u : 0u) | ((r & 8u) ? 4u : 0u) |
                ((x & 8u) ? 2u : 0u) | ((b & 8u) ? 1u : 0u);
    if (v != 0x40u) {
        je_u8(e, v);
    }
}

static inline void je_modrm(JitEmit *e, unsigned mod, unsigned reg, unsigned rm)
{
    je_u8(e, (uint8_t)(((mod & 3u) << 6) | ((reg & 7u) << 3) | (rm & 7u)));
}

static inline void je_sib(JitEmit *e, unsigned scale, unsigned idx, unsigned base)
{
    je_u8(e, (uint8_t)(((scale & 3u) << 6) | ((idx & 7u) << 3) | (base & 7u)));
}

/* [rbx + disp32] or [rN + disp32] memory operand */
static inline void je_mem_disp(JitEmit *e, bool w, uint8_t op, unsigned reg,
                               unsigned base, int32_t disp)
{
    je_rex(e, w, reg, 0, base);
    je_u8(e, op);
    if (disp == 0 && (base & 7u) != 5u && (base & 7u) != 4u) {
        je_modrm(e, 0, reg, base);
    } else if (disp >= -128 && disp <= 127 && (base & 7u) != 4u) {
        je_modrm(e, 1, reg, base);
        je_u8(e, (uint8_t)(int8_t)disp);
    } else {
        je_modrm(e, 2, reg, base);
        if ((base & 7u) == 4u) {
            je_sib(e, 0, 4, base);
        }
        je_u32(e, (uint32_t)disp);
    }
}

static inline void je_mem_disp2(JitEmit *e, bool w, uint8_t op1, uint8_t op2,
                                unsigned reg, unsigned base, int32_t disp)
{
    je_rex(e, w, reg, 0, base);
    je_u8(e, op1);
    je_u8(e, op2);
    if (disp >= -128 && disp <= 127 && (base & 7u) != 4u) {
        je_modrm(e, 1, reg, base);
        je_u8(e, (uint8_t)(int8_t)disp);
    } else {
        je_modrm(e, 2, reg, base);
        if ((base & 7u) == 4u) {
            je_sib(e, 0, 4, base);
        }
        je_u32(e, (uint32_t)disp);
    }
}

/* [rbx + idx * 4 + disp32] (or scale 8) memory operand; idx != RSP/R12 */
static inline void je_mem_sib4(JitEmit *e, bool w, uint8_t op, unsigned reg,
                               unsigned base, unsigned idx, unsigned scale_log2,
                               int32_t disp)
{
    je_rex(e, w, reg, idx, base);
    je_u8(e, op);
    je_modrm(e, 2, reg, 4);
    je_sib(e, scale_log2, idx, base);
    je_u32(e, (uint32_t)disp);
}

static inline void je_rr(JitEmit *e, bool w, uint8_t op, unsigned reg, unsigned rm)
{
    je_rex(e, w, reg, 0, rm);
    je_u8(e, op);
    je_modrm(e, 3, reg, rm);
}

static inline void je_mov_rr(JitEmit *e, bool w, unsigned dst, unsigned src)
{
    je_rr(e, w, 0x89u, src, dst);
}

static inline void je_mov32_ri(JitEmit *e, unsigned dst, uint32_t imm)
{
    je_rex(e, false, 0, 0, dst);
    je_u8(e, (uint8_t)(0xB8u + (dst & 7u)));
    je_u32(e, imm);
}

static inline void je_mov64_ri(JitEmit *e, unsigned dst, uint64_t imm)
{
    je_rex(e, true, 0, 0, dst);
    je_u8(e, (uint8_t)(0xB8u + (dst & 7u)));
    je_u64(e, imm);
}

static inline void je_load32(JitEmit *e, unsigned dst, unsigned base, int32_t disp)
{
    je_mem_disp(e, false, 0x8Bu, dst, base, disp);
}

static inline void je_load64(JitEmit *e, unsigned dst, unsigned base, int32_t disp)
{
    je_mem_disp(e, true, 0x8Bu, dst, base, disp);
}

static inline void je_store32(JitEmit *e, unsigned base, int32_t disp, unsigned src)
{
    je_mem_disp(e, false, 0x89u, src, base, disp);
}

static inline void je_store64(JitEmit *e, unsigned base, int32_t disp, unsigned src)
{
    je_mem_disp(e, true, 0x89u, src, base, disp);
}

static inline void je_load8_z(JitEmit *e, unsigned dst, unsigned base, int32_t disp)
{
    je_mem_disp2(e, false, 0x0Fu, 0xB6u, dst, base, disp);
}

static inline void je_alu32_ri(JitEmit *e, unsigned op_ext, unsigned dst, int32_t imm)
{
    je_rex(e, false, 0, 0, dst);
    if (imm >= -128 && imm <= 127) {
        je_u8(e, 0x83u);
        je_modrm(e, 3, op_ext, dst);
        je_u8(e, (uint8_t)(int8_t)imm);
    } else {
        je_u8(e, 0x81u);
        je_modrm(e, 3, op_ext, dst);
        je_u32(e, (uint32_t)imm);
    }
}

static inline void je_alu64_ri(JitEmit *e, unsigned op_ext, unsigned dst, int32_t imm)
{
    je_rex(e, true, 0, 0, dst);
    if (imm >= -128 && imm <= 127) {
        je_u8(e, 0x83u);
        je_modrm(e, 3, op_ext, dst);
        je_u8(e, (uint8_t)(int8_t)imm);
    } else {
        je_u8(e, 0x81u);
        je_modrm(e, 3, op_ext, dst);
        je_u32(e, (uint32_t)imm);
    }
}

/* op_ext: 0=ADD, 1=OR, 2=ADC, 3=SBB, 4=AND, 5=SUB, 6=XOR, 7=CMP */
static inline void je_shift_imm(JitEmit *e, bool w, unsigned op_ext,
                                unsigned dst, uint8_t sh)
{
    je_rex(e, w, 0, 0, dst);
    if (sh == 1) {
        je_u8(e, 0xD1u);
        je_modrm(e, 3, op_ext, dst);
    } else {
        je_u8(e, 0xC1u);
        je_modrm(e, 3, op_ext, dst);
        je_u8(e, sh);
    }
}

static inline void je_cmp_mem32_i(JitEmit *e, unsigned base, int32_t disp, int32_t imm)
{
    je_rex(e, false, 0, 0, base);
    if (imm >= -128 && imm <= 127) {
        je_u8(e, 0x83u);
        je_modrm(e, 2, 7, base);
        if ((base & 7u) == 4u) je_sib(e, 0, 4, base);
        je_u32(e, (uint32_t)disp);
        je_u8(e, (uint8_t)(int8_t)imm);
    } else {
        je_u8(e, 0x81u);
        je_modrm(e, 2, 7, base);
        if ((base & 7u) == 4u) je_sib(e, 0, 4, base);
        je_u32(e, (uint32_t)disp);
        je_u32(e, (uint32_t)imm);
    }
}

static inline void je_cmp_mem8_i(JitEmit *e, unsigned base, int32_t disp, uint8_t imm)
{
    je_mem_disp(e, false, 0x80u, 7, base, disp);
    je_u8(e, imm);
}

static inline void je_jmp_target(JitEmit *e, const uint8_t *target)
{
    int64_t rel = (int64_t)(target - (e->cur + 5));
    je_u8(e, 0xE9u);
    je_u32(e, (uint32_t)(int32_t)rel);
}

static inline uint8_t *je_jmp_fwd(JitEmit *e)
{
    je_u8(e, 0xE9u);
    uint8_t *patch = e->cur;
    je_u32(e, 0);
    return patch;
}

static inline uint8_t *je_jcc_fwd(JitEmit *e, uint8_t cc)
{
    je_u8(e, 0x0Fu);
    je_u8(e, (uint8_t)(0x80u + (cc & 0xFu)));
    uint8_t *patch = e->cur;
    je_u32(e, 0);
    return patch;
}

static inline void je_patch(JitEmit *e, uint8_t *patch)
{
    if (patch && !e->overflow) {
        int32_t rel = (int32_t)(e->cur - (patch + 4));
        memcpy(patch, &rel, 4);
    }
}

static inline void je_test_mem32_i(JitEmit *e, unsigned base, int32_t disp, uint32_t imm)
{
    je_rex(e, false, 0, 0, base);
    je_u8(e, 0xF7u);
    je_modrm(e, 2, 0, base);
    if ((base & 7u) == 4u) je_sib(e, 0, 4, base);
    je_u32(e, (uint32_t)disp);
    je_u32(e, imm);
}

static inline void je_call_sub(JitEmit *e, const uint8_t *target)
{
    int64_t rel = (int64_t)(target - (e->cur + 5));
    je_u8(e, 0xE8u);
    je_u32(e, (uint32_t)(int32_t)rel);
}

static inline void je_call_c(JitEmit *e, const void *fn)
{
    int64_t rel = (int64_t)((const uint8_t *)fn - (e->cur + 5));
    if (rel >= INT32_MIN && rel <= INT32_MAX) {
        je_u8(e, 0xE8u);
        je_u32(e, (uint32_t)(int32_t)rel);
    } else {
        je_mov64_ri(e, JR_RAX, (uint64_t)(uintptr_t)fn);
        je_u8(e, 0xFFu);
        je_modrm(e, 3, 2, JR_RAX);
    }
}

/* Dispatch cleanly via d->jit.blocks[target_pc] (eax = pc) or direct jmp */
static inline void je_dispatch_pc(JitEmit *e, Dsp56300 *d, uint32_t target_pc)
{
    if (target_pc < DSP_PRAM_SIZE &&
        d->jit.blocks[target_pc] != d->jit.stub_compile &&
        d->jit.blocks[target_pc] != NULL) {
        je_jmp_target(e, (const uint8_t *)d->jit.blocks[target_pc]);
        return;
    }
    je_mov32_ri(e, JR_RAX, target_pc);
    if (target_pc < DSP_PRAM_SIZE) {
        /* jmp qword ptr [r14 + rax*8] */
        je_rex(e, false, 0, JR_RAX, JIT_TBL_REG);
        je_u8(e, 0xFFu);
        je_modrm(e, 0, 4, 4);
        je_sib(e, 3, JR_RAX, JIT_TBL_REG);
    } else {
        je_jmp_target(e, d->jit.exit_slow);
    }
}

/* C helpers called from JIT for rare/IO/cold ops */
static DSP_JIT_ABI uint32_t jit_c_read_acc_slow(Dsp56300 *d, uint64_t acc)
{
    return read_acc24_limited(d, acc);
}

static DSP_JIT_ABI uint32_t jit_c_agu_mod(uint32_t r, uint32_t m, int32_t delta)
{
    return agu_add_mod(r, m, delta);
}

static DSP_JIT_ABI uint32_t jit_c_mem_read_x(Dsp56300 *d, uint32_t addr)
{
    return mem_read_x(d, addr);
}

static DSP_JIT_ABI uint32_t jit_c_mem_read_y(Dsp56300 *d, uint32_t addr)
{
    return mem_read_y(d, addr);
}

static DSP_JIT_ABI void jit_c_mem_write_x(Dsp56300 *d, uint32_t addr, uint32_t val)
{
    mem_write_x(d, addr, val);
}

static DSP_JIT_ABI uint32_t jit_c_mem_write_y_yield(Dsp56300 *d, uint32_t addr, uint32_t val)
{
    return mem_write_y_yield(d, addr, val) ? 1u : 0u;
}

static DSP_JIT_ABI void jit_c_alu_other_cold(Dsp56300 *d, uint32_t alu)
{
    exec_alu_other_cold(d, (uint8_t)alu);
}

static DSP_JIT_ABI uint32_t jit_c_read_reg6(Dsp56300 *d, uint32_t reg)
{
    return read_reg6(d, reg);
}

static DSP_JIT_ABI uint64_t jit_c_step_cold(Dsp56300 *d, const DspInsn *ins, uint32_t pc)
{
    uint32_t next_pc = pc + ins->words;
    d->pc = pc;
    if (!step_one_cold(d, ins, pc, &next_pc)) {
        return ((uint64_t)next_pc) | (1ULL << 63); /* halt false */
    }
    return (uint64_t)(next_pc & DSP_MASK24);
}

/* Drop every compiled block (P-RAM changed, or the buffer is full). */
static void dsp_jit_flush(Dsp56300 *d)
{
    d->jit.stale = false;
    if (!d->jit.init_done || !d->jit.enabled) {
        return;
    }
    for (unsigned i = 0; i < DSP_PRAM_SIZE; i++) {
        d->jit.blocks[i] = d->jit.stub_compile;
    }
    /* Keep fixed preamble stubs at bottom of d->jit.code */
    d->jit.used = d->jit.preamble_used;
}

static inline uint32_t jit_calc_loop_trig(const Dsp56300 *d);

static void dsp_jit_init(Dsp56300 *d)
{
    d->jit.init_done = true;
    d->jit.enabled = false;
#ifndef DSP_TEST_COMMON
    const char *nojit = cdj_getenv("CDJ_DSP_NOJIT");
    if (nojit && atoi(nojit)) {
        return;
    }
#else
    const char *nojit = getenv("CDJ_DSP_NOJIT");
    if (nojit && atoi(nojit)) {
        return;
    }
#endif
#ifdef _WIN32
    uint8_t *buf = VirtualAlloc(NULL, DSP_JIT_BUF_SIZE,
                                MEM_RESERVE | MEM_COMMIT,
                                PAGE_EXECUTE_READWRITE);
    if (!buf) {
        return;
    }
#else
    uint8_t *buf = mmap(NULL, DSP_JIT_BUF_SIZE,
                        PROT_READ | PROT_WRITE | PROT_EXEC,
                        MAP_PRIVATE | MAP_ANON, -1, 0);
    if (buf == MAP_FAILED) {
        return;
    }
#endif
    d->jit.code = buf;
    d->jit.cap = DSP_JIT_BUF_SIZE;

    JitEmit e = { .cur = buf, .end = buf + 2048, .overflow = false };

    /* 1. enter(rdi=d, esi=budget, edx=loop_trig, ecx=stop_sp, r8=entry) */
    d->jit.enter = (DspJitEnterFn)(void *)e.cur;
    je_u8(&e, 0x53u); /* push rbx */
    je_u8(&e, 0x41u); je_u8(&e, 0x54u); /* push r12 */
    je_u8(&e, 0x41u); je_u8(&e, 0x55u); /* push r13 */
    je_u8(&e, 0x41u); je_u8(&e, 0x56u); /* push r14 */
    je_u8(&e, 0x41u); je_u8(&e, 0x57u); /* push r15 */
    je_u8(&e, 0x55u); /* push rbp */
    je_alu64_ri(&e, 5, JR_RSP, 8); /* sub rsp, 8 */
    je_mov_rr(&e, true, JIT_D_REG, JR_RDI);
    je_mov_rr(&e, false, JIT_BUDGET_REG, JR_RSI);
    je_mov_rr(&e, false, JIT_LTRIG_REG, JR_RDX);
    je_mov_rr(&e, false, JIT_STOPSP_REG, JR_RCX);
    /* r14 = d->jit.blocks */
    je_rex(&e, true, JIT_TBL_REG, 0, JIT_D_REG);
    je_u8(&e, 0x8Du); /* lea r14, [rbx + disp32] */
    je_modrm(&e, 2, JIT_TBL_REG, JIT_D_REG);
    je_u32(&e, (uint32_t)(int32_t)offsetof(Dsp56300, jit.blocks));
    je_load32(&e, JR_RAX, JIT_D_REG, (int32_t)offsetof(Dsp56300, pc));
    je_u8(&e, 0x41u); je_u8(&e, 0xFFu); je_u8(&e, 0xE0u); /* jmp r8 */

    /* Shared epilogue: eax = pc, edx = return code */
    uint8_t *epilogue = e.cur;
    je_store32(&e, JIT_D_REG, (int32_t)offsetof(Dsp56300, pc), JR_RAX);
    je_store32(&e, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.rem_budget), JIT_BUDGET_REG);
    je_store32(&e, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.cur_loop_trig), JIT_LTRIG_REG);
    je_mov_rr(&e, false, JR_RAX, JR_RDX);
    je_alu64_ri(&e, 0, JR_RSP, 8); /* add rsp, 8 */
    je_u8(&e, 0x5Du); /* pop rbp */
    je_u8(&e, 0x41u); je_u8(&e, 0x5Fu); /* pop r15 */
    je_u8(&e, 0x41u); je_u8(&e, 0x5Eu); /* pop r14 */
    je_u8(&e, 0x41u); je_u8(&e, 0x5Du); /* pop r13 */
    je_u8(&e, 0x41u); je_u8(&e, 0x5Cu); /* pop r12 */
    je_u8(&e, 0x5Bu); /* pop rbx */
    je_u8(&e, 0xC3u); /* ret */

    /* exit_done (rc = 1, eax = pc) */
    d->jit.exit_done = e.cur;
    je_mov32_ri(&e, JR_RDX, 1);
    je_jmp_target(&e, epilogue);

    /* exit_slow (rc = 3, eax = pc) */
    d->jit.exit_slow = e.cur;
    je_mov32_ri(&e, JR_RDX, 3);
    je_jmp_target(&e, epilogue);

    /* exit_halt (rc = 0, eax = pc) */
    d->jit.exit_halt = e.cur;
    je_mov32_ri(&e, JR_RDX, 0);
    je_jmp_target(&e, epilogue);

    /* stub_compile (rc = 2, eax = pc) */
    d->jit.stub_compile = e.cur;
    je_mov32_ri(&e, JR_RDX, 2);
    je_jmp_target(&e, epilogue);

    /* sub_ccr56(rcx=acc56, edx=pre_cvl) -> sets sr, clobbers rax,rcx,rdx,rsi,rdi */
    d->jit.sub_ccr56 = e.cur;
    je_mov_rr(&e, false, JR_RDI, JR_RDX);
    je_shift_imm(&e, true, 4, JR_RCX, 8); /* shl rcx, 8 -> ZF=Z, SF=N */
    je_rex(&e, false, 0, 0, JR_RAX); je_u8(&e, 0x0Fu); je_u8(&e, 0x94u); je_modrm(&e, 3, 0, JR_RAX); /* setz al */
    je_rex(&e, false, 0, 0, JR_RDX); je_u8(&e, 0x0Fu); je_u8(&e, 0x98u); je_modrm(&e, 3, 0, JR_RDX); /* sets dl */
    je_alu32_ri(&e, 4, JR_RAX, 1);
    je_alu32_ri(&e, 4, JR_RDX, 1);
    je_shift_imm(&e, false, 4, JR_RAX, 2); /* SR_Z */
    je_shift_imm(&e, false, 4, JR_RDX, 3); /* SR_N */
    je_rr(&e, false, 0x09u, JR_RAX, JR_RDX);
    je_rr(&e, false, 0x09u, JR_RDI, JR_RDX); /* | C/V/L */
    je_shift_imm(&e, true, 5, JR_RCX, 54); /* ecx = top10 */
    je_mov_rr(&e, false, JR_RAX, JR_RCX);
    je_shift_imm(&e, false, 5, JR_RAX, 1);
    je_mov_rr(&e, false, JR_RSI, JR_RAX);
    je_rr(&e, false, 0x31u, JR_RCX, JR_RAX);
    je_alu32_ri(&e, 6, JR_RAX, 1);
    je_alu32_ri(&e, 4, JR_RAX, 1);
    je_shift_imm(&e, false, 4, JR_RAX, 4); /* SR_U */
    je_rr(&e, false, 0x09u, JR_RAX, JR_RDX);
    je_alu32_ri(&e, 0, JR_RSI, 1);
    je_alu32_ri(&e, 4, JR_RSI, 0x1FE);
    je_u8(&e, 0x85u); je_modrm(&e, 3, JR_RSI, JR_RSI);
    je_rex(&e, false, 0, 0, JR_RAX); je_u8(&e, 0x0Fu); je_u8(&e, 0x95u); je_modrm(&e, 3, 0, JR_RAX);
    je_alu32_ri(&e, 4, JR_RAX, 1);
    je_shift_imm(&e, false, 4, JR_RAX, 5); /* SR_E */
    je_rr(&e, false, 0x09u, JR_RAX, JR_RDX);
    je_load32(&e, JR_RAX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr));
    je_alu32_ri(&e, 4, JR_RAX, ~(int32_t)(SR_C | SR_V | SR_Z | SR_N | SR_U | SR_E));
    je_rr(&e, false, 0x09u, JR_RDX, JR_RAX);
    je_store32(&e, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr), JR_RAX);
    je_u8(&e, 0xC3u); /* ret */

    /* sub_ccr_logic(edx=a1_24bit) -> sets V=0,Z,N, clobbers rax,rdx */
    d->jit.sub_ccr_logic = e.cur;
    je_u8(&e, 0x85u); je_modrm(&e, 3, JR_RDX, JR_RDX); /* test edx, edx */
    je_rex(&e, false, 0, 0, JR_RAX); je_u8(&e, 0x0Fu); je_u8(&e, 0x94u); je_modrm(&e, 3, 0, JR_RAX);
    je_alu32_ri(&e, 4, JR_RAX, 1);
    je_shift_imm(&e, false, 4, JR_RAX, 2); /* SR_Z */
    je_shift_imm(&e, false, 5, JR_RDX, 23);
    je_alu32_ri(&e, 4, JR_RDX, 1);
    je_shift_imm(&e, false, 4, JR_RDX, 3); /* SR_N */
    je_rr(&e, false, 0x09u, JR_RAX, JR_RDX);
    je_load32(&e, JR_RAX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr));
    je_alu32_ri(&e, 4, JR_RAX, ~(int32_t)(SR_V | SR_Z | SR_N));
    je_rr(&e, false, 0x09u, JR_RDX, JR_RAX);
    je_store32(&e, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr), JR_RAX);
    je_u8(&e, 0xC3u);

    /* sub_agu_mod(edi=r, esi=m, edx=delta) -> eax=new_r */
    d->jit.sub_agu_mod = e.cur;
    je_mov_rr(&e, false, JR_RAX, JR_RSI);
    je_alu32_ri(&e, 0, JR_RAX, 1); /* m + 1 */
    je_rr(&e, false, 0x85u, JR_RSI, JR_RAX); /* test eax, esi */
    uint8_t *j_nonpow2 = je_jcc_fwd(&e, JCC_NE);
    /* Power-of-2: ((r & ~m) | ((r + delta) & m)) & 0xFFFFFF */
    je_mov_rr(&e, false, JR_RAX, JR_RDI);
    je_rr(&e, false, 0x01u, JR_RDX, JR_RAX); /* r + delta */
    je_rr(&e, false, 0x21u, JR_RSI, JR_RAX); /* & m */
    je_rex(&e, false, 0, 0, JR_RSI); je_u8(&e, 0xF7u); je_modrm(&e, 3, 2, JR_RSI); /* not esi */
    je_rr(&e, false, 0x21u, JR_RSI, JR_RDI); /* r & ~m */
    je_rr(&e, false, 0x09u, JR_RDI, JR_RAX);
    je_alu32_ri(&e, 4, JR_RAX, 0xFFFFFF);
    je_u8(&e, 0xC3u);
    je_patch(&e, j_nonpow2);
    je_mov64_ri(&e, JR_RAX, (uint64_t)(uintptr_t)jit_c_agu_mod);
    je_u8(&e, 0xFFu); je_modrm(&e, 3, 4, JR_RAX); /* jmp rax (tailcall) */

    /* sub_read_acc(rsi=acc) -> eax=limited24 */
    d->jit.sub_read_acc = e.cur;
    je_test_mem32_i(&e, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr), SR_S0 | SR_S1);
    uint8_t *j_slow_acc1 = je_jcc_fwd(&e, JCC_NE);
    je_mov_rr(&e, true, JR_RAX, JR_RSI);
    je_shift_imm(&e, true, 5, JR_RAX, 47);
    je_alu32_ri(&e, 4, JR_RAX, 0x1FF);
    uint8_t *j_fast_acc1 = je_jcc_fwd(&e, JCC_E);
    je_alu32_ri(&e, 7, JR_RAX, 0x1FF);
    uint8_t *j_slow_acc2 = je_jcc_fwd(&e, JCC_NE);
    je_patch(&e, j_fast_acc1);
    je_mov_rr(&e, true, JR_RAX, JR_RSI);
    je_shift_imm(&e, true, 5, JR_RAX, 24);
    je_alu32_ri(&e, 4, JR_RAX, 0xFFFFFF);
    je_u8(&e, 0xC3u);
    je_patch(&e, j_slow_acc1);
    je_patch(&e, j_slow_acc2);
    je_mov_rr(&e, true, JR_RDI, JIT_D_REG);
    je_mov64_ri(&e, JR_RAX, (uint64_t)(uintptr_t)jit_c_read_acc_slow);
    je_u8(&e, 0xFFu); je_modrm(&e, 3, 4, JR_RAX); /* jmp rax */

    d->jit.preamble_used = (size_t)(e.cur - buf + 16) & ~15u;
    d->jit.used = d->jit.preamble_used;
    d->jit.enabled = true;
    for (unsigned i = 0; i < DSP_PRAM_SIZE; i++) {
        d->jit.blocks[i] = d->jit.stub_compile;
    }
}

/* ----- Emitter helpers for DSP56300 instructions ----- */

/* Load 24-bit masked reg5 into `dst` (clobbers rdi, rsi, rcx, rdx, rax if limited) */
static void je_read_reg5(JitEmit *e, const Dsp56300 *d, unsigned dst, unsigned reg5)
{
    reg5 &= 0x1Fu;
    if (reg5 < 4u) {
        je_mov32_ri(e, dst, 0);
        return;
    }
    if (reg5 < 8u) {
        je_load32(e, dst, JIT_D_REG, (int32_t)(offsetof(Dsp56300, xy) + (reg5 - 4u) * 4u));
        return;
    }
    if (reg5 >= 0x10u) {
        int32_t off = (reg5 < 0x18u)
            ? (int32_t)(offsetof(Dsp56300, r) + (reg5 & 7u) * 4u)
            : (int32_t)(offsetof(Dsp56300, n) + (reg5 & 7u) * 4u);
        je_load32(e, dst, JIT_D_REG, off);
        return;
    }
    int32_t acc_off = (reg5 & 1u) ? (int32_t)offsetof(Dsp56300, b)
                                  : (int32_t)offsetof(Dsp56300, a);
    switch (reg5) {
    case 0x08: case 0x09:
        je_load32(e, dst, JIT_D_REG, acc_off);
        je_alu32_ri(e, 4, dst, 0xFFFFFF); /* and dst, 0xffffff */
        return;
    case 0x0A: case 0x0B:
        je_load64(e, dst, JIT_D_REG, acc_off);
        je_shift_imm(e, true, 5, dst, 48);
        je_alu32_ri(e, 4, dst, 0xFF);
        return;
    case 0x0C: case 0x0D:
        je_load64(e, dst, JIT_D_REG, acc_off);
        je_shift_imm(e, true, 5, dst, 24);
        je_alu32_ri(e, 4, dst, 0xFFFFFF);
        return;
    default: /* 0x0E / 0x0F: A/B with limiting & scaling */
        je_load64(e, JR_RSI, JIT_D_REG, acc_off);
        je_call_sub(e, d->jit.sub_read_acc);
        if (dst != JR_RAX) {
            je_mov_rr(e, false, dst, JR_RAX);
        }
        return;
    }
}

/* Store `src` (& 0xFFFFFF) into reg5 (may clobber rcx/rax if acc pack) */
static void je_write_reg5(JitEmit *e, unsigned reg5, unsigned src, unsigned scratch)
{
    reg5 &= 0x1Fu;
    if (reg5 < 4u) {
        return;
    }
    if (src != scratch) {
        je_mov_rr(e, false, scratch, src);
    }
    je_alu32_ri(e, 4, scratch, 0xFFFFFF);
    if (reg5 < 8u) {
        je_store32(e, JIT_D_REG, (int32_t)(offsetof(Dsp56300, xy) + (reg5 - 4u) * 4u), scratch);
        return;
    }
    if (reg5 >= 0x10u) {
        int32_t off = (reg5 < 0x18u)
            ? (int32_t)(offsetof(Dsp56300, r) + (reg5 & 7u) * 4u)
            : (int32_t)(offsetof(Dsp56300, n) + (reg5 & 7u) * 4u);
        je_store32(e, JIT_D_REG, off, scratch);
        return;
    }
    int32_t acc_off = (reg5 & 1u) ? (int32_t)offsetof(Dsp56300, b)
                                  : (int32_t)offsetof(Dsp56300, a);
    switch (reg5) {
    case 0x08: case 0x09:
        /* d->acc = (d->acc & ~0xFFFFFFULL) | val */
        je_load64(e, JR_RAX, JIT_D_REG, acc_off);
        je_mov64_ri(e, JR_RCX, ~0xFFFFFFULL);
        je_rr(e, true, 0x21u, JR_RCX, JR_RAX); /* and rax, rcx */
        je_rr(e, true, 0x09u, scratch, JR_RAX); /* or rax, scratch */
        je_store64(e, JIT_D_REG, acc_off, JR_RAX);
        return;
    case 0x0A: case 0x0B:
        je_alu32_ri(e, 4, scratch, 0xFF);
        je_shift_imm(e, true, 4, scratch, 48); /* shl scratch, 48 */
        je_load64(e, JR_RAX, JIT_D_REG, acc_off);
        je_mov64_ri(e, JR_RCX, 0x0000FFFFFFFFFFFFULL);
        je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
        je_rr(e, true, 0x09u, scratch, JR_RAX);
        je_store64(e, JIT_D_REG, acc_off, JR_RAX);
        return;
    case 0x0C: case 0x0D:
        je_shift_imm(e, true, 4, scratch, 24);
        je_load64(e, JR_RAX, JIT_D_REG, acc_off);
        je_mov64_ri(e, JR_RCX, ~0xFFFFFF000000ULL);
        je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
        je_rr(e, true, 0x09u, scratch, JR_RAX);
        je_store64(e, JIT_D_REG, acc_off, JR_RAX);
        return;
    default: /* 0x0E / 0x0F: pack_acc24(val) = sext24 -> bits 55:24 */
        je_shift_imm(e, true, 4, scratch, 40);
        je_shift_imm(e, true, 7, scratch, 16); /* sar 16 -> bits 55:24, bits 63:56 sign */
        je_mov64_ri(e, JR_RCX, DSP_MASK56);
        je_rr(e, true, 0x21u, JR_RCX, scratch);
        je_store64(e, JIT_D_REG, acc_off, scratch);
        return;
    }
}

/* Compute AGU add: d->r[reg] += delta_reg (or imm delta), returning new r in `out_r`.
 * Keeps linear path inline (4 insns); handles power-of-2 modulo or calls jit_c_agu_mod. */
static void je_agu_add_imm(JitEmit *e, const Dsp56300 *d, unsigned out_r,
                           unsigned reg, int32_t delta)
{
    int32_t r_off = (int32_t)(offsetof(Dsp56300, r) + reg * 4u);
    int32_t m_off = (int32_t)(offsetof(Dsp56300, m) + reg * 4u);
    je_load32(e, out_r, JIT_D_REG, r_off);
    je_alu32_ri(e, 4, out_r, 0xFFFFFF);
    je_cmp_mem32_i(e, JIT_D_REG, m_off, 0x8000);
    uint8_t *j_mod = je_jcc_fwd(e, JCC_B);
    /* Linear fast path */
    if (delta != 0) {
        je_alu32_ri(e, 0, out_r, delta);
        je_alu32_ri(e, 4, out_r, 0xFFFFFF);
    }
    uint8_t *j_done = je_jmp_fwd(e);
    /* Modulo fallback */
    je_patch(e, j_mod);
    je_mov_rr(e, false, JR_RDI, out_r);
    je_load32(e, JR_RSI, JIT_D_REG, m_off);
    je_mov32_ri(e, JR_RDX, (uint32_t)delta);
    je_call_sub(e, d->jit.sub_agu_mod);
    if (out_r != JR_RAX) {
        je_mov_rr(e, false, out_r, JR_RAX);
    }
    je_patch(e, j_done);
}

static void je_agu_add_nreg(JitEmit *e, const Dsp56300 *d, unsigned out_r,
                            unsigned reg, bool neg)
{
    int32_t r_off = (int32_t)(offsetof(Dsp56300, r) + reg * 4u);
    int32_t n_off = (int32_t)(offsetof(Dsp56300, n) + reg * 4u);
    int32_t m_off = (int32_t)(offsetof(Dsp56300, m) + reg * 4u);
    je_load32(e, JR_RCX, JIT_D_REG, n_off);
    je_shift_imm(e, false, 4, JR_RCX, 8);
    je_shift_imm(e, false, 7, JR_RCX, 8); /* sext24(n) in ecx */
    if (neg) {
        je_rex(e, false, 0, 0, JR_RCX);
        je_u8(e, 0xF7u);
        je_modrm(e, 3, 3, JR_RCX); /* neg ecx */
    }
    je_load32(e, out_r, JIT_D_REG, r_off);
    je_alu32_ri(e, 4, out_r, 0xFFFFFF);
    je_cmp_mem32_i(e, JIT_D_REG, m_off, 0x8000);
    uint8_t *j_mod = je_jcc_fwd(e, JCC_B);
    je_rr(e, false, 0x01u, JR_RCX, out_r); /* add out_r, ecx */
    je_alu32_ri(e, 4, out_r, 0xFFFFFF);
    uint8_t *j_done = je_jmp_fwd(e);
    je_patch(e, j_mod);
    je_mov_rr(e, false, JR_RDI, out_r);
    je_load32(e, JR_RSI, JIT_D_REG, m_off);
    je_mov_rr(e, false, JR_RDX, JR_RCX);
    je_call_sub(e, d->jit.sub_agu_mod);
    if (out_r != JR_RAX) {
        je_mov_rr(e, false, out_r, JR_RAX);
    }
    je_patch(e, j_done);
}

/* Evaluate EA into `out_ea` (clobbers rax, rcx, rdx, rsi, rdi). Must NOT alias rdx. */
static void je_eval_ea(JitEmit *e, const Dsp56300 *d, unsigned out_ea,
                       unsigned mmmrrr, uint32_t ext, bool writeback)
{
    unsigned mmm = (mmmrrr >> 3) & 7u;
    unsigned rrr = mmmrrr & 7u;
    int32_t r_off = (int32_t)(offsetof(Dsp56300, r) + rrr * 4u);

    switch (mmm) {
    case 0: /* (Rn)-Nn */
        je_load32(e, out_ea, JIT_D_REG, r_off);
        je_alu32_ri(e, 4, out_ea, 0xFFFFFF);
        if (writeback) {
            je_agu_add_nreg(e, d, JR_R8, rrr, true);
            je_store32(e, JIT_D_REG, r_off, JR_R8);
        }
        return;
    case 1: /* (Rn)+Nn */
        je_load32(e, out_ea, JIT_D_REG, r_off);
        je_alu32_ri(e, 4, out_ea, 0xFFFFFF);
        if (writeback) {
            je_agu_add_nreg(e, d, JR_R8, rrr, false);
            je_store32(e, JIT_D_REG, r_off, JR_R8);
        }
        return;
    case 2: /* (Rn)- */
        je_load32(e, out_ea, JIT_D_REG, r_off);
        je_alu32_ri(e, 4, out_ea, 0xFFFFFF);
        if (writeback) {
            je_agu_add_imm(e, d, JR_R8, rrr, -1);
            je_store32(e, JIT_D_REG, r_off, JR_R8);
        }
        return;
    case 3: /* (Rn)+ */
        je_load32(e, out_ea, JIT_D_REG, r_off);
        je_alu32_ri(e, 4, out_ea, 0xFFFFFF);
        if (writeback) {
            je_agu_add_imm(e, d, JR_R8, rrr, 1);
            je_store32(e, JIT_D_REG, r_off, JR_R8);
        }
        return;
    case 4: /* (Rn) */
        je_load32(e, out_ea, JIT_D_REG, r_off);
        je_alu32_ri(e, 4, out_ea, 0xFFFFFF);
        return;
    case 5: /* (Rn+Nn) */
        je_agu_add_nreg(e, d, out_ea, rrr, false);
        return;
    case 7: /* -(Rn) */
        je_agu_add_imm(e, d, out_ea, rrr, -1);
        if (writeback) {
            je_store32(e, JIT_D_REG, r_off, out_ea);
        }
        return;
    default: /* mode 6: absolute / immediate; both take the extension
              * word as the address, the way eval_ea does */
        je_mov32_ri(e, out_ea, ext & DSP_MASK24);
        return;
    }
}

/* Mem read X/Y with dynamic `addr_reg` into `dst_reg` */
static void je_mem_read_dyn(JitEmit *e, bool space_y, unsigned dst, unsigned addr)
{
    if (addr != JR_RSI) {
        je_mov_rr(e, false, JR_RSI, addr);
    }
    je_alu32_ri(e, 4, JR_RSI, 0xFFFFFF);
    je_alu32_ri(e, 7, JR_RSI, DSP_DRAM_SIZE); /* cmp esi, 0x4000 */
    uint8_t *j_slow = je_jcc_fwd(e, JCC_AE);
    int32_t ram_off = space_y ? (int32_t)offsetof(Dsp56300, y)
                              : (int32_t)offsetof(Dsp56300, x);
    je_mem_sib4(e, false, 0x8Bu, dst, JIT_D_REG, JR_RSI, 2, ram_off);
    uint8_t *j_done = je_jmp_fwd(e);
    je_patch(e, j_slow);
    je_mov_rr(e, true, JR_RDI, JIT_D_REG);
    je_call_c(e, space_y ? (const void *)jit_c_mem_read_y
                         : (const void *)jit_c_mem_read_x);
    if (dst != JR_RAX) {
        je_mov_rr(e, false, dst, JR_RAX);
    }
    je_patch(e, j_done);
}

/* Constant-address IO read (0xFFFF80..0xFFFFFF) with inline fast paths for polled status regs */
static void je_emit_io_read_const(JitEmit *e, const Dsp56300 *d, bool space_y,
                                  uint32_t addr, unsigned dst)
{
    uint32_t off = addr - DSP_IO_BASE;
    if (off >= DSP_IO_SIZE) {
        je_mov32_ri(e, dst, 0);
        return;
    }
    if (space_y) {
        if (off != YIO_PDRF) {
            je_load32(e, dst, JIT_D_REG, (int32_t)(offsetof(Dsp56300, y_io) + off * 4u));
            return;
        }
        if (!d->ops.is_play_held) {
            unsigned bit = d->play_pf_override ? d->play_pf_bit : 16u;
            je_load32(e, JR_RCX, JIT_D_REG, (int32_t)offsetof(Dsp56300, main_pfdr));
            if (bit) je_shift_imm(e, false, 5, JR_RCX, (uint8_t)bit);
            je_alu32_ri(e, 4, JR_RCX, 1);
            je_shift_imm(e, false, 4, JR_RCX, 10);
            je_load32(e, dst, JIT_D_REG, (int32_t)(offsetof(Dsp56300, y_io) + YIO_PDRF * 4u));
            je_alu32_ri(e, 4, dst, ~(int32_t)(1u << 10));
            je_rr(e, false, 0x09u, JR_RCX, dst);
            return;
        }
        je_mov_rr(e, true, JR_RDI, JIT_D_REG);
        je_mov32_ri(e, JR_RSI, addr);
        je_call_c(e, (const void *)jit_c_mem_read_y);
        if (dst != JR_RAX) je_mov_rr(e, false, dst, JR_RAX);
        return;
    }
    if (off == XIO_HCSR) {
        je_load32(e, dst, JIT_D_REG, (int32_t)(offsetof(Dsp56300, x_io) + XIO_HCSR * 4u));
        je_alu32_ri(e, 4, dst, ~(int32_t)(HCSR_HTDE | HCSR_HRNE));
        je_cmp_mem32_i(e, JIT_D_REG,
                       (int32_t)(offsetof(Dsp56300, shi_tx) + offsetof(DspFifo, count)), 0);
        uint8_t *j_tx = je_jcc_fwd(e, JCC_NE);
        je_alu32_ri(e, 1, dst, HCSR_HTDE);
        je_patch(e, j_tx);
        je_cmp_mem32_i(e, JIT_D_REG,
                       (int32_t)(offsetof(Dsp56300, shi_rx) + offsetof(DspFifo, count)), 0);
        uint8_t *j_rx = je_jcc_fwd(e, JCC_E);
        je_alu32_ri(e, 1, dst, HCSR_HRNE);
        je_patch(e, j_rx);
        return;
    }
    if (off == XIO_ESAI_SAISR) {
        je_load32(e, dst, JIT_D_REG, (int32_t)(offsetof(Dsp56300, x_io) + XIO_ESAI_SAISR * 4u));
        je_cmp_mem8_i(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, esai_tx_written), 0);
        uint8_t *j_tde = je_jcc_fwd(e, JCC_NE);
        je_alu32_ri(e, 1, dst, SAISR_TDE);
        uint8_t *j_tde2 = je_jmp_fwd(e);
        je_patch(e, j_tde);
        je_alu32_ri(e, 4, dst, ~(int32_t)SAISR_TDE);
        je_patch(e, j_tde2);
        je_cmp_mem8_i(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, tfs_slot), 0);
        uint8_t *j_tfs = je_jcc_fwd(e, JCC_E);
        je_alu32_ri(e, 1, dst, SAISR_TFS);
        uint8_t *j_tfs2 = je_jmp_fwd(e);
        je_patch(e, j_tfs);
        je_alu32_ri(e, 4, dst, ~(int32_t)SAISR_TFS);
        je_patch(e, j_tfs2);
        return;
    }
    if (off != XIO_HRX && (off < XIO_ESAI_RX0 || off > XIO_ESAI_RX3)) {
        je_load32(e, dst, JIT_D_REG, (int32_t)(offsetof(Dsp56300, x_io) + off * 4u));
        return;
    }
    je_mov_rr(e, true, JR_RDI, JIT_D_REG);
    je_mov32_ri(e, JR_RSI, addr);
    je_call_c(e, (const void *)jit_c_mem_read_x);
    if (dst != JR_RAX) je_mov_rr(e, false, dst, JR_RAX);
}

/* Mem write X/Y with dynamic `addr_reg`, `val_reg`.
 * If `space_y`, checks `yield_requested` if IO write occurred! */
static void je_mem_write_dyn(JitEmit *e, Dsp56300 *d, bool space_y,
                             unsigned addr, unsigned val, uint32_t next_pc,
                             int n_consumed)
{
    if (addr != JR_RSI) je_mov_rr(e, false, JR_RSI, addr);
    if (val != JR_RDX) je_mov_rr(e, false, JR_RDX, val);
    je_alu32_ri(e, 4, JR_RSI, 0xFFFFFF);
    je_alu32_ri(e, 4, JR_RDX, 0xFFFFFF);
    je_alu32_ri(e, 7, JR_RSI, DSP_DRAM_SIZE);
    uint8_t *j_io = je_jcc_fwd(e, JCC_AE);

    int32_t ram_off = space_y ? (int32_t)offsetof(Dsp56300, y)
                              : (int32_t)offsetof(Dsp56300, x);
    /* Update idle_dirty only when !idle_dirty */
    je_cmp_mem8_i(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, idle_dirty), 0);
    uint8_t *j_skip_dirty = je_jcc_fwd(e, JCC_NE);
    uint8_t *j_skip_pass = NULL;
    if (!space_y) {
        je_alu32_ri(e, 7, JR_RSI, DSP_PASS_COUNT_X);
        j_skip_pass = je_jcc_fwd(e, JCC_E);
    }
    je_mem_sib4(e, false, 0x39u, JR_RDX, JIT_D_REG, JR_RSI, 2, ram_off); /* cmp [d+rsi*4], edx */
    uint8_t *j_same = je_jcc_fwd(e, JCC_E);
    je_mem_disp(e, false, 0xC6u, 0, JIT_D_REG, (int32_t)offsetof(Dsp56300, idle_dirty));
    je_u8(e, 1); /* mov byte [d+idle_dirty], 1 */
    je_patch(e, j_same);
    if (j_skip_pass) je_patch(e, j_skip_pass);
    je_patch(e, j_skip_dirty);

    je_mem_sib4(e, false, 0x89u, JR_RDX, JIT_D_REG, JR_RSI, 2, ram_off);
    uint8_t *j_done = je_jmp_fwd(e);

    /* I/O write */
    je_patch(e, j_io);
    je_mov_rr(e, true, JR_RDI, JIT_D_REG);
    if (!space_y) {
        je_call_c(e, (const void *)jit_c_mem_write_x);
    } else {
        je_call_c(e, (const void *)jit_c_mem_write_y_yield);
        je_rr(e, false, 0x85u, JR_RAX, JR_RAX); /* test eax, eax */
        uint8_t *j_noyield = je_jcc_fwd(e, JCC_E);
        je_alu32_ri(e, 7, JIT_STOPSP_REG, 0); /* cmp r15d, 0 */
        uint8_t *j_in_irq = je_jcc_fwd(e, JCC_GE);
        /* Yield! sub r12d, n_consumed; eax = next_pc; jmp exit_done */
        je_alu32_ri(e, 5, JIT_BUDGET_REG, n_consumed);
        je_mov32_ri(e, JR_RAX, next_pc);
        je_jmp_target(e, d->jit.exit_done);
        je_patch(e, j_in_irq);
        je_patch(e, j_noyield);
    }
    je_patch(e, j_done);
}

/* Emit 56-bit set_ccr56 call to shared sub_ccr56 (rcx=acc56, edx=C|V|L).
 * Clobbers rax, rcx, rdx, rsi, rdi. */
static void je_set_ccr56_flags(JitEmit *e, const Dsp56300 *d, unsigned acc56_reg,
                               int carry_const, int carry_reg, bool set_ovf)
{
    if (acc56_reg != JR_RCX) {
        je_mov_rr(e, true, JR_RCX, acc56_reg);
    }
    if (carry_const == 1) {
        je_mov32_ri(e, JR_RDX, SR_C | (set_ovf ? (SR_V | SR_L) : 0));
    } else if (carry_const == 0) {
        if (set_ovf) {
            je_mov32_ri(e, JR_RDX, SR_V | SR_L);
        } else {
            je_rr(e, false, 0x31u, JR_RDX, JR_RDX); /* xor edx, edx */
        }
    } else if (carry_reg >= 0) {
        if ((unsigned)carry_reg != JR_RDX) {
            je_mov_rr(e, false, JR_RDX, (unsigned)carry_reg);
        }
        je_alu32_ri(e, 4, JR_RDX, 1);
        if (set_ovf) {
            je_alu32_ri(e, 1, JR_RDX, SR_V | SR_L);
        }
    }
    je_call_sub(e, d->jit.sub_ccr56);
}

static void je_set_ccr56(JitEmit *e, const Dsp56300 *d, unsigned acc56_reg,
                         int carry_const, int carry_reg)
{
    je_set_ccr56_flags(e, d, acc56_reg, carry_const, carry_reg, false);
}

static void je_set_ccr_logic(JitEmit *e, const Dsp56300 *d, unsigned a1_reg)
{
    if (a1_reg != JR_RDX) {
        je_mov_rr(e, false, JR_RDX, a1_reg);
    }
    je_call_sub(e, d->jit.sub_ccr_logic);
}

/* Jump to returned patch location if eval_cc(d, cc) is FALSE. Clobbers eax, edx. */
static uint8_t *je_eval_cc_branch_false(JitEmit *e, unsigned cc)
{
    static const uint32_t single_bit[16] = {
        [0x0] = SR_C, [0x8] = SR_C,
        [0x2] = SR_Z, [0xA] = SR_Z,
        [0x3] = SR_N, [0xB] = SR_N,
        [0x5] = SR_E, [0xD] = SR_E,
        [0x6] = SR_L, [0xE] = SR_L,
    };
    cc &= 0xFu;
    if (single_bit[cc]) {
        je_test_mem32_i(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr), single_bit[cc]);
        return je_jcc_fwd(e, (cc & 8u) ? JCC_E : JCC_NE);
    }
    je_load32(e, JR_RAX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr));
    je_mov_rr(e, false, JR_RDX, JR_RAX);
    if (cc == 0x1 || cc == 0x9) { /* GE: n==v, LT: n!=v */
        je_shift_imm(e, false, 5, JR_RDX, 2);
        je_rr(e, false, 0x31u, JR_RDX, JR_RAX);
        je_alu32_ri(e, 4, JR_RAX, SR_V);
        return je_jcc_fwd(e, (cc == 0x9) ? JCC_E : JCC_NE);
    }
    if (cc == 0x7 || cc == 0xF) { /* GT: !z && n==v, LE: z || n!=v */
        je_shift_imm(e, false, 5, JR_RDX, 2);
        je_rr(e, false, 0x31u, JR_RAX, JR_RDX);
        je_alu32_ri(e, 4, JR_RDX, SR_V);
        je_alu32_ri(e, 4, JR_RAX, SR_Z);
        je_rr(e, false, 0x09u, JR_RDX, JR_RAX);
        return je_jcc_fwd(e, (cc == 0xF) ? JCC_E : JCC_NE);
    }
    /* 0x4 NN: !z && (u||e), 0xC NR: z || (!u && !e) */
    je_alu32_ri(e, 4, JR_RAX, SR_U | SR_E);
    je_alu32_ri(e, 7, JR_RAX, 1); /* CF=1 iff (!U && !E) */
    je_rr(e, false, 0x19u, JR_RAX, JR_RAX); /* sbb eax, eax -> -1 iff (!U && !E) */
    je_alu32_ri(e, 4, JR_RDX, SR_Z);
    je_rr(e, false, 0x09u, JR_RDX, JR_RAX);
    return je_jcc_fwd(e, (cc == 0xC) ? JCC_E : JCC_NE);
}

/* Native ALU execution for hot ALU opcodes.
 * Clobbers rax, rcx, rdx, rsi, rdi, r8, r9. */
static void je_exec_alu(JitEmit *e, const Dsp56300 *d, uint8_t alu, bool need_ccr)
{
    if (alu == 0x00) {
        return;
    }
    if (alu & 0x80u) {
        /* MAC/MPY family: 1 QQQ d k sss */
        static const uint8_t qqq_s1[8] = { 0, 2, 1, 3, 0, 2, 1, 3 };
        static const uint8_t qqq_s2[8] = { 0, 2, 0, 2, 3, 0, 2, 1 };
        unsigned qqq = (alu >> 4) & 7u;
        int32_t acc_off = (alu & 8u) ? (int32_t)offsetof(Dsp56300, b)
                                     : (int32_t)offsetof(Dsp56300, a);
        int32_t s1_off = (int32_t)(offsetof(Dsp56300, xy) + qqq_s1[qqq] * 4u);
        int32_t s2_off = (int32_t)(offsetof(Dsp56300, xy) + qqq_s2[qqq] * 4u);

        je_load32(e, JR_RAX, JIT_D_REG, s1_off);
        je_shift_imm(e, true, 4, JR_RAX, 40);
        je_shift_imm(e, true, 7, JR_RAX, 40); /* sext24(s1) in rax */
        je_load32(e, JR_RDX, JIT_D_REG, s2_off);
        je_shift_imm(e, true, 4, JR_RDX, 40);
        je_shift_imm(e, true, 7, JR_RDX, 40); /* sext24(s2) in rdx */
        je_rex(e, true, JR_RAX, 0, JR_RDX);
        je_u8(e, 0x0Fu); je_u8(e, 0xAFu); je_modrm(e, 3, JR_RAX, JR_RDX); /* imul rax, rdx */
        je_shift_imm(e, true, 4, JR_RAX, 1); /* prod *= 2 */
        if (alu & 4u) {
            je_rex(e, true, 0, 0, JR_RAX);
            je_u8(e, 0xF7u); je_modrm(e, 3, 3, JR_RAX); /* neg rax */
        }
        if (alu & 2u) {
            je_load64(e, JR_RDX, JIT_D_REG, acc_off);
            je_shift_imm(e, true, 4, JR_RDX, 8);
            je_shift_imm(e, true, 7, JR_RDX, 8); /* sext56(acc) */
            je_rr(e, true, 0x01u, JR_RDX, JR_RAX); /* add rax, rdx */
        }
        if (alu & 1u) {
            /* Convergent round: bit 23 */
            je_mov64_ri(e, JR_RCX, 0xFFFFFFULL);
            je_rr(e, true, 0x21u, JR_RAX, JR_RCX); /* rcx = r & 0xFFFFFF */
            je_mov32_ri(e, JR_RDX, 0x800000);
            je_rr(e, true, 0x39u, JR_RDX, JR_RCX); /* cmp rcx, 0x800000 */
            uint8_t *j_gt = je_jcc_fwd(e, JCC_A);
            uint8_t *j_lt = je_jcc_fwd(e, JCC_B);
            je_mov_rr(e, true, JR_RDX, JR_RAX);
            je_shift_imm(e, true, 5, JR_RDX, 24);
            je_alu32_ri(e, 4, JR_RDX, 1);
            uint8_t *j_nornd = je_jcc_fwd(e, JCC_E);
            je_patch(e, j_gt);
            je_mov32_ri(e, JR_RDX, 0x1000000);
            je_rr(e, true, 0x01u, JR_RDX, JR_RAX);
            je_patch(e, j_lt);
            je_patch(e, j_nornd);
            je_mov64_ri(e, JR_RCX, ~0xFFFFFFULL);
            je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
        }
        /* Mask 56 bits */
        je_mov64_ri(e, JR_R8, DSP_MASK56);
        je_rr(e, true, 0x21u, JR_R8, JR_RAX);
        je_store64(e, JIT_D_REG, acc_off, JR_RAX);
        if (need_ccr) {
            je_set_ccr56(e, d, JR_RAX, 0, -1);
        }
        return;
    }

    int32_t dst_off = (alu & 8u) ? (int32_t)offsetof(Dsp56300, b)
                                 : (int32_t)offsetof(Dsp56300, a);
    int32_t oth_off = (alu & 8u) ? (int32_t)offsetof(Dsp56300, a)
                                 : (int32_t)offsetof(Dsp56300, b);

    if ((alu & 0xC0u) == 0x40u) {
        static const uint8_t jj_xy[4] = { 0, 2, 1, 3 };
        unsigned op3 = alu & 7u;
        int32_t xy_off = (int32_t)(offsetof(Dsp56300, xy) +
                                   jj_xy[(alu >> 4) & 3u] * 4u);
        if (op3 == 1) { /* TFR S, D (never sets CCR) */
            je_load32(e, JR_RAX, JIT_D_REG, xy_off);
            je_shift_imm(e, true, 4, JR_RAX, 40);
            je_shift_imm(e, true, 7, JR_RAX, 16); /* pack_acc24 */
            je_mov64_ri(e, JR_RCX, DSP_MASK56);
            je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
            je_store64(e, JIT_D_REG, dst_off, JR_RAX);
            return;
        }
        if (op3 == 0 || op3 == 4 || op3 == 5) {
            /* ADD / SUB / CMP src56, dst */
            je_load32(e, JR_RDX, JIT_D_REG, xy_off);
            je_shift_imm(e, true, 4, JR_RDX, 40);
            je_shift_imm(e, true, 7, JR_RDX, 16);
            je_mov64_ri(e, JR_RCX, DSP_MASK56);
            je_rr(e, true, 0x21u, JR_RCX, JR_RDX); /* rdx = src56 */
            je_load64(e, JR_RAX, JIT_D_REG, dst_off); /* rax = *dst */
            if (op3 == 0) {
                je_rr(e, true, 0x01u, JR_RDX, JR_RAX); /* rax = *dst + src56 */
            } else {
                je_rr(e, true, 0x29u, JR_RDX, JR_RAX); /* rax = *dst - src56 */
            }
            if (need_ccr || op3 == 5) {
                je_mov_rr(e, true, JR_R9, JR_RAX);
                je_shift_imm(e, true, 5, JR_R9, 56);
            }
            je_mov64_ri(e, JR_RCX, DSP_MASK56);
            je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
            if (op3 != 5) {
                je_store64(e, JIT_D_REG, dst_off, JR_RAX);
            }
            if (need_ccr || op3 == 5) {
                je_set_ccr56(e, d, JR_RAX, -1, JR_R9);
            }
            return;
        }
        if (op3 == 7) {
            /* CMPM S, D */
            je_load32(e, JR_RDX, JIT_D_REG, xy_off);
            je_shift_imm(e, true, 4, JR_RDX, 40);
            je_shift_imm(e, true, 7, JR_RDX, 16); /* sext24(xy) << 24 */
            je_rr(e, true, 0x85u, JR_RDX, JR_RDX);
            uint8_t *j_bp = je_jcc_fwd(e, JCC_GE);
            je_rex(e, true, 0, 0, JR_RDX); je_u8(e, 0xF7u); je_modrm(e, 3, 3, JR_RDX);
            je_patch(e, j_bp);
            je_load64(e, JR_RAX, JIT_D_REG, dst_off);
            je_shift_imm(e, true, 4, JR_RAX, 8);
            je_shift_imm(e, true, 7, JR_RAX, 8);
            je_rr(e, true, 0x85u, JR_RAX, JR_RAX);
            uint8_t *j_ap = je_jcc_fwd(e, JCC_GE);
            je_rex(e, true, 0, 0, JR_RAX); je_u8(e, 0xF7u); je_modrm(e, 3, 3, JR_RAX);
            je_patch(e, j_ap);
            je_rr(e, true, 0x39u, JR_RDX, JR_RAX); /* cmp a, b -> CF = (a < b) */
            je_rex(e, false, 0, 0, JR_R9); je_u8(e, 0x0Fu); je_u8(e, 0x92u); je_modrm(e, 3, 0, JR_R9);
            je_rr(e, true, 0x29u, JR_RDX, JR_RAX);
            je_set_ccr56(e, d, JR_RAX, -1, JR_R9);
            return;
        }
        if (op3 == 2 || op3 == 3 || op3 == 6) {
            /* OR / EOR / AND S, D1 -> sets N,Z,V=0 (keeps C,U,E) */
            je_load32(e, JR_RCX, JIT_D_REG, xy_off);
            je_load64(e, JR_RAX, JIT_D_REG, dst_off);
            je_mov_rr(e, true, JR_RDX, JR_RAX);
            je_shift_imm(e, true, 5, JR_RDX, 24); /* edx = a1 */
            if (op3 == 2) je_rr(e, false, 0x09u, JR_RCX, JR_RDX);
            else if (op3 == 3) je_rr(e, false, 0x31u, JR_RCX, JR_RDX);
            else je_rr(e, false, 0x21u, JR_RCX, JR_RDX);
            je_alu32_ri(e, 4, JR_RDX, 0xFFFFFF);
            je_mov_rr(e, true, JR_RCX, JR_RDX);
            je_shift_imm(e, true, 4, JR_RCX, 24);
            je_mov64_ri(e, JR_R8, ~0xFFFFFF000000ULL);
            je_rr(e, true, 0x21u, JR_R8, JR_RAX);
            je_rr(e, true, 0x09u, JR_RCX, JR_RAX);
            je_store64(e, JIT_D_REG, dst_off, JR_RAX);
            if (need_ccr) {
                je_set_ccr_logic(e, d, JR_RDX);
            }
            return;
        }
    }

    switch (alu) {
    case 0x04: case 0x0C: /* Reserved / no-op in exec_alu_other_cold */
        return;
    case 0x01: case 0x09: /* TFR other, dst */
        je_load64(e, JR_RAX, JIT_D_REG, oth_off);
        je_store64(e, JIT_D_REG, dst_off, JR_RAX);
        return;
    case 0x02: case 0x0A: /* ADDR other, dst: (sext56(*dst) >> 1) + sext56(*other) */
    case 0x06: case 0x0E: /* SUBR other, dst: (sext56(*dst) >> 1) - sext56(*other) */
        je_load64(e, JR_RAX, JIT_D_REG, dst_off);
        je_shift_imm(e, true, 4, JR_RAX, 8);
        je_shift_imm(e, true, 7, JR_RAX, 9);
        je_load64(e, JR_RDX, JIT_D_REG, oth_off);
        je_shift_imm(e, true, 4, JR_RDX, 8);
        je_shift_imm(e, true, 7, JR_RDX, 8);
        je_rr(e, true, (alu & 4u) ? 0x29u : 0x01u, JR_RDX, JR_RAX);
        je_mov64_ri(e, JR_RCX, DSP_MASK56);
        je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
        je_store64(e, JIT_D_REG, dst_off, JR_RAX);
        if (need_ccr) {
            je_set_ccr56(e, d, JR_RAX, 0, -1);
        }
        return;
    case 0x03: case 0x0B: /* TST dst */
        if (need_ccr) {
            je_load64(e, JR_RAX, JIT_D_REG, dst_off);
            je_set_ccr56(e, d, JR_RAX, 0, -1);
        }
        return;
    case 0x11: case 0x19: /* RND dst */
        je_load64(e, JR_RAX, JIT_D_REG, dst_off);
        je_mov64_ri(e, JR_RCX, 0xFFFFFFULL);
        je_rr(e, true, 0x21u, JR_RAX, JR_RCX);
        je_mov32_ri(e, JR_RDX, 0x800000);
        je_rr(e, true, 0x39u, JR_RDX, JR_RCX);
        {
            uint8_t *j_gt = je_jcc_fwd(e, JCC_A);
            uint8_t *j_lt = je_jcc_fwd(e, JCC_B);
            je_mov_rr(e, true, JR_RDX, JR_RAX);
            je_shift_imm(e, true, 5, JR_RDX, 24);
            je_alu32_ri(e, 4, JR_RDX, 1);
            uint8_t *j_no = je_jcc_fwd(e, JCC_E);
            je_patch(e, j_gt);
            je_mov32_ri(e, JR_RDX, 0x1000000);
            je_rr(e, true, 0x01u, JR_RDX, JR_RAX);
            je_patch(e, j_lt);
            je_patch(e, j_no);
        }
        je_mov64_ri(e, JR_RCX, (~0xFFFFFFULL) & DSP_MASK56);
        je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
        je_store64(e, JIT_D_REG, dst_off, JR_RAX);
        if (need_ccr) {
            je_set_ccr56(e, d, JR_RAX, 0, -1);
        }
        return;
    case 0x13: case 0x1B: /* CLR dst */
        je_mov32_ri(e, JR_RAX, 0);
        je_store64(e, JIT_D_REG, dst_off, JR_RAX);
        if (need_ccr) {
            je_set_ccr56(e, d, JR_RAX, 0, -1);
        }
        return;
    case 0x10: case 0x18: /* ADD other, dst */
    case 0x14: case 0x1C: /* SUB other, dst */
    case 0x05: case 0x0D: { /* CMP other, dst */
        bool is_cmp = (alu == 0x05 || alu == 0x0D);
        je_load64(e, JR_RAX, JIT_D_REG, dst_off);
        je_load64(e, JR_RDX, JIT_D_REG, oth_off);
        if (alu == 0x10 || alu == 0x18) {
            je_rr(e, true, 0x01u, JR_RDX, JR_RAX);
        } else {
            je_rr(e, true, 0x29u, JR_RDX, JR_RAX);
        }
        if (need_ccr || is_cmp) {
            je_mov_rr(e, true, JR_R9, JR_RAX);
            je_shift_imm(e, true, 5, JR_R9, 56);
        }
        je_mov64_ri(e, JR_RCX, DSP_MASK56);
        je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
        if (!is_cmp) {
            je_store64(e, JIT_D_REG, dst_off, JR_RAX);
        }
        if (need_ccr || is_cmp) {
            je_set_ccr56(e, d, JR_RAX, -1, JR_R9);
        }
        return;
    }
    case 0x07: case 0x0F: { /* CMPM other, dst */
        je_load64(e, JR_RAX, JIT_D_REG, dst_off);
        je_shift_imm(e, true, 4, JR_RAX, 8);
        je_shift_imm(e, true, 7, JR_RAX, 8);
        je_rr(e, true, 0x85u, JR_RAX, JR_RAX);
        uint8_t *j_ap = je_jcc_fwd(e, JCC_GE);
        je_rex(e, true, 0, 0, JR_RAX); je_u8(e, 0xF7u); je_modrm(e, 3, 3, JR_RAX);
        je_patch(e, j_ap);
        je_load64(e, JR_RDX, JIT_D_REG, oth_off);
        je_shift_imm(e, true, 4, JR_RDX, 8);
        je_shift_imm(e, true, 7, JR_RDX, 8);
        je_rr(e, true, 0x85u, JR_RDX, JR_RDX);
        uint8_t *j_bp = je_jcc_fwd(e, JCC_GE);
        je_rex(e, true, 0, 0, JR_RDX); je_u8(e, 0xF7u); je_modrm(e, 3, 3, JR_RDX);
        je_patch(e, j_bp);
        je_rr(e, true, 0x39u, JR_RDX, JR_RAX);
        je_rex(e, false, 0, 0, JR_R9); je_u8(e, 0x0Fu); je_u8(e, 0x92u); je_modrm(e, 3, 0, JR_R9);
        je_rr(e, true, 0x29u, JR_RDX, JR_RAX);
        je_set_ccr56(e, d, JR_RAX, -1, JR_R9);
        return;
    }
    case 0x12: case 0x1A: /* ADDL other, dst */
    case 0x16: case 0x1E: /* SUBL other, dst */
        je_load64(e, JR_RAX, JIT_D_REG, dst_off);
        je_shift_imm(e, true, 4, JR_RAX, 8);
        je_shift_imm(e, true, 7, JR_RAX, 7); /* sext56(*dst) * 2 */
        je_load64(e, JR_RDX, JIT_D_REG, oth_off);
        je_shift_imm(e, true, 4, JR_RDX, 8);
        je_shift_imm(e, true, 7, JR_RDX, 8);
        je_rr(e, true, (alu & 4u) ? 0x29u : 0x01u, JR_RDX, JR_RAX);
        je_mov64_ri(e, JR_RCX, DSP_MASK56);
        je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
        je_store64(e, JIT_D_REG, dst_off, JR_RAX);
        if (need_ccr) {
            je_set_ccr56(e, d, JR_RAX, 0, -1);
        }
        return;
    case 0x15: case 0x1D: { /* MAXM / MAX A, B */
        je_load64(e, JR_R8, JIT_D_REG, (int32_t)offsetof(Dsp56300, a));
        je_mov_rr(e, true, JR_RAX, JR_R8);
        je_shift_imm(e, true, 4, JR_RAX, 8);
        je_shift_imm(e, true, 7, JR_RAX, 8);
        je_load64(e, JR_RDX, JIT_D_REG, (int32_t)offsetof(Dsp56300, b));
        je_shift_imm(e, true, 4, JR_RDX, 8);
        je_shift_imm(e, true, 7, JR_RDX, 8);
        if (alu == 0x15) {
            je_rr(e, true, 0x85u, JR_RAX, JR_RAX);
            uint8_t *j_ap = je_jcc_fwd(e, JCC_GE);
            je_rex(e, true, 0, 0, JR_RAX); je_u8(e, 0xF7u); je_modrm(e, 3, 3, JR_RAX);
            je_patch(e, j_ap);
            je_rr(e, true, 0x85u, JR_RDX, JR_RDX);
            uint8_t *j_bp = je_jcc_fwd(e, JCC_GE);
            je_rex(e, true, 0, 0, JR_RDX); je_u8(e, 0xF7u); je_modrm(e, 3, 3, JR_RDX);
            je_patch(e, j_bp);
        }
        je_rr(e, true, 0x39u, JR_RDX, JR_RAX); /* cmp va, vb */
        uint8_t *j_lt = je_jcc_fwd(e, JCC_L);
        je_store64(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, b), JR_R8);
        je_load32(e, JR_RAX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr));
        je_alu32_ri(e, 4, JR_RAX, ~(int32_t)SR_C);
        je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr), JR_RAX);
        uint8_t *j_mx_done = je_jmp_fwd(e);
        je_patch(e, j_lt);
        je_load32(e, JR_RAX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr));
        je_alu32_ri(e, 1, JR_RAX, SR_C);
        je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr), JR_RAX);
        je_patch(e, j_mx_done);
        return;
    }
    case 0x17: case 0x1F: /* NOT dst */
        je_load64(e, JR_RAX, JIT_D_REG, dst_off);
        je_mov_rr(e, true, JR_RDX, JR_RAX);
        je_shift_imm(e, true, 5, JR_RDX, 24);
        je_rex(e, false, 0, 0, JR_RDX); je_u8(e, 0xF7u); je_modrm(e, 3, 2, JR_RDX); /* not edx */
        je_alu32_ri(e, 4, JR_RDX, 0xFFFFFF);
        je_mov_rr(e, true, JR_RCX, JR_RDX);
        je_shift_imm(e, true, 4, JR_RCX, 24);
        je_mov64_ri(e, JR_R8, ~0xFFFFFF000000ULL);
        je_rr(e, true, 0x21u, JR_R8, JR_RAX);
        je_rr(e, true, 0x09u, JR_RCX, JR_RAX);
        je_store64(e, JIT_D_REG, dst_off, JR_RAX);
        if (need_ccr) {
            je_set_ccr_logic(e, d, JR_RDX);
        }
        return;
    case 0x20: case 0x28: /* ADD X, D */
    case 0x24: case 0x2C: /* SUB X, D */
    case 0x30: case 0x38: /* ADD Y, D */
    case 0x34: case 0x3C: /* SUB Y, D */
    case 0x21: case 0x29: /* ADC X, D */
    case 0x25: case 0x2D: /* SBC X, D */
    case 0x31: case 0x39: /* ADC Y, D */
    case 0x35: case 0x3D: /* SBC Y, D */ {
        bool use_y = (alu & 0x10u) != 0;
        bool is_sub = (alu & 0x04u) != 0;
        bool with_c = (alu & 0x01u) != 0;
        int32_t lo_off = use_y ? (int32_t)offsetof(Dsp56300, y0)
                               : (int32_t)offsetof(Dsp56300, x0);
        int32_t hi_off = use_y ? (int32_t)offsetof(Dsp56300, y1)
                               : (int32_t)offsetof(Dsp56300, x1);
        /* rdx = (((uint64_t)sext24(hi) << 24) | lo) & DSP_MASK56 */
        je_load32(e, JR_RDX, JIT_D_REG, hi_off);
        je_shift_imm(e, true, 4, JR_RDX, 40);
        je_shift_imm(e, true, 7, JR_RDX, 16); /* sext24(hi) << 24 in bits 63..24 */
        je_load32(e, JR_RCX, JIT_D_REG, lo_off);
        je_alu32_ri(e, 4, JR_RCX, 0xFFFFFF);
        je_rr(e, true, 0x09u, JR_RCX, JR_RDX);
        je_mov64_ri(e, JR_RCX, DSP_MASK56);
        je_rr(e, true, 0x21u, JR_RCX, JR_RDX);
        je_shift_imm(e, true, 4, JR_RDX, 8);
        je_shift_imm(e, true, 7, JR_RDX, 8); /* sext56(xy56) */
        je_load64(e, JR_RAX, JIT_D_REG, dst_off);
        je_shift_imm(e, true, 4, JR_RAX, 8);
        je_shift_imm(e, true, 7, JR_RAX, 8); /* sext56(*dst) */
        je_rr(e, true, is_sub ? 0x29u : 0x01u, JR_RDX, JR_RAX);
        if (with_c) {
            je_load32(e, JR_RCX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr));
            je_alu32_ri(e, 4, JR_RCX, SR_C);
            je_rr(e, true, is_sub ? 0x29u : 0x01u, JR_RCX, JR_RAX);
        }
        je_mov64_ri(e, JR_RCX, DSP_MASK56);
        je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
        je_store64(e, JIT_D_REG, dst_off, JR_RAX);
        if (need_ccr) {
            je_set_ccr56(e, d, JR_RAX, 0, -1);
        }
        return;
    }
    case 0x22: case 0x2A: /* ASR dst */
        je_load64(e, JR_RAX, JIT_D_REG, dst_off);
        if (need_ccr) {
            je_mov_rr(e, false, JR_R9, JR_RAX);
        }
        je_shift_imm(e, true, 4, JR_RAX, 8);
        je_shift_imm(e, true, 7, JR_RAX, 9); /* (sext56 >> 1) */
        je_mov64_ri(e, JR_RCX, DSP_MASK56);
        je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
        je_store64(e, JIT_D_REG, dst_off, JR_RAX);
        if (need_ccr) {
            je_set_ccr56(e, d, JR_RAX, -1, JR_R9);
        }
        return;
    case 0x23: case 0x2B: /* LSR dst */
    case 0x33: case 0x3B: /* LSL dst */ {
        bool is_lsl = (alu == 0x33 || alu == 0x3B);
        je_load64(e, JR_RAX, JIT_D_REG, dst_off);
        je_mov_rr(e, true, JR_RDX, JR_RAX);
        je_shift_imm(e, true, 5, JR_RDX, 24);
        je_alu32_ri(e, 4, JR_RDX, 0xFFFFFF); /* a1 */
        je_mov_rr(e, false, JR_R9, JR_RDX);
        if (is_lsl) {
            je_shift_imm(e, false, 5, JR_R9, 23); /* C = (a1 >> 23) & 1 */
            je_shift_imm(e, false, 4, JR_RDX, 1);
            je_alu32_ri(e, 4, JR_RDX, 0xFFFFFF);
        } else {
            je_alu32_ri(e, 4, JR_R9, 1); /* C = a1 & 1 */
            je_shift_imm(e, false, 5, JR_RDX, 1);
        }
        je_mov_rr(e, true, JR_RCX, JR_RDX);
        je_shift_imm(e, true, 4, JR_RCX, 24);
        je_mov64_ri(e, JR_R8, ~0xFFFFFF000000ULL);
        je_rr(e, true, 0x21u, JR_R8, JR_RAX);
        je_rr(e, true, 0x09u, JR_RCX, JR_RAX);
        je_store64(e, JIT_D_REG, dst_off, JR_RAX);
        je_set_ccr_logic(e, d, JR_RDX);
        je_load32(e, JR_RAX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr));
        je_alu32_ri(e, 4, JR_RAX, ~(int32_t)SR_C);
        je_rr(e, false, 0x09u, JR_R9, JR_RAX);
        je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr), JR_RAX);
        return;
    }
    case 0x26: case 0x2E: /* ABS dst */
        je_load64(e, JR_RAX, JIT_D_REG, dst_off);
        je_shift_imm(e, true, 4, JR_RAX, 8);
        je_shift_imm(e, true, 7, JR_RAX, 8); /* sext56 */
        je_rr(e, true, 0x85u, JR_RAX, JR_RAX);
        {
            uint8_t *j_nn = je_jcc_fwd(e, JCC_GE);
            je_rex(e, true, 0, 0, JR_RAX);
            je_u8(e, 0xF7u); je_modrm(e, 3, 3, JR_RAX);
            je_patch(e, j_nn);
        }
        je_mov64_ri(e, JR_RCX, DSP_MASK56);
        je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
        je_store64(e, JIT_D_REG, dst_off, JR_RAX);
        if (need_ccr) {
            je_set_ccr56(e, d, JR_RAX, 0, -1);
        }
        return;
    case 0x32: case 0x3A: /* ASL dst */
        je_load64(e, JR_RAX, JIT_D_REG, dst_off);
        if (need_ccr) {
            je_mov_rr(e, true, JR_R9, JR_RAX);
            je_shift_imm(e, true, 5, JR_R9, 55);
        }
        je_shift_imm(e, true, 4, JR_RAX, 1);
        je_mov64_ri(e, JR_RCX, DSP_MASK56);
        je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
        je_store64(e, JIT_D_REG, dst_off, JR_RAX);
        if (need_ccr) {
            je_set_ccr56(e, d, JR_RAX, -1, JR_R9);
        }
        return;
    case 0x36: case 0x3E: /* NEG dst */
        je_load64(e, JR_RAX, JIT_D_REG, dst_off);
        je_shift_imm(e, true, 4, JR_RAX, 8);
        je_shift_imm(e, true, 7, JR_RAX, 8);
        je_rex(e, true, 0, 0, JR_RAX);
        je_u8(e, 0xF7u); je_modrm(e, 3, 3, JR_RAX); /* neg rax */
        je_mov64_ri(e, JR_RCX, DSP_MASK56);
        je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
        je_store64(e, JIT_D_REG, dst_off, JR_RAX);
        if (need_ccr) {
            je_rr(e, true, 0x85u, JR_RAX, JR_RAX);
            je_rex(e, false, 0, 0, JR_R9); je_u8(e, 0x0Fu); je_u8(e, 0x95u); je_modrm(e, 3, 0, JR_R9);
            je_set_ccr56(e, d, JR_RAX, -1, JR_R9);
        }
        return;
    default:
        /* Cold ALU byte: C helper handles exact semantics */
        je_mov_rr(e, true, JR_RDI, JIT_D_REG);
        je_mov32_ri(e, JR_RSI, alu);
        je_call_c(e, (const void *)jit_c_alu_other_cold);
        return;
    }
}

/* Check if `kind` overwrites all non-sticky CCR bits (C,V,Z,N,U,E) unconditionally */
static inline bool jit_clobbers_all_ccr(const DspInsn *ins)
{
    uint8_t alu = ins->alu;
    switch (ins->kind) {
    case DSP_OP_PAR_XY_DUAL_MAC:
        return true;
    case DSP_OP_PAR_XY_DUAL:
    case DSP_OP_PAR_REG_REG:
    case DSP_OP_PAR_SHORT_IMM:
    case DSP_OP_PAR_IMM24:
    case DSP_OP_PAR_EA_MOVE:
    case DSP_OP_PAR_AA_MOVE:
    case DSP_OP_PAR_CLASS1:
    case DSP_OP_PAR_UPDATE_RN: {
        if (!alu) return false;
        if (alu & 0x80u) return true;
        if ((alu & 0xC0u) == 0x40u) {
            unsigned op3 = alu & 7u;
            return op3 == 0 || op3 == 4 || op3 == 5 || op3 == 7;
        }
        uint8_t base = alu & ~0x08u;
        /* Only these overwrite all 6 bits (C, V, Z, N, U, E); TFR/NOT/MAX/LSR/LSL/ROR/ROL leave some untouched. */
        return base != 0x00u && base != 0x01u && base != 0x04u &&
               base != 0x15u && base != 0x17u && base != 0x23u &&
               base != 0x27u && base != 0x33u && base != 0x37u;
    }
    case DSP_OP_IMM_ALU_01: {
        unsigned kind = ins->a & 7u;
        return kind == 0 || kind == 4 || kind == 5;
    }
    case DSP_OP_SHIFT56:
    case DSP_OP_MPY_IMM:
    case DSP_OP_INC_DEC:
        return true;
    default:
        return false;
    }
}

static inline bool jit_reads_ccr(const DspInsn *ins)
{
    switch (ins->kind) {
    case DSP_OP_JCC12:
    case DSP_OP_JSCC12:
    case DSP_OP_JCC24:
    case DSP_OP_JSCC24:
    case DSP_OP_BRA9:
    case DSP_OP_JCC_EA:
    case DSP_OP_JSCC_EA:
    case DSP_OP_PAR_IFCC:
    case DSP_OP_TCC:
    case DSP_OP_JSR12:
    case DSP_OP_JSR24:
    case DSP_OP_BRA24:
    case DSP_OP_JSR_EA:
    case DSP_OP_BIT_BRANCH:
    case DSP_OP_DO:
    case DSP_OP_DO_FOREVER:
    case DSP_OP_RTI:
    case DSP_OP_ANDI:
    case DSP_OP_ORI:
        return true;
    case DSP_OP_SHIFT56:
        return !(ins->a & 8u) || (ins->imm & 0x3Fu) == 0;
    case DSP_OP_PAR_XY_DUAL:
    case DSP_OP_PAR_REG_REG:
    case DSP_OP_PAR_SHORT_IMM:
    case DSP_OP_PAR_IMM24:
    case DSP_OP_PAR_EA_MOVE:
    case DSP_OP_PAR_AA_MOVE:
    case DSP_OP_PAR_CLASS1:
    case DSP_OP_PAR_UPDATE_RN:
        /* ADC/SBC/ROL/ROR read SR_C */
        return ins->alu == 0x21 || ins->alu == 0x29 ||
               ins->alu == 0x25 || ins->alu == 0x2D ||
               ins->alu == 0x31 || ins->alu == 0x39 ||
               ins->alu == 0x35 || ins->alu == 0x3D ||
               ins->alu == 0x27 || ins->alu == 0x2F ||
               ins->alu == 0x37 || ins->alu == 0x3F;
    default:
        return false;
    }
}

static inline bool jit_reg6_is_fast(unsigned reg)
{
    reg &= 0x3Fu;
    return reg < 0x28u;
}

static inline bool jit_is_native_linear_op(Dsp56300 *d, uint32_t pc,
                                           const DspInsn *ins)
{
    if (pc == d->idle_pc && d->idle_pc) {
        return false;
    }
    switch (ins->kind) {
    case DSP_OP_NOP:
    case DSP_OP_PAR_UPDATE_RN:
    case DSP_OP_PAR_REG_REG_NOALU:
    case DSP_OP_PAR_REG_REG:
    case DSP_OP_PAR_SHORT_IMM_NOALU:
    case DSP_OP_PAR_SHORT_IMM:
    case DSP_OP_PAR_IMM24:
    case DSP_OP_PAR_AA_NOALU:
    case DSP_OP_PAR_AA_MOVE:
    case DSP_OP_PAR_EA_NOALU:
    case DSP_OP_PAR_EA_MOVE:
    case DSP_OP_PAR_XY_DUAL_NOALU:
    case DSP_OP_PAR_XY_DUAL:
    case DSP_OP_PAR_XY_DUAL_MAC:
    case DSP_OP_INC_DEC:
    case DSP_OP_PAR_IFCC:
    case DSP_OP_IMM_ALU_01:
    case DSP_OP_TCC:
        return true;
    case DSP_OP_SHIFT56:
        return (ins->a & 8u) != 0;
    case DSP_OP_BIT_OP:
        return (ins->a & 7u) != 1u || jit_reg6_is_fast(ins->alu);
    case DSP_OP_MOVEC_05_IMM8:
    case DSP_OP_MOVEC_05_IMM24:
    case DSP_OP_MOVEC_05_MEM:
    case DSP_OP_MOVEP_LOW:
        return jit_reg6_is_fast(ins->a);
    case DSP_OP_MOVEC_RR:
        return jit_reg6_is_fast(ins->a) && jit_reg6_is_fast(ins->imm & 0x3Fu);
    case DSP_OP_MOVEP_MEM:
    case DSP_OP_MOVE_DISP7:
    case DSP_OP_MPY_IMM:
        return true;
    case DSP_OP_PAR_CLASS1: {
        uint32_t pk = ins->imm;
        return jit_reg6_is_fast(pk & 0x1Fu) &&
               jit_reg6_is_fast((pk >> 5) & 0x1Fu) &&
               jit_reg6_is_fast((pk >> 10) & 0x1Fu);
    }
    default:
        return false;
    }
}

static inline bool jit_is_native_term_op(Dsp56300 *d, uint32_t pc,
                                         const DspInsn *ins)
{
    if (pc == d->idle_pc && d->idle_pc) {
        return false;
    }
    switch (ins->kind) {
    case DSP_OP_JMP12:
    case DSP_OP_JSR12:
    case DSP_OP_JCC12:
    case DSP_OP_JSCC12:
    case DSP_OP_RTS:
    case DSP_OP_RTI:
    case DSP_OP_JMP_EA:
    case DSP_OP_BRA9:
    case DSP_OP_BIT_BRANCH:
        return true;
    default:
        return false;
    }
}

static void je_read_reg6_fast(JitEmit *e, const Dsp56300 *d, unsigned dst, unsigned reg6)
{
    reg6 &= 0x3Fu;
    if (reg6 < 0x20u) {
        je_read_reg5(e, d, dst, reg6);
    } else {
        je_load32(e, dst, JIT_D_REG, (int32_t)(offsetof(Dsp56300, m) + (reg6 & 7u) * 4u));
    }
}

static void je_write_reg6_fast(JitEmit *e, unsigned reg6, unsigned src, unsigned scratch)
{
    reg6 &= 0x3Fu;
    if (reg6 < 0x20u) {
        je_write_reg5(e, reg6, src, scratch);
    } else {
        if (src != scratch) je_mov_rr(e, false, scratch, src);
        je_alu32_ri(e, 4, scratch, 0xFFFFFF);
        je_store32(e, JIT_D_REG, (int32_t)(offsetof(Dsp56300, m) + (reg6 & 7u) * 4u), scratch);
    }
}

/* Emit a single native linear op (must be jit_is_native_linear_op == true) */
static void je_emit_linear_op(JitEmit *e, Dsp56300 *d, const DspInsn *ins,
                              uint32_t pc, bool need_ccr, int n_consumed)
{
    uint32_t npc = pc + ins->words;
    switch (ins->kind) {
    case DSP_OP_NOP:
        return;

    case DSP_OP_INC_DEC: {
        int32_t off = (ins->a & 1) ? (int32_t)offsetof(Dsp56300, b)
                                   : (int32_t)offsetof(Dsp56300, a);
        je_load64(e, JR_RAX, JIT_D_REG, off);
        je_alu64_ri(e, 0, JR_RAX, (ins->a & 2) ? -1 : 1);
        je_mov64_ri(e, JR_RCX, DSP_MASK56);
        je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
        je_store64(e, JIT_D_REG, off, JR_RAX);
        if (need_ccr) {
            je_set_ccr56(e, d, JR_RAX, 0, -1);
        }
        return;
    }

    case DSP_OP_PAR_UPDATE_RN:
        je_eval_ea(e, d, JR_RBP, ins->a, 0, true);
        if (ins->alu) je_exec_alu(e, d, ins->alu, need_ccr);
        return;

    case DSP_OP_PAR_REG_REG_NOALU:
        je_read_reg5(e, d, JR_RBP, ins->a);
        je_write_reg5(e, ins->imm, JR_RBP, JR_RDX);
        return;

    case DSP_OP_PAR_REG_REG:
        je_read_reg5(e, d, JR_RBP, ins->a);
        if (ins->alu) je_exec_alu(e, d, ins->alu, need_ccr);
        je_write_reg5(e, ins->imm, JR_RBP, JR_RDX);
        return;

    case DSP_OP_PAR_SHORT_IMM_NOALU:
        je_mov32_ri(e, JR_RBP, ins->imm);
        je_write_reg5(e, ins->a, JR_RBP, JR_RDX);
        return;

    case DSP_OP_PAR_SHORT_IMM:
        if (ins->alu) je_exec_alu(e, d, ins->alu, need_ccr);
        je_mov32_ri(e, JR_RBP, ins->imm);
        je_write_reg5(e, ins->a, JR_RBP, JR_RDX);
        return;

    case DSP_OP_PAR_IMM24:
        if (ins->alu) je_exec_alu(e, d, ins->alu, need_ccr);
        je_mov32_ri(e, JR_RBP, dsp_ext(d, pc));
        je_write_reg5(e, ins->a, JR_RBP, JR_RDX);
        return;

    case DSP_OP_PAR_AA_NOALU:
    case DSP_OP_PAR_AA_MOVE: {
        unsigned reg5 = ins->a & 0x1Fu;
        bool space_y = (ins->a >> 5) & 1u;
        bool mem_to_reg = (ins->a >> 6) & 1u;
        uint32_t addr = ins->imm; /* 0..63 always in DRAM */
        int32_t ram_off = space_y ? (int32_t)(offsetof(Dsp56300, y) + addr * 4u)
                                  : (int32_t)(offsetof(Dsp56300, x) + addr * 4u);
        if (mem_to_reg) {
            je_load32(e, JR_RBP, JIT_D_REG, ram_off);
            if (ins->alu) je_exec_alu(e, d, ins->alu, need_ccr);
            je_write_reg5(e, reg5, JR_RBP, JR_RDX);
        } else {
            je_read_reg5(e, d, JR_RBP, reg5);
            if (ins->alu) je_exec_alu(e, d, ins->alu, need_ccr);
            je_alu32_ri(e, 4, JR_RBP, 0xFFFFFF);
            if (space_y || addr != DSP_PASS_COUNT_X) {
                je_cmp_mem8_i(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, idle_dirty), 0);
                uint8_t *j_sk = je_jcc_fwd(e, JCC_NE);
                je_mem_disp(e, false, 0x39u, JR_RBP, JIT_D_REG, ram_off);
                uint8_t *j_eq = je_jcc_fwd(e, JCC_E);
                je_mem_disp(e, false, 0xC6u, 0, JIT_D_REG, (int32_t)offsetof(Dsp56300, idle_dirty));
                je_u8(e, 1);
                je_patch(e, j_eq);
                je_patch(e, j_sk);
            }
            je_store32(e, JIT_D_REG, ram_off, JR_RBP);
        }
        return;
    }

    case DSP_OP_PAR_EA_NOALU:
    case DSP_OP_PAR_EA_MOVE: {
        unsigned reg5 = ins->a & 0x1Fu;
        bool space_y = (ins->a >> 5) & 1u;
        bool mem_to_reg = (ins->a >> 6) & 1u;
        uint32_t ext = (ins->words == 2) ? dsp_ext(d, pc) : 0;
        je_eval_ea(e, d, JR_RBP, ins->imm, ext, true);
        if (mem_to_reg) {
            je_mem_read_dyn(e, space_y, JR_RBP, JR_RBP);
            if (ins->alu) je_exec_alu(e, d, ins->alu, need_ccr);
            je_write_reg5(e, reg5, JR_RBP, JR_RDX);
        } else {
            je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ea), JR_RBP);
            je_read_reg5(e, d, JR_RBP, reg5);
            if (ins->alu) je_exec_alu(e, d, ins->alu, need_ccr);
            je_load32(e, JR_RSI, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ea));
            je_mem_write_dyn(e, d, space_y, JR_RSI, JR_RBP, npc, n_consumed);
        }
        return;
    }

    case DSP_OP_PAR_XY_DUAL_NOALU:
    case DSP_OP_PAR_XY_DUAL:
    case DSP_OP_PAR_XY_DUAL_MAC: {
        uint32_t pk = ins->imm;
        unsigned xr = pk & 0xFu;
        unsigned yr = (pk >> 4) & 0xFu;
        unsigned xn = (pk >> 8) & 7u;
        unsigned yn = (pk >> 11) & 7u;
        unsigned xm = (pk >> 14) & 3u;
        unsigned ym = (pk >> 16) & 3u;
        bool rx = (pk >> 18) & 1u;
        bool ry = (pk >> 19) & 1u;

        je_load32(e, JR_R10, JIT_D_REG, (int32_t)(offsetof(Dsp56300, r) + xn * 4u));
        je_load32(e, JR_R11, JIT_D_REG, (int32_t)(offsetof(Dsp56300, r) + yn * 4u));
        je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ax), JR_R10);
        je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ay), JR_R11);

        if (rx) {
            je_mem_read_dyn(e, false, JR_RAX, JR_R10);
        } else {
            je_read_reg5(e, d, JR_RAX, xr);
        }
        je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_vx), JR_RAX);

        if (ry) {
            je_load32(e, JR_R11, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ay));
            je_mem_read_dyn(e, true, JR_RAX, JR_R11);
        } else {
            je_read_reg5(e, d, JR_RAX, yr);
        }
        je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_vy), JR_RAX);

        /* Update R[xn] / R[yn] */
        if (xm == 1) {
            je_agu_add_nreg(e, d, JR_RAX, xn, false);
            je_store32(e, JIT_D_REG, (int32_t)(offsetof(Dsp56300, r) + xn * 4u), JR_RAX);
        } else if (xm == 2 || xm == 3) {
            je_agu_add_imm(e, d, JR_RAX, xn, xm == 2 ? -1 : 1);
            je_store32(e, JIT_D_REG, (int32_t)(offsetof(Dsp56300, r) + xn * 4u), JR_RAX);
        }
        if (ym == 1) {
            je_agu_add_nreg(e, d, JR_RAX, yn, false);
            je_store32(e, JIT_D_REG, (int32_t)(offsetof(Dsp56300, r) + yn * 4u), JR_RAX);
        } else if (ym == 2 || ym == 3) {
            je_agu_add_imm(e, d, JR_RAX, yn, ym == 2 ? -1 : 1);
            je_store32(e, JIT_D_REG, (int32_t)(offsetof(Dsp56300, r) + yn * 4u), JR_RAX);
        }

        if (ins->kind != DSP_OP_PAR_XY_DUAL_NOALU && ins->alu) {
            je_exec_alu(e, d, ins->alu, need_ccr);
        }

        if (rx) {
            je_load32(e, JR_RBP, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_vx));
            je_write_reg5(e, xr, JR_RBP, JR_RDX);
        } else {
            je_load32(e, JR_RSI, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ax));
            je_load32(e, JR_RBP, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_vx));
            je_mem_write_dyn(e, d, false, JR_RSI, JR_RBP, npc, n_consumed);
        }
        if (ry) {
            je_load32(e, JR_RBP, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_vy));
            je_write_reg5(e, yr, JR_RBP, JR_RDX);
        } else {
            je_load32(e, JR_RSI, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ay));
            je_load32(e, JR_RBP, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_vy));
            je_mem_write_dyn(e, d, true, JR_RSI, JR_RBP, npc, n_consumed);
        }
        return;
    }

    case DSP_OP_PAR_CLASS1: {
        uint32_t pk = ins->imm;
        unsigned memory_reg = pk & 0x1Fu;
        unsigned acc_reg = (pk >> 5) & 0x1Fu;
        unsigned input_reg = (pk >> 10) & 0x1Fu;
        unsigned ea = (pk >> 15) & 0x3Fu;
        bool space_y = (pk >> 21) & 1u;
        bool read = (pk >> 22) & 1u;
        uint32_t ext = (ins->words == 2) ? dsp_ext(d, pc) : 0;

        je_eval_ea(e, d, JR_RBP, ea, ext, true);
        je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ea), JR_RBP);
        if (read) {
            if (ea == 0x34u) {
                je_mov32_ri(e, JR_RAX, ext & DSP_MASK24);
            } else {
                je_mem_read_dyn(e, space_y, JR_RAX, JR_RBP);
            }
        } else {
            je_read_reg6_fast(e, d, JR_RAX, memory_reg);
        }
        je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_vx), JR_RAX);
        je_read_reg6_fast(e, d, JR_RBP, acc_reg);
        je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_vy), JR_RBP);

        if (ins->alu) {
            je_exec_alu(e, d, ins->alu, need_ccr);
        }

        je_load32(e, JR_RBP, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_vy));
        je_write_reg6_fast(e, input_reg, JR_RBP, JR_RDX);
        if (read) {
            je_load32(e, JR_RBP, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_vx));
            je_write_reg6_fast(e, memory_reg, JR_RBP, JR_RDX);
        } else {
            je_load32(e, JR_RSI, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ea));
            je_load32(e, JR_RBP, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_vx));
            je_mem_write_dyn(e, d, space_y, JR_RSI, JR_RBP, npc, n_consumed);
        }
        return;
    }

    case DSP_OP_PAR_IFCC: {
        uint8_t *j_false = je_eval_cc_branch_false(e, ins->a & 0xFu);
        bool update_sr = (ins->a & 0x10u) != 0;
        if (!update_sr) {
            je_load32(e, JR_RAX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr));
            je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_sr), JR_RAX);
        }
        if (ins->alu) {
            je_exec_alu(e, d, ins->alu, update_sr ? need_ccr : false);
        }
        if (!update_sr) {
            je_load32(e, JR_RAX, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_sr));
            je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr), JR_RAX);
        }
        je_patch(e, j_false);
        return;
    }

    case DSP_OP_TCC: {
        uint8_t *j_false = je_eval_cc_branch_false(e, ins->a & 0xFu);
        uint32_t op = ins->imm;
        if (!(ins->a & 0x10u)) {
            unsigned src = (op >> 4) & 7u;
            int32_t dst_off = (op & 8u) ? (int32_t)offsetof(Dsp56300, b)
                                        : (int32_t)offsetof(Dsp56300, a);
            if (src < 4u) {
                int32_t src_off = (op & 8u) ? (int32_t)offsetof(Dsp56300, a)
                                            : (int32_t)offsetof(Dsp56300, b);
                je_load64(e, JR_RAX, JIT_D_REG, src_off);
                je_store64(e, JIT_D_REG, dst_off, JR_RAX);
            } else {
                static const uint8_t src_xy[4] = { 0, 2, 1, 3 };
                je_load32(e, JR_RAX, JIT_D_REG,
                          (int32_t)(offsetof(Dsp56300, xy) + src_xy[src - 4u] * 4u));
                je_shift_imm(e, true, 4, JR_RAX, 40);
                je_shift_imm(e, true, 7, JR_RAX, 16);
                je_mov64_ri(e, JR_RCX, DSP_MASK56);
                je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
                je_store64(e, JIT_D_REG, dst_off, JR_RAX);
            }
        }
        if (ins->a & 0x20u) {
            je_load32(e, JR_RAX, JIT_D_REG, (int32_t)(offsetof(Dsp56300, r) + ((op >> 8) & 7u) * 4u));
            je_store32(e, JIT_D_REG, (int32_t)(offsetof(Dsp56300, r) + (op & 7u) * 4u), JR_RAX);
        }
        je_patch(e, j_false);
        return;
    }

    case DSP_OP_IMM_ALU_01: {
        int32_t dst_off = (ins->a & 8u) ? (int32_t)offsetof(Dsp56300, b)
                                        : (int32_t)offsetof(Dsp56300, a);
        uint32_t imm = (ins->words == 2) ? dsp_ext(d, pc) : ins->imm;
        unsigned kind = ins->a & 7u;
        uint64_t imm56 = (((uint64_t)((imm & 0x800000u) ? 0xFFULL : 0x00ULL) << 48) |
                          ((uint64_t)(imm & DSP_MASK24) << 24)) & DSP_MASK56;

        if (kind == 0 || kind == 4 || kind == 5) {
            je_mov64_ri(e, JR_RDX, imm56);
            je_load64(e, JR_RAX, JIT_D_REG, dst_off);
            if (kind == 5) {
                /* CMP: c = (*dst < imm56) */
                je_rr(e, true, 0x39u, JR_RDX, JR_RAX);
                je_rex(e, false, 0, 0, JR_R9); je_u8(e, 0x0Fu); je_u8(e, 0x92u); je_modrm(e, 3, 0, JR_R9); /* setb r9b */
                je_rr(e, true, 0x29u, JR_RDX, JR_RAX);
                je_set_ccr56(e, d, JR_RAX, -1, JR_R9);
            } else {
                je_rr(e, true, (kind == 0) ? 0x01u : 0x29u, JR_RDX, JR_RAX);
                je_mov64_ri(e, JR_RCX, DSP_MASK56);
                je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
                je_store64(e, JIT_D_REG, dst_off, JR_RAX);
                if (need_ccr) {
                    je_set_ccr56(e, d, JR_RAX, 0, -1);
                }
            }
        } else if (kind == 2 || kind == 3 || kind == 6) {
            je_load64(e, JR_RAX, JIT_D_REG, dst_off);
            je_mov_rr(e, true, JR_RDX, JR_RAX);
            je_shift_imm(e, true, 5, JR_RDX, 24);
            je_alu32_ri(e, 4, JR_RDX, 0xFFFFFF);
            if (kind == 2) je_alu32_ri(e, 1, JR_RDX, (int32_t)(imm & 0xFFFFFFu));
            else if (kind == 3) je_alu32_ri(e, 6, JR_RDX, (int32_t)(imm & 0xFFFFFFu));
            else je_alu32_ri(e, 4, JR_RDX, (int32_t)(imm & 0xFFFFFFu));
            je_alu32_ri(e, 4, JR_RDX, 0xFFFFFF);
            je_mov_rr(e, true, JR_RCX, JR_RDX);
            je_shift_imm(e, true, 4, JR_RCX, 24);
            je_mov64_ri(e, JR_R8, ~0xFFFFFF000000ULL);
            je_rr(e, true, 0x21u, JR_R8, JR_RAX);
            je_rr(e, true, 0x09u, JR_RCX, JR_RAX);
            je_store64(e, JIT_D_REG, dst_off, JR_RAX);
            if (need_ccr) {
                je_set_ccr_logic(e, d, JR_RDX);
            }
        }
        return;
    }

    case DSP_OP_SHIFT56: {
        bool left = (ins->a >> 2) & 1u;
        int32_t src_off = (ins->a & 2u) ? (int32_t)offsetof(Dsp56300, b)
                                        : (int32_t)offsetof(Dsp56300, a);
        int32_t dst_off = (ins->a & 1u) ? (int32_t)offsetof(Dsp56300, b)
                                        : (int32_t)offsetof(Dsp56300, a);
        unsigned n = ins->imm & 0x3Fu;
        je_load64(e, JR_RAX, JIT_D_REG, src_off);
        if (n == 0) {
            je_store64(e, JIT_D_REG, dst_off, JR_RAX);
            if (need_ccr) {
                je_load32(e, JR_R9, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr));
                je_set_ccr56(e, d, JR_RAX, -1, JR_R9);
            }
            return;
        }
        if (left) {
            je_mov_rr(e, true, JR_R8, JR_RAX); /* save value */
            if (n <= 56) {
                je_mov_rr(e, true, JR_R9, JR_RAX);
                if (56 - n > 0) je_shift_imm(e, true, 5, JR_R9, (uint8_t)(56 - n));
                je_alu32_ri(e, 4, JR_R9, 1); /* SR_C */
            } else {
                je_rr(e, false, 0x31u, JR_R9, JR_R9);
            }
            if (n < 56) {
                je_shift_imm(e, true, 4, JR_RAX, (uint8_t)n);
                je_mov64_ri(e, JR_RCX, DSP_MASK56);
                je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
            } else {
                je_mov32_ri(e, JR_RAX, 0);
            }
            je_store64(e, JIT_D_REG, dst_off, JR_RAX);
            /* Compute ovf = (sext56(result) >> n) != sext56(value) because SR_L is sticky! */
            je_mov_rr(e, true, JR_RCX, JR_RAX);
            je_shift_imm(e, true, 4, JR_RCX, 8);
            je_shift_imm(e, true, 7, JR_RCX, 8);
            je_shift_imm(e, true, 7, JR_RCX, (uint8_t)n);
            je_shift_imm(e, true, 4, JR_R8, 8);
            je_shift_imm(e, true, 7, JR_R8, 8);
            je_rr(e, true, 0x39u, JR_R8, JR_RCX);
            uint8_t *j_noovf = je_jcc_fwd(e, JCC_E);
            je_alu32_ri(e, 1, JR_R9, SR_V | SR_L);
            je_patch(e, j_noovf);
            je_mov_rr(e, true, JR_RCX, JR_RAX);
            je_mov_rr(e, false, JR_RDX, JR_R9);
            je_call_sub(e, d->jit.sub_ccr56);
        } else {
            if (n <= 56) {
                je_mov_rr(e, true, JR_R9, JR_RAX);
                if (n > 1) je_shift_imm(e, true, 5, JR_R9, (uint8_t)(n - 1));
                je_alu32_ri(e, 4, JR_R9, 1);
            } else {
                je_rr(e, false, 0x31u, JR_R9, JR_R9);
            }
            je_shift_imm(e, true, 4, JR_RAX, 8);
            je_shift_imm(e, true, 7, JR_RAX, (uint8_t)((8 + n) > 63 ? 63 : (8 + n)));
            je_mov64_ri(e, JR_RCX, DSP_MASK56);
            je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
            je_store64(e, JIT_D_REG, dst_off, JR_RAX);
            if (need_ccr) {
                je_set_ccr56(e, d, JR_RAX, -1, JR_R9);
            }
        }
        return;
    }

    case DSP_OP_BIT_OP: {
        uint8_t mode = ins->a & 7u;
        bool space_y = (ins->a >> 3) & 1u;
        bool bit_set_cond = (ins->a >> 4) & 1u;
        uint8_t subop = (ins->a >> 6) & 3u;
        if (mode == 0 || mode == 2) {
            uint32_t addr = (mode == 0 ? 0xFFFF80u : 0xFFFFC0u) + ins->alu;
            je_emit_io_read_const(e, d, space_y, addr, JR_RAX);
        } else if (mode == 1) {
            je_read_reg6_fast(e, d, JR_RAX, ins->alu);
        } else if (mode == 3) {
            uint32_t ext = (ins->words == 2) ? dsp_ext(d, pc) : 0;
            je_eval_ea(e, d, JR_RBP, ins->alu, ext, true);
            je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ea), JR_RBP);
            je_mem_read_dyn(e, space_y, JR_RAX, JR_RBP);
        } else {
            uint32_t addr = ins->alu;
            int32_t ram_off = space_y ? (int32_t)(offsetof(Dsp56300, y) + addr * 4u)
                                      : (int32_t)(offsetof(Dsp56300, x) + addr * 4u);
            je_load32(e, JR_RAX, JIT_D_REG, ram_off);
        }
        je_mov_rr(e, false, JR_R9, JR_RAX); /* save val */
        je_alu32_ri(e, 4, JR_RAX, (int32_t)ins->imm);
        je_rex(e, false, 0, 0, JR_RDX); je_u8(e, 0x0Fu); je_u8(e, 0x95u); je_modrm(e, 3, 0, JR_RDX);
        je_alu32_ri(e, 4, JR_RDX, 1);
        je_load32(e, JR_RAX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr));
        je_alu32_ri(e, 4, JR_RAX, ~(int32_t)SR_C);
        je_rr(e, false, 0x09u, JR_RDX, JR_RAX);
        je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr), JR_RAX);
        if (subop != 2) {
            if (subop == 1) {
                je_alu32_ri(e, 6, JR_R9, (int32_t)ins->imm); /* xor val, mask */
            } else if (bit_set_cond) {
                je_alu32_ri(e, 1, JR_R9, (int32_t)ins->imm); /* or val, mask */
            } else {
                je_alu32_ri(e, 4, JR_R9, ~(int32_t)ins->imm); /* and val, ~mask */
            }
            if (mode == 1) {
                je_write_reg6_fast(e, ins->alu, JR_R9, JR_RDX);
            } else if (mode == 0 || mode == 2) {
                uint32_t addr = (mode == 0 ? 0xFFFF80u : 0xFFFFC0u) + ins->alu;
                je_mov32_ri(e, JR_RSI, addr);
                je_mem_write_dyn(e, d, space_y, JR_RSI, JR_R9, npc, n_consumed);
            } else if (mode == 3) {
                je_load32(e, JR_RSI, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ea));
                je_mem_write_dyn(e, d, space_y, JR_RSI, JR_R9, npc, n_consumed);
            } else {
                uint32_t addr = ins->alu;
                int32_t ram_off = space_y ? (int32_t)(offsetof(Dsp56300, y) + addr * 4u)
                                          : (int32_t)(offsetof(Dsp56300, x) + addr * 4u);
                je_alu32_ri(e, 4, JR_R9, 0xFFFFFF);
                je_cmp_mem8_i(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, idle_dirty), 0);
                uint8_t *j_sk = je_jcc_fwd(e, JCC_NE);
                je_mem_disp(e, false, 0x39u, JR_R9, JIT_D_REG, ram_off);
                uint8_t *j_eq = je_jcc_fwd(e, JCC_E);
                je_mem_disp(e, false, 0xC6u, 0, JIT_D_REG, (int32_t)offsetof(Dsp56300, idle_dirty));
                je_u8(e, 1);
                je_patch(e, j_eq);
                je_patch(e, j_sk);
                je_store32(e, JIT_D_REG, ram_off, JR_R9);
            }
        }
        return;
    }

    case DSP_OP_MOVEC_05_IMM8:
        je_mov32_ri(e, JR_RBP, ins->imm);
        je_write_reg6_fast(e, ins->a, JR_RBP, JR_RDX);
        return;

    case DSP_OP_MOVEC_05_IMM24:
        je_mov32_ri(e, JR_RBP, dsp_ext(d, pc));
        je_write_reg6_fast(e, ins->a, JR_RBP, JR_RDX);
        return;

    case DSP_OP_MOVEC_05_MEM: {
        bool ea_mode = ins->alu & 1u;
        bool w = (ins->alu >> 1) & 1u;
        bool space_y = (ins->alu >> 2) & 1u;
        uint32_t ext = (ins->words == 2) ? dsp_ext(d, pc) : 0;
        if (ea_mode) {
            je_eval_ea(e, d, JR_RBP, ins->imm, ext, true);
        } else {
            je_mov32_ri(e, JR_RBP, ins->imm);
        }
        if (w) {
            je_mem_read_dyn(e, space_y, JR_RBP, JR_RBP);
            je_write_reg6_fast(e, ins->a, JR_RBP, JR_RDX);
        } else {
            je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ea), JR_RBP);
            je_read_reg6_fast(e, d, JR_RBP, ins->a);
            je_load32(e, JR_RSI, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ea));
            je_mem_write_dyn(e, d, space_y, JR_RSI, JR_RBP, npc, n_consumed);
        }
        return;
    }

    case DSP_OP_MOVEP_LOW: {
        bool write = (ins->alu >> 1) & 1u;
        bool space_x = ins->alu & 1u;
        if (write) {
            je_read_reg6_fast(e, d, JR_RBP, ins->a);
            je_mov32_ri(e, JR_RSI, ins->imm);
            je_mem_write_dyn(e, d, !space_x, JR_RSI, JR_RBP, npc, n_consumed);
        } else {
            je_emit_io_read_const(e, d, !space_x, ins->imm, JR_RAX);
            je_write_reg6_fast(e, ins->a, JR_RAX, JR_RDX);
        }
        return;
    }

    case DSP_OP_MOVEC_RR: {
        unsigned control = ins->imm & 0x3Fu;
        if (ins->imm & 0x100u) {
            je_read_reg6_fast(e, d, JR_RBP, ins->a);
            je_write_reg6_fast(e, control, JR_RBP, JR_RDX);
        } else {
            je_read_reg6_fast(e, d, JR_RBP, control);
            je_write_reg6_fast(e, ins->a, JR_RBP, JR_RDX);
        }
        return;
    }

    case DSP_OP_MOVEP_MEM: {
        bool space_y = (ins->a >> 7) & 1u;
        if (ins->alu & 2u) {
            je_mov32_ri(e, JR_RSI, ins->imm);
            je_mov32_ri(e, JR_RBP, dsp_ext(d, pc));
            je_mem_write_dyn(e, d, space_y, JR_RSI, JR_RBP, npc, n_consumed);
        } else {
            bool w = (ins->a >> 6) & 1u;
            bool ea_y = (ins->alu & 1u) != 0;
            uint32_t ext = (ins->words == 2) ? dsp_ext(d, pc) : 0;
            je_eval_ea(e, d, JR_RBP, ins->a & 0x3Fu, ext, true);
            if (w) {
                je_mem_read_dyn(e, ea_y, JR_RBP, JR_RBP);
                je_mov32_ri(e, JR_RSI, ins->imm);
                je_mem_write_dyn(e, d, space_y, JR_RSI, JR_RBP, npc, n_consumed);
            } else {
                je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ea), JR_RBP);
                je_emit_io_read_const(e, d, space_y, ins->imm, JR_RBP);
                je_load32(e, JR_RSI, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ea));
                je_mem_write_dyn(e, d, ea_y, JR_RSI, JR_RBP, npc, n_consumed);
            }
        }
        return;
    }

    case DSP_OP_MOVE_DISP7: {
        unsigned rn = ins->a & 7u;
        unsigned reg = (ins->a >> 3) & 0xFu;
        bool space_y = (ins->alu & 1u) != 0;
        bool w = ((ins->alu >> 1) & 1u) != 0;
        je_load32(e, JR_RSI, JIT_D_REG, (int32_t)(offsetof(Dsp56300, r) + rn * 4u));
        if ((int32_t)ins->imm != 0) {
            je_alu32_ri(e, 0, JR_RSI, (int32_t)ins->imm);
        }
        je_alu32_ri(e, 4, JR_RSI, 0xFFFFFF);
        if (w) {
            je_mem_read_dyn(e, space_y, JR_RBP, JR_RSI);
            je_write_reg6_fast(e, reg, JR_RBP, JR_RDX);
        } else {
            je_store32(e, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ea), JR_RSI);
            je_read_reg6_fast(e, d, JR_RBP, reg);
            je_load32(e, JR_RSI, JIT_D_REG, (int32_t)offsetof(Dsp56300, jit.tmp_ea));
            je_mem_write_dyn(e, d, space_y, JR_RSI, JR_RBP, npc, n_consumed);
        }
        return;
    }

    case DSP_OP_MPY_IMM: {
        unsigned n = ins->imm & 0x1Fu;
        unsigned src_reg = (ins->imm >> 5) & 0x3Fu;
        int32_t dst_off = (ins->a & 8u) ? (int32_t)offsetof(Dsp56300, b)
                                        : (int32_t)offsetof(Dsp56300, a);
        je_load32(e, JR_RAX, JIT_D_REG, (int32_t)(offsetof(Dsp56300, xy) + (src_reg - 4u) * 4u));
        je_shift_imm(e, true, 4, JR_RAX, 40);
        je_shift_imm(e, true, 7, JR_RAX, 16);
        if (n > 0) je_shift_imm(e, true, 7, JR_RAX, (uint8_t)n);
        if (ins->a & 4u) {
            je_rex(e, true, 0, 0, JR_RAX); je_u8(e, 0xF7u); je_modrm(e, 3, 3, JR_RAX);
        }
        if (ins->a & 2u) {
            je_load64(e, JR_RDX, JIT_D_REG, dst_off);
            je_shift_imm(e, true, 4, JR_RDX, 8);
            je_shift_imm(e, true, 7, JR_RDX, 8);
            je_rr(e, true, 0x01u, JR_RDX, JR_RAX);
        }
        if (ins->a & 1u) {
            je_mov64_ri(e, JR_RCX, 0xFFFFFFULL);
            je_rr(e, true, 0x21u, JR_RAX, JR_RCX);
            je_mov32_ri(e, JR_RDX, 0x800000);
            je_rr(e, true, 0x39u, JR_RDX, JR_RCX);
            uint8_t *j_gt = je_jcc_fwd(e, JCC_A);
            uint8_t *j_lt = je_jcc_fwd(e, JCC_B);
            je_mov_rr(e, true, JR_RDX, JR_RAX);
            je_shift_imm(e, true, 5, JR_RDX, 24);
            je_alu32_ri(e, 4, JR_RDX, 1);
            uint8_t *j_nr = je_jcc_fwd(e, JCC_E);
            je_patch(e, j_gt);
            je_mov32_ri(e, JR_RDX, 0x1000000);
            je_rr(e, true, 0x01u, JR_RDX, JR_RAX);
            je_patch(e, j_lt);
            je_patch(e, j_nr);
            je_mov64_ri(e, JR_RCX, ~0xFFFFFFULL);
            je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
        }
        je_mov64_ri(e, JR_RCX, DSP_MASK56);
        je_rr(e, true, 0x21u, JR_RCX, JR_RAX);
        je_store64(e, JIT_D_REG, dst_off, JR_RAX);
        if (need_ccr) {
            je_set_ccr56(e, d, JR_RAX, 0, -1);
        }
        return;
    }

    default:
        return;
    }
}

static inline DspInsn *jit_get_insn(Dsp56300 *d, uint32_t pc)
{
    DspInsn *ins = &d->icache[pc];
    /*
     * A slot the interpreter has not decoded points at its decoder (or at
     * nothing, before the interpreter first ran); decode it here and leave
     * the handler for the interpreter to fill in when it runs it.
     */
#ifdef DSP_TEST_COMMON
    if (ins->handler == NULL || ins->handler == d->decode_handler || ins->op != d->p[pc]) {
#else
    if (ins->handler == NULL || ins->handler == d->decode_handler) {
#endif
        return dsp_icache_decode(d, pc, d->p[pc]);
    }
    return ins;
}

/* Compile a basic block starting at `pc0` */
static void *dsp_jit_compile_block(Dsp56300 *d, uint32_t pc0)
{
    if (d->jit.used + 16384u > d->jit.cap) {
        dsp_jit_flush(d);
    }

    DspInsn *ins0 = jit_get_insn(d, pc0);

    JitEmit e = {
        .cur = d->jit.code + d->jit.used,
        .end = d->jit.code + d->jit.cap,
        .overflow = false,
    };
    uint8_t *entry = e.cur;

    /* Scan block: collect up to DSP_JIT_BLOCK_MAX native linear ops, plus optional 1 term op */
    const DspInsn *seq[DSP_JIT_BLOCK_MAX];
    uint32_t pcs[DSP_JIT_BLOCK_MAX];
    unsigned count = 0;
    uint32_t cur = pc0;

    while (count < DSP_JIT_BLOCK_MAX && cur < DSP_PRAM_SIZE) {
        DspInsn *ins = jit_get_insn(d, cur);
        if (!jit_is_native_linear_op(d, cur, ins)) {
            break;
        }
        seq[count] = ins;
        pcs[count] = cur;
        count++;
        cur += ins->words;
    }

    const DspInsn *term = NULL;
    uint32_t term_pc = cur;
    if (count < DSP_JIT_BLOCK_MAX && cur < DSP_PRAM_SIZE) {
        DspInsn *ins = jit_get_insn(d, cur);
        if (jit_is_native_term_op(d, cur, ins)) {
            term = ins;
            cur += ins->words;
        }
    }

    /* If even the first op is cold/idle_pc, compile a 1-insn cold wrapper block! */
    if (count == 0 && term == NULL) {
#ifdef DSP_TEST_COMMON
        for (uint32_t u = pc0; u < pc0 + ins0->words; u++) {
            je_cmp_mem32_i(&e, JIT_D_REG, (int32_t)(offsetof(Dsp56300, p) + u * 4u),
                           (int32_t)d->p[u]);
            uint8_t *j_ok = je_jcc_fwd(&e, JCC_E);
            je_mov32_ri(&e, JR_RAX, pc0);
            je_jmp_target(&e, d->jit.stub_compile);
            je_patch(&e, j_ok);
        }
#endif
        if (pc0 == d->idle_pc && d->idle_pc) {
            je_mov32_ri(&e, JR_RAX, pc0);
            je_jmp_target(&e, d->jit.exit_slow);
        } else {
            /* Entry guard: if budget < 1 || loop_trig == pc0 + ins0->words -> exit_slow */
            je_alu32_ri(&e, 7, JIT_BUDGET_REG, 1);
            uint8_t *j_slow1 = je_jcc_fwd(&e, JCC_L);
            je_mov32_ri(&e, JR_RAX, pc0 + ins0->words);
            je_rr(&e, false, 0x39u, JIT_LTRIG_REG, JR_RAX);
            uint8_t *j_slow2 = je_jcc_fwd(&e, JCC_E);

            je_mov_rr(&e, true, JR_RDI, JIT_D_REG);
            je_mov64_ri(&e, JR_RSI, (uint64_t)(uintptr_t)ins0);
            je_mov32_ri(&e, JR_RDX, pc0);
            je_call_c(&e, (const void *)jit_c_step_cold);
            /* If bit 63 set -> halt(false) */
            je_mov_rr(&e, true, JR_RCX, JR_RAX);
            je_shift_imm(&e, true, 5, JR_RCX, 63);
            uint8_t *j_halt = je_jcc_fwd(&e, JCC_NE);
            /* Update loop_trig (cold op may alter DO/REP/SR) */
            /* check halted/wait/stop */
            je_mov_rr(&e, true, JR_RBP, JR_RAX); /* save next_pc */
            je_load8_z(&e, JR_RCX, JIT_D_REG, (int32_t)offsetof(Dsp56300, halted));
            je_load8_z(&e, JR_RDX, JIT_D_REG, (int32_t)offsetof(Dsp56300, wait_mode));
            je_rr(&e, false, 0x09u, JR_RDX, JR_RCX);
            je_load8_z(&e, JR_RDX, JIT_D_REG, (int32_t)offsetof(Dsp56300, stop_mode));
            je_rr(&e, false, 0x09u, JR_RDX, JR_RCX);
            je_u8(&e, 0x85u); je_modrm(&e, 3, JR_RCX, JR_RCX);
            uint8_t *j_hws = je_jcc_fwd(&e, JCC_NE);

            je_alu32_ri(&e, 5, JIT_BUDGET_REG, 1); /* --budget */
            /* Recompute loop_trig = rep_remaining ? (rep_pc+1) : ((sr&SR_LF)?(la+1):-1) */
            je_load32(&e, JR_RAX, JIT_D_REG, (int32_t)offsetof(Dsp56300, rep_remaining));
            je_u8(&e, 0x85u); je_modrm(&e, 3, JR_RAX, JR_RAX);
            uint8_t *j_norep = je_jcc_fwd(&e, JCC_E);
            je_load32(&e, JIT_LTRIG_REG, JIT_D_REG, (int32_t)offsetof(Dsp56300, rep_pc));
            je_alu32_ri(&e, 0, JIT_LTRIG_REG, 1);
            uint8_t *j_lt_done = je_jmp_fwd(&e);
            je_patch(&e, j_norep);
            je_load32(&e, JR_RAX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr));
            je_alu32_ri(&e, 4, JR_RAX, SR_LF);
            uint8_t *j_nolf = je_jcc_fwd(&e, JCC_E);
            je_load32(&e, JIT_LTRIG_REG, JIT_D_REG, (int32_t)offsetof(Dsp56300, la));
            je_alu32_ri(&e, 0, JIT_LTRIG_REG, 1);
            uint8_t *j_lt_done2 = je_jmp_fwd(&e);
            je_patch(&e, j_nolf);
            je_mov32_ri(&e, JIT_LTRIG_REG, 0xFFFFFFFFu);
            je_patch(&e, j_lt_done);
            je_patch(&e, j_lt_done2);

            /* yield_requested && stop_sp < 0 -> budget=0 / done */
            je_cmp_mem8_i(&e, JIT_D_REG, (int32_t)offsetof(Dsp56300, yield_requested), 0);
            uint8_t *j_ny = je_jcc_fwd(&e, JCC_E);
            je_alu32_ri(&e, 7, JIT_STOPSP_REG, 0);
            uint8_t *j_yirq = je_jcc_fwd(&e, JCC_GE);
            je_mov_rr(&e, false, JR_RAX, JR_RBP);
            je_jmp_target(&e, d->jit.exit_done);
            je_patch(&e, j_ny);
            je_patch(&e, j_yirq);

            /* stop_sp >= 0 && sp == stop_sp -> done */
            je_load32(&e, JR_RAX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sp));
            je_rr(&e, false, 0x39u, JIT_STOPSP_REG, JR_RAX);
            uint8_t *j_sp = je_jcc_fwd(&e, JCC_E);

            je_alu32_ri(&e, 7, JIT_BUDGET_REG, 0);
            uint8_t *j_b0 = je_jcc_fwd(&e, JCC_LE);
            /* Dispatch next_pc (in rbp) */
            je_mov_rr(&e, false, JR_RAX, JR_RBP);
            je_alu32_ri(&e, 7, JR_RAX, DSP_PRAM_SIZE);
            uint8_t *j_oob = je_jcc_fwd(&e, JCC_AE);
            je_rex(&e, false, 0, JR_RAX, JIT_TBL_REG);
            je_u8(&e, 0xFFu); je_modrm(&e, 0, 4, 4); je_sib(&e, 3, JR_RAX, JIT_TBL_REG);
            je_patch(&e, j_oob);
            je_jmp_target(&e, d->jit.exit_slow);

            je_patch(&e, j_hws);
            je_patch(&e, j_sp);
            je_patch(&e, j_b0);
            je_mov_rr(&e, false, JR_RAX, JR_RBP);
            je_jmp_target(&e, d->jit.exit_done);

            je_patch(&e, j_halt);
            /* The cold step left d->pc where the interpreter leaves it
             * (DSP_BOOT_ROM for a jump into the boot ROM). */
            je_load32(&e, JR_RAX, JIT_D_REG, (int32_t)offsetof(Dsp56300, pc));
            je_jmp_target(&e, d->jit.exit_halt);

            je_patch(&e, j_slow1);
            je_patch(&e, j_slow2);
            je_mov32_ri(&e, JR_RAX, pc0);
            je_jmp_target(&e, d->jit.exit_slow);
        }
    } else {
        int total_insns = (int)count + (term ? 1 : 0);
        uint32_t pc_end = cur; /* pc after last insn in block */

        /* Compute liveness of CCR across seq[0..count-1] (live-out at all exits except RTI) */
        bool need_ccr[DSP_JIT_BLOCK_MAX];
        bool live = !term || term->kind != DSP_OP_RTI;
        for (int i = (int)count - 1; i >= 0; i--) {
            need_ccr[i] = live;
            if (jit_reads_ccr(seq[i])) {
                live = true;
            } else if (jit_clobbers_all_ccr(seq[i])) {
                live = false;
            }
        }

#ifdef DSP_TEST_COMMON
        /* Verify P-RAM unmodified since compile in unit tests */
        for (uint32_t u = pc0; u < pc_end; u++) {
            je_cmp_mem32_i(&e, JIT_D_REG, (int32_t)(offsetof(Dsp56300, p) + u * 4u),
                           (int32_t)d->p[u]);
            uint8_t *j_ok = je_jcc_fwd(&e, JCC_E);
            je_mov32_ri(&e, JR_RAX, pc0);
            je_jmp_target(&e, d->jit.stub_compile);
            je_patch(&e, j_ok);
        }
#endif

        /* Entry guards: budget >= total_insns AND loop_trig not in [pc0+1 .. pc_end] */
        je_alu32_ri(&e, 7, JIT_BUDGET_REG, total_insns);
        uint8_t *j_guard1 = je_jcc_fwd(&e, JCC_L);
        /* Check (uint32_t)(loop_trig - (pc0 + 1)) <= (pc_end - pc0 - 1) */
        je_mov_rr(&e, false, JR_RAX, JIT_LTRIG_REG);
        je_alu32_ri(&e, 5, JR_RAX, (int32_t)(pc0 + 1u));
        je_alu32_ri(&e, 7, JR_RAX, (int32_t)(pc_end - pc0 - 1u));
        uint8_t *j_guard2 = je_jcc_fwd(&e, JCC_BE);

        /* Emit linear instructions */
        for (unsigned i = 0; i < count; i++) {
            je_emit_linear_op(&e, d, seq[i], pcs[i], need_ccr[i], (int)(i + 1u));
        }

        /* Budget decrement (once per block!) */
        je_alu32_ri(&e, 5, JIT_BUDGET_REG, total_insns);

        if (!term) {
            je_alu32_ri(&e, 7, JIT_BUDGET_REG, 0);
            uint8_t *j_done = je_jcc_fwd(&e, JCC_LE);
            je_dispatch_pc(&e, d, pc_end);
            je_patch(&e, j_done);
            je_mov32_ri(&e, JR_RAX, pc_end);
            je_jmp_target(&e, d->jit.exit_done);
        } else if (term->kind == DSP_OP_JMP12) {
            je_alu32_ri(&e, 7, JIT_BUDGET_REG, 0);
            uint8_t *j_done = je_jcc_fwd(&e, JCC_LE);
            je_dispatch_pc(&e, d, term->imm);
            je_patch(&e, j_done);
            je_mov32_ri(&e, JR_RAX, term->imm);
            je_jmp_target(&e, d->jit.exit_done);
        } else if (term->kind == DSP_OP_JSR12) {
            /* stack_push(term_pc + 1, d->sr) */
            je_load32(&e, JR_RCX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sp));
            je_mov_rr(&e, false, JR_RAX, JR_RCX);
            je_alu32_ri(&e, 0, JR_RAX, 1);
            je_alu32_ri(&e, 4, JR_RAX, 0xF); /* idx = (sp+1)&15 */
            je_alu32_ri(&e, 4, JR_RCX, ~0xF);
            je_rr(&e, false, 0x09u, JR_RAX, JR_RCX);
            je_store32(&e, JIT_D_REG, (int32_t)offsetof(Dsp56300, sp), JR_RCX);
            je_mov32_ri(&e, JR_RDX, (term_pc + 1u) & DSP_MASK24);
            je_mem_sib4(&e, false, 0x89u, JR_RDX, JIT_D_REG, JR_RAX, 2,
                        (int32_t)offsetof(Dsp56300, ssh));
            je_load32(&e, JR_RDX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr));
            je_alu32_ri(&e, 4, JR_RDX, 0xFFFFFF);
            je_mem_sib4(&e, false, 0x89u, JR_RDX, JIT_D_REG, JR_RAX, 2,
                        (int32_t)offsetof(Dsp56300, ssl));

            je_alu32_ri(&e, 7, JIT_BUDGET_REG, 0);
            uint8_t *j_done = je_jcc_fwd(&e, JCC_LE);
            je_dispatch_pc(&e, d, term->imm);
            je_patch(&e, j_done);
            je_mov32_ri(&e, JR_RAX, term->imm);
            je_jmp_target(&e, d->jit.exit_done);
        } else if (term->kind == DSP_OP_RTS || term->kind == DSP_OP_RTI) {
            /* stack_pop(h, l) */
            je_load32(&e, JR_RCX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sp));
            je_mov_rr(&e, false, JR_RAX, JR_RCX);
            je_alu32_ri(&e, 4, JR_RAX, 0xF); /* idx = sp & 15 */
            je_mem_sib4(&e, false, 0x8Bu, JR_RBP, JIT_D_REG, JR_RAX, 2,
                        (int32_t)offsetof(Dsp56300, ssh));
            je_alu32_ri(&e, 4, JR_RBP, 0xFFFFFF); /* h & DSP_MASK24 */
            if (term->kind == DSP_OP_RTI) {
                je_mem_sib4(&e, false, 0x8Bu, JR_RDX, JIT_D_REG, JR_RAX, 2,
                            (int32_t)offsetof(Dsp56300, ssl));
                je_alu32_ri(&e, 4, JR_RDX, 0xFFFFFF);
                je_store32(&e, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr), JR_RDX);
            }
            je_alu32_ri(&e, 5, JR_RAX, 1);
            je_alu32_ri(&e, 4, JR_RAX, 0xF);
            je_alu32_ri(&e, 4, JR_RCX, ~0xF);
            je_rr(&e, false, 0x09u, JR_RAX, JR_RCX);
            je_store32(&e, JIT_D_REG, (int32_t)offsetof(Dsp56300, sp), JR_RCX);
            if (term->kind == DSP_OP_RTI) {
                /* RTI may restore SR_LF: recompute loop_trig (in R13) */
                je_load32(&e, JR_RAX, JIT_D_REG, (int32_t)offsetof(Dsp56300, rep_remaining));
                je_u8(&e, 0x85u); je_modrm(&e, 3, JR_RAX, JR_RAX);
                uint8_t *j_nr = je_jcc_fwd(&e, JCC_E);
                je_load32(&e, JIT_LTRIG_REG, JIT_D_REG, (int32_t)offsetof(Dsp56300, rep_pc));
                je_alu32_ri(&e, 0, JIT_LTRIG_REG, 1);
                uint8_t *j_ld1 = je_jmp_fwd(&e);
                je_patch(&e, j_nr);
                je_alu32_ri(&e, 4, JR_RDX, SR_LF);
                uint8_t *j_nlf = je_jcc_fwd(&e, JCC_E);
                je_load32(&e, JIT_LTRIG_REG, JIT_D_REG, (int32_t)offsetof(Dsp56300, la));
                je_alu32_ri(&e, 0, JIT_LTRIG_REG, 1);
                uint8_t *j_ld2 = je_jmp_fwd(&e);
                je_patch(&e, j_nlf);
                je_mov32_ri(&e, JIT_LTRIG_REG, 0xFFFFFFFFu);
                je_patch(&e, j_ld1);
                je_patch(&e, j_ld2);
            }
            /* if (sp == stop_sp) exit_done! */
            je_rr(&e, false, 0x39u, JIT_STOPSP_REG, JR_RCX);
            uint8_t *j_stop = je_jcc_fwd(&e, JCC_E);
            je_alu32_ri(&e, 7, JIT_BUDGET_REG, 0);
            uint8_t *j_b0 = je_jcc_fwd(&e, JCC_LE);
            /* If h == loop_trig -> slow */
            je_rr(&e, false, 0x39u, JIT_LTRIG_REG, JR_RBP);
            uint8_t *j_lt = je_jcc_fwd(&e, JCC_E);
            je_mov_rr(&e, false, JR_RAX, JR_RBP);
            je_alu32_ri(&e, 7, JR_RAX, DSP_PRAM_SIZE);
            uint8_t *j_oob = je_jcc_fwd(&e, JCC_AE);
            je_rex(&e, false, 0, JR_RAX, JIT_TBL_REG);
            je_u8(&e, 0xFFu); je_modrm(&e, 0, 4, 4); je_sib(&e, 3, JR_RAX, JIT_TBL_REG);
            je_patch(&e, j_lt);
            je_patch(&e, j_oob);
            je_mov_rr(&e, false, JR_RAX, JR_RBP);
            je_jmp_target(&e, d->jit.exit_slow);
            je_patch(&e, j_stop);
            je_patch(&e, j_b0);
            je_mov_rr(&e, false, JR_RAX, JR_RBP);
            je_jmp_target(&e, d->jit.exit_done);
        } else if (term->kind == DSP_OP_JMP_EA) {
            uint32_t ext = (term->words == 2) ? dsp_ext(d, term_pc) : 0;
            je_eval_ea(&e, d, JR_RBP, term->imm, ext, false);
            je_alu32_ri(&e, 7, JR_RBP, DSP_BOOT_ROM);
            uint8_t *j_boot = je_jcc_fwd(&e, JCC_E);
            je_alu32_ri(&e, 7, JIT_BUDGET_REG, 0);
            uint8_t *j_b0 = je_jcc_fwd(&e, JCC_LE);
            je_rr(&e, false, 0x39u, JIT_LTRIG_REG, JR_RBP);
            uint8_t *j_lt = je_jcc_fwd(&e, JCC_E);
            je_mov_rr(&e, false, JR_RAX, JR_RBP);
            je_alu32_ri(&e, 7, JR_RAX, DSP_PRAM_SIZE);
            uint8_t *j_oob = je_jcc_fwd(&e, JCC_AE);
            je_rex(&e, false, 0, JR_RAX, JIT_TBL_REG);
            je_u8(&e, 0xFFu); je_modrm(&e, 0, 4, 4); je_sib(&e, 3, JR_RAX, JIT_TBL_REG);
            je_patch(&e, j_lt);
            je_patch(&e, j_oob);
            je_patch(&e, j_boot);
            /* A jump into the boot ROM halts: leave the jump itself to the
             * interpreter, and give back the budget unit charged for it. */
            je_alu32_ri(&e, 0, JIT_BUDGET_REG, 1);
            je_mov32_ri(&e, JR_RAX, term_pc);
            je_jmp_target(&e, d->jit.exit_slow);
            je_patch(&e, j_b0);
            je_mov_rr(&e, false, JR_RAX, JR_RBP);
            je_jmp_target(&e, d->jit.exit_done);
        } else if (term->kind == DSP_OP_JCC12 || term->kind == DSP_OP_JSCC12 ||
                   term->kind == DSP_OP_BRA9) {
            bool is_jsr = (term->kind == DSP_OP_JSCC12) ||
                          (term->kind == DSP_OP_BRA9 && (term->a & 0x10u));
            bool check_cc = (term->kind != DSP_OP_BRA9) || (term->a & 0x20u);
            uint32_t fall_pc = (term_pc + 1u) & DSP_MASK24;
            uint32_t take_pc = term->imm;

            uint8_t *j_not = NULL;
            if (check_cc) {
                j_not = je_eval_cc_branch_false(&e, term->a & 0xFu);
            }
            if (is_jsr) {
                je_load32(&e, JR_RCX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sp));
                je_mov_rr(&e, false, JR_RAX, JR_RCX);
                je_alu32_ri(&e, 0, JR_RAX, 1);
                je_alu32_ri(&e, 4, JR_RAX, 0xF);
                je_alu32_ri(&e, 4, JR_RCX, ~0xF);
                je_rr(&e, false, 0x09u, JR_RAX, JR_RCX);
                je_store32(&e, JIT_D_REG, (int32_t)offsetof(Dsp56300, sp), JR_RCX);
                je_mov32_ri(&e, JR_RDX, fall_pc);
                je_mem_sib4(&e, false, 0x89u, JR_RDX, JIT_D_REG, JR_RAX, 2,
                            (int32_t)offsetof(Dsp56300, ssh));
                je_load32(&e, JR_RDX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr));
                je_alu32_ri(&e, 4, JR_RDX, 0xFFFFFF);
                je_mem_sib4(&e, false, 0x89u, JR_RDX, JIT_D_REG, JR_RAX, 2,
                            (int32_t)offsetof(Dsp56300, ssl));
            }
            je_alu32_ri(&e, 7, JIT_BUDGET_REG, 0);
            uint8_t *j_done_t = je_jcc_fwd(&e, JCC_LE);
            je_dispatch_pc(&e, d, take_pc);
            je_patch(&e, j_done_t);
            je_mov32_ri(&e, JR_RAX, take_pc);
            je_jmp_target(&e, d->jit.exit_done);

            if (j_not) {
                je_patch(&e, j_not);
                je_alu32_ri(&e, 7, JIT_BUDGET_REG, 0);
                uint8_t *j_done_f = je_jcc_fwd(&e, JCC_LE);
                je_dispatch_pc(&e, d, fall_pc);
                je_patch(&e, j_done_f);
                je_mov32_ri(&e, JR_RAX, fall_pc);
                je_jmp_target(&e, d->jit.exit_done);
            }
        } else {
            /* DSP_OP_BIT_BRANCH */
            uint8_t mode = term->a & 7u;
            bool space_y = (term->a >> 3) & 1u;
            bool bit_set_cond = (term->a >> 4) & 1u;
            bool is_jsr = (term->a >> 5) & 1u;
            uint32_t fall_pc = (term_pc + 2u) & DSP_MASK24;
            uint32_t take_pc = dsp_ext(d, term_pc) & DSP_MASK24;

            if (mode == 0 || mode == 2) {
                uint32_t addr = (mode == 0 ? 0xFFFF80u : 0xFFFFC0u) + term->alu;
                je_emit_io_read_const(&e, d, space_y, addr, JR_RAX);
            } else if (mode == 1) {
                if (jit_reg6_is_fast(term->alu)) {
                    je_read_reg6_fast(&e, d, JR_RAX, term->alu);
                } else {
                    je_mov_rr(&e, true, JR_RDI, JIT_D_REG);
                    je_mov32_ri(&e, JR_RSI, term->alu);
                    je_call_c(&e, (const void *)jit_c_read_reg6);
                }
            } else if (mode == 3) {
                je_eval_ea(&e, d, JR_RBP, term->alu, dsp_ext(d, term_pc), true);
                je_mem_read_dyn(&e, space_y, JR_RAX, JR_RBP);
            } else {
                uint32_t addr = term->alu;
                int32_t ram_off = space_y ? (int32_t)(offsetof(Dsp56300, y) + addr * 4u)
                                          : (int32_t)(offsetof(Dsp56300, x) + addr * 4u);
                je_load32(&e, JR_RAX, JIT_D_REG, ram_off);
            }

            je_alu32_ri(&e, 4, JR_RAX, (int32_t)term->imm); /* and eax, mask */
            /* If bit_set_cond: take if != 0; else take if == 0 */
            uint8_t *j_not = je_jcc_fwd(&e, bit_set_cond ? JCC_E : JCC_NE);
            if (is_jsr) {
                je_load32(&e, JR_RCX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sp));
                je_mov_rr(&e, false, JR_RAX, JR_RCX);
                je_alu32_ri(&e, 0, JR_RAX, 1);
                je_alu32_ri(&e, 4, JR_RAX, 0xF);
                je_alu32_ri(&e, 4, JR_RCX, ~0xF);
                je_rr(&e, false, 0x09u, JR_RAX, JR_RCX);
                je_store32(&e, JIT_D_REG, (int32_t)offsetof(Dsp56300, sp), JR_RCX);
                je_mov32_ri(&e, JR_RDX, fall_pc);
                je_mem_sib4(&e, false, 0x89u, JR_RDX, JIT_D_REG, JR_RAX, 2,
                            (int32_t)offsetof(Dsp56300, ssh));
                je_load32(&e, JR_RDX, JIT_D_REG, (int32_t)offsetof(Dsp56300, sr));
                je_alu32_ri(&e, 4, JR_RDX, 0xFFFFFF);
                je_mem_sib4(&e, false, 0x89u, JR_RDX, JIT_D_REG, JR_RAX, 2,
                            (int32_t)offsetof(Dsp56300, ssl));
            }
            je_alu32_ri(&e, 7, JIT_BUDGET_REG, 0);
            uint8_t *j_done_t = je_jcc_fwd(&e, JCC_LE);
            je_dispatch_pc(&e, d, take_pc);
            je_patch(&e, j_done_t);
            je_mov32_ri(&e, JR_RAX, take_pc);
            je_jmp_target(&e, d->jit.exit_done);

            je_patch(&e, j_not);
            je_alu32_ri(&e, 7, JIT_BUDGET_REG, 0);
            uint8_t *j_done_f = je_jcc_fwd(&e, JCC_LE);
            je_dispatch_pc(&e, d, fall_pc);
            je_patch(&e, j_done_f);
            je_mov32_ri(&e, JR_RAX, fall_pc);
            je_jmp_target(&e, d->jit.exit_done);
        }

        je_patch(&e, j_guard1);
        je_patch(&e, j_guard2);
        je_mov32_ri(&e, JR_RAX, pc0);
        je_jmp_target(&e, d->jit.exit_slow);
    }

    if (e.overflow) {
        dsp_jit_flush(d);
        return d->jit.stub_compile;
    }
    d->jit.used = ((size_t)(e.cur - d->jit.code) + 15u) & ~15u;
    d->jit.blocks[pc0] = entry;
    return entry;
}

static bool dsp_exec_c(Dsp56300 *d, unsigned budget, int32_t stop_sp,
                       bool do_idle, unsigned idle_budget);

static inline uint32_t jit_calc_loop_trig(const Dsp56300 *d)
{
    return d->rep_remaining ? (d->rep_pc + 1u) :
           ((d->sr & SR_LF) ? (d->la + 1u) : 0xFFFFFFFFu);
}

static bool dsp_jit_exec(Dsp56300 *d, unsigned budget, int32_t stop_sp)
{
    if (__builtin_expect(d->halted || d->wait_mode || d->stop_mode || !budget, 0)) {
        return false;
    }
    if (budget == 1u) {
        return dsp_exec_c(d, 1u, stop_sp, false, 0);
    }
    if (__builtin_expect(!d->jit.init_done, 0)) {
        dsp_jit_init(d);
    }
    if (__builtin_expect(!d->jit.enabled, 0)) {
        return dsp_exec_c(d, budget, stop_sp, true, 0);
    }

    unsigned idle_budget = 0;
    uint32_t loop_trig = jit_calc_loop_trig(d);
    int32_t rem = (int32_t)budget;

    while (rem > 0) {
        if (d->halted || d->wait_mode || d->stop_mode) {
            return true;
        }
        if (__builtin_expect(d->jit.stale, 0)) {
            dsp_jit_flush(d);
        }
        uint32_t pc = d->pc & DSP_MASK24;
        if (pc == d->idle_pc && d->idle_pc) {
            if (dsp_idle_pass(d) && idle_budget && dsp_at_pass_count(d, pc)) {
                unsigned skipped = dsp_idle_skip(d, (unsigned)rem - 1u,
                                                 idle_budget - (unsigned)rem);
                rem -= (int32_t)skipped;
                d->rt_skipped += skipped;
            }
            idle_budget = (unsigned)rem;
            if (!dsp_exec_c(d, 1u, stop_sp, false, 0)) {
                return false;
            }
            rem--;
            loop_trig = jit_calc_loop_trig(d);
            if ((d->yield_requested && stop_sp < 0) ||
                (stop_sp >= 0 && (int32_t)d->sp == stop_sp)) {
                return true;
            }
            continue;
        }
        if (pc >= DSP_PRAM_SIZE) {
            if (!dsp_exec_c(d, 1u, stop_sp, false, 0)) {
                return false;
            }
            rem--;
            loop_trig = jit_calc_loop_trig(d);
            if ((d->yield_requested && stop_sp < 0) ||
                (stop_sp >= 0 && (int32_t)d->sp == stop_sp)) {
                return true;
            }
            continue;
        }
        if (d->rep_remaining > 0 && pc == d->rep_pc && pc != d->idle_pc) {
            unsigned n = ((unsigned)rem < d->rep_remaining) ? (unsigned)rem
                                                            : d->rep_remaining;
            if (!dsp_exec_c(d, n, stop_sp, false, 0)) {
                return false;
            }
            rem -= (int32_t)n;
            loop_trig = jit_calc_loop_trig(d);
            if ((d->yield_requested && stop_sp < 0) ||
                (stop_sp >= 0 && (int32_t)d->sp == stop_sp)) {
                return true;
            }
            continue;
        }

        void *entry = d->jit.blocks[pc];
        if (entry == d->jit.stub_compile) {
            if (rem < (int32_t)DSP_JIT_BLOCK_MAX) {
                return dsp_exec_c(d, (unsigned)rem, stop_sp, true, idle_budget);
            }
            entry = dsp_jit_compile_block(d, pc);
            if (entry == d->jit.stub_compile) {
                return dsp_exec_c(d, (unsigned)rem, stop_sp, true, idle_budget);
            }
        }
        int rc = d->jit.enter(d, rem, loop_trig, stop_sp, entry);
        rem = d->jit.rem_budget;
        loop_trig = d->jit.cur_loop_trig;
        if (rc == 0) {
            return false;
        }
        if (rc == 1) {
            return true;
        }
        if (rc == 2) {
            if (d->pc < DSP_PRAM_SIZE &&
                d->jit.blocks[d->pc] != d->jit.stub_compile) {
                dsp_jit_flush(d);
            } else if (d->pc < DSP_PRAM_SIZE) {
                dsp_jit_compile_block(d, d->pc);
            }
            continue;
        }
        /* rc == 3: budget < block_len, loop_trig inside block, or idle_pc reached */
        pc = d->pc & DSP_MASK24;
        if (pc == d->idle_pc && d->idle_pc) {
            continue;
        }
        if (rem < (int32_t)DSP_JIT_BLOCK_MAX) {
            return dsp_exec_c(d, (unsigned)rem, stop_sp, true, idle_budget);
        }
        if (!dsp_exec_c(d, 1u, stop_sp, false, 0)) {
            return false;
        }
        rem--;
        loop_trig = jit_calc_loop_trig(d);
        if ((d->yield_requested && stop_sp < 0) ||
            (stop_sp >= 0 && (int32_t)d->sp == stop_sp)) {
            return true;
        }
    }
    return true;
}

#endif /* DSP56300_JIT_X64_H */
#endif /* DSP_JIT_TYPES_ONLY */
