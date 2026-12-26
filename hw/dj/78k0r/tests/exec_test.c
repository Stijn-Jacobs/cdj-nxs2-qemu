/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Instruction semantics, flags and clocks. Each case loads a few bytes at the
 * start of a scratch code page, sets what it needs and compares the result
 * with what the 78K0R instruction manual (R01US0029EJ0600) says. Values with
 * a page number are the manual's own worked examples; the others follow from
 * the operation and flag columns of its table 5-5.
 */
#include "k0r.h"
#include <string.h>

#define CODE 0x1000u
#define RAM  0xFE000u

static uint8_t flash[0x20000], ram[0x1F00];
static k0r_core *cpu;
static int failures, checks, acked;
static uint32_t bus_addr, bus_val;
static unsigned bus_size;

static uint32_t bus_read(void *opaque, uint32_t addr, unsigned size)
{
    bus_addr = addr;
    bus_size = size;
    return 0xA55A;
}

static void bus_write(void *opaque, uint32_t addr, uint32_t val, unsigned size)
{
    bus_addr = addr;
    bus_val = val;
    bus_size = size;
}

static void bus_ack(void *opaque, unsigned vec)
{
    acked = vec;
}

static void init(void)
{
    static const k0r_bus bus = { NULL, bus_read, bus_write, bus_ack };

    memset(flash, 0, sizeof(flash));
    memset(ram, 0, sizeof(ram));
    flash[1] = CODE >> 8;
    if (!cpu) {
        cpu = k0r_new(&bus);
        k0r_map_rom(cpu, 0, sizeof(flash), flash);
        k0r_map_rom(cpu, 0xF1000, 0x1000, flash + 0x1000);
        k0r_map_ram(cpu, RAM, sizeof(ram), ram);
    }
    k0r_reset(cpu);
    k0r_set_reg(cpu, K0R_SP, 0xFE80);
    acked = -1;
}

static k0r_stop step(unsigned n)
{
    return k0r_step(cpu, n, NULL);
}

/* Runs one instruction at CODE. */
#define RUN(...) do { \
        static const uint8_t b_[] = { __VA_ARGS__ }; \
        memcpy(flash + CODE, b_, sizeof(b_)); \
        k0r_set_reg(cpu, K0R_PC, CODE); \
        step(1); \
    } while (0)

#define R(r)      k0r_get_reg(cpu, K0R_##r)
#define SET(r, v) k0r_set_reg(cpu, K0R_##r, v)
#define M8(a)     k0r_read(cpu, a, 1)
#define M16(a)    k0r_read(cpu, a, 2)
#define W8(a, v)  k0r_write(cpu, a, v, 1)
#define W16(a, v) k0r_write(cpu, a, v, 2)

static void check(int line, const char *what, uint32_t got, uint32_t want)
{
    checks++;
    if (got != want) {
        failures++;
        printf("FAIL line %d: %s = 0x%x, want 0x%x\n", line, what, got, want);
    }
}

#define EQ(expr, want) check(__LINE__, #expr, expr, want)
/* Z, AC and CY together, given as a string. */
#define FLAGS(want) EQ(R(PSW) & (K0R_Z | K0R_AC | K0R_CY), want)
#define Z  K0R_Z
#define AC K0R_AC
#define CY K0R_CY

static void test_reset(void)
{
    init();
    EQ(R(PC), CODE);
    EQ(R(PSW), 0x06);                   /* p. 14 */
    EQ(R(ES), 0x0F);                    /* p. 19 */
    EQ(R(CS), 0x00);
}

static void test_registers(void)
{
    init();
    /* Table 3-2: bank 0 at FFEF8, bank 2 at FFEE8; X is the low half. */
    RUN(0x30, 0x34, 0x12);
    EQ(M8(0xFFEF8), 0x34);
    EQ(M8(0xFFEF9), 0x12);
    RUN(0x61, 0xEF);                    /* SEL RB2 */
    EQ(R(PSW), 0x06 | K0R_RBS1);
    RUN(0x36, 0x78, 0x56);
    EQ(M16(0xFFEEE), 0x5678);
    EQ(M16(0xFFEFE), 0);
    RUN(0x61, 0xDF);                    /* SEL RB1 */
    EQ(R(PSW), 0x06 | K0R_RBS0);
    RUN(0x36, 0xBC, 0x9A);
    EQ(M16(0xFFEF6), 0x9ABC);
    /* SP, PSW, CS and ES are memory too; SP stays even (p. 15). */
    RUN(0x61, 0xCF);
    RUN(0xCB, 0xF8, 0x21, 0xFE);        /* MOVW SP, #0FE21H */
    EQ(R(SP), 0xFE20);
    RUN(0xFB, 0xF8, 0xFF);              /* MOVW HL, SP */
    EQ(R(HL), 0xFE20);
    RUN(0x41, 0x0C);
    EQ(R(ES), 0x0C);
    RUN(0xCE, 0xFC, 0x03);
    EQ(R(CS), 0x03);
    RUN(0x10, 0x12);                    /* ADDW SP leaves the flags */
    EQ(R(SP), 0xFE32);
    FLAGS(0);
    RUN(0x20, 0x34);
    EQ(R(SP), 0xFDFE);
}

static void test_addressing(void)
{
    init();
    RUN(0xCD, 0x20, 0x11);              /* saddr: FFE20 up ... */
    EQ(M8(0xFFE20), 0x11);
    RUN(0xCD, 0x1F, 0x22);              /* ... to FFF1F (p. 26) */
    EQ(bus_addr, 0xFFF1F);
    EQ(bus_val, 0x22);
    RUN(0xCF, 0x00, 0xE1, 0x33);        /* !addr16 lies in F0000-FFFFF */
    EQ(M8(0xFE100), 0x33);
    /* ES: replaces the upper four bits, for one instruction (p. 37). */
    flash[0x12345] = 0x77;
    RUN(0x41, 0x01);
    RUN(0x11, 0x8F, 0x45, 0x23);
    EQ(R(AX) >> 8, 0x77);
    RUN(0x8F, 0x00, 0xE1);
    EQ(R(AX) >> 8, 0x33);
    /* word[B], word[BC], [HL+C], [DE+byte], [SP+byte] */
    SET(BC, 0x0204);
    RUN(0x19, 0x00, 0xE1, 0x44);
    EQ(M8(0xFE102), 0x44);
    RUN(0x39, 0x00, 0xE0, 0x55);
    EQ(M8(0xFE204), 0x55);
    SET(HL, 0xE200);
    RUN(0x61, 0xE9);
    EQ(R(AX) >> 8, 0x55);
    SET(DE, 0xE1F0);
    RUN(0x8A, 0x14);
    EQ(R(AX) >> 8, 0x55);
    SET(AX, 0xBEEF);
    RUN(0xB8, 0x02);
    EQ(M16(0xFFE82), 0xBEEF);
    /* ((ES, HL) + byte) carries into the bank. */
    flash[0x10001] = 0x66;
    SET(ES, 0);
    SET(HL, 0xFFFF);
    RUN(0x11, 0x8C, 0x02);
    EQ(R(AX) >> 8, 0x66);
    /* 16-bit accesses ignore bit 0 (table 5-1, note). */
    SET(AX, 0x1234);
    SET(HL, 0xE301);
    RUN(0xBB);
    EQ(M16(0xFE300), 0x1234);
    /* A 16-bit access is one bus cycle. */
    RUN(0xBE, 0x10);
    EQ(bus_addr, 0xFFF10);
    EQ(bus_size, 2);
    EQ(bus_val, 0x1234);
}

static void test_transfer(void)
{
    init();
    W8(0xFFEBC, 0x9C);
    SET(AX, 0x4D00);
    RUN(0x61, 0xA8, 0xBC);              /* XCH A, 0FFEBCH: p. 95 */
    EQ(R(AX), 0x9C00);
    EQ(M8(0xFFEBC), 0x4D);
    RUN(0x08);                          /* XCH A, X */
    EQ(R(AX), 0x009C);
    SET(BC, 0x1111);
    RUN(0x33);
    EQ(R(AX), 0x1111);
    EQ(R(BC), 0x009C);
    RUN(0xE1);
    EQ(R(AX), 0x0111);
    RUN(0xF7);
    EQ(R(BC), 0);
    FLAGS(0);
    /* MOVS: p. 98 */
    SET(HL, 0xFE00);
    SET(AX, 0x0055);
    RUN(0x61, 0xCE, 0x02);
    EQ(M8(0xFFE02), 0x55);
    FLAGS(CY);
    SET(AX, 0x0100);
    RUN(0x61, 0xCE, 0x02);
    FLAGS(Z | CY);
    SET(AX, 0x0155);
    RUN(0x61, 0xCE, 0x02);
    FLAGS(0);
}

static void test_arithmetic(void)
{
    init();
    SET(AX, 0x5500);
    RUN(0x0C, 0x55);
    EQ(R(AX), 0xAA00);                  /* p. 174 */
    FLAGS(0);
    RUN(0x0C, 0x56);                    /* AA + 56 = 100 */
    EQ(R(AX), 0x0000);
    FLAGS(Z | AC | CY);
    RUN(0x1C, 0x0F);                    /* 0 + 0F + CY = 10 */
    EQ(R(AX), 0x1000);
    FLAGS(AC);
    RUN(0x2C, 0x01);                    /* 10 - 1: borrow out of bit 4 */
    EQ(R(AX), 0x0F00);
    FLAGS(AC);
    RUN(0x2C, 0x10);                    /* 0F - 10: borrow out of bit 7 */
    EQ(R(AX), 0xFF00);
    FLAGS(CY);
    RUN(0x3C, 0xFE);                    /* FF - FE - CY */
    EQ(R(AX), 0x0000);
    FLAGS(Z);
    /* The two directions of the register form: p. 108 */
    SET(AX, 0x0300);
    SET(DE, 0x0A00);
    RUN(0x61, 0x25);                    /* SUB D, A */
    EQ(R(DE), 0x0700);
    EQ(R(AX), 0x0300);
    RUN(0x61, 0x2D);                    /* SUB A, D */
    EQ(R(AX), 0xFC00);
    /* AND, OR and XOR change Z alone. */
    SET(PSW, 0x06 | AC | CY);
    W8(0xFFEBA, 0x35);
    RUN(0x5A, 0xBA, 0xDC);              /* p. 110 */
    EQ(M8(0xFFEBA), 0x14);
    FLAGS(AC | CY);
    SET(AX, 0x5555);
    RUN(0x61, 0x78);
    EQ(R(AX), 0x0055);
    FLAGS(Z | AC | CY);
    RUN(0x6C, 0x80);
    EQ(R(AX), 0x8055);
    /* CMP stores nothing; CMP0 always clears AC and CY (p. 114). */
    W8(0xFFE38, 0x38);
    RUN(0x4A, 0x38, 0x38);              /* p. 113 */
    EQ(M8(0xFFE38), 0x38);
    FLAGS(Z);
    SET(PSW, 0x06 | AC | CY);
    RUN(0xD1);
    FLAGS(0);
    SET(PSW, 0x06 | AC | CY);
    SET(BC, 0);
    RUN(0xD3);
    FLAGS(Z);
    /* CMPS: p. 115 */
    SET(HL, 0xFD12);
    W8(0xFFE02, 0x12);
    SET(AX, 0x0112);
    RUN(0x61, 0xDE, 0xF0);
    FLAGS(Z);
    SET(AX, 0x0012);
    RUN(0x61, 0xDE, 0xF0);
    FLAGS(Z | CY);
    SET(AX, 0x0113);
    RUN(0x61, 0xDE, 0xF0);
    FLAGS(CY);
    W8(0xFFE02, 0x00);
    SET(AX, 0x0100);
    RUN(0x61, 0xDE, 0xF0);
    FLAGS(Z | CY);
}

static void test_word(void)
{
    init();
    SET(AX, 0x5433);
    RUN(0x04, 0xCD, 0xAB);              /* 5433 + ABCD = 10000 */
    EQ(R(AX), 0x0000);
    EQ(R(PSW) & (Z | CY), Z | CY);
    RUN(0x24, 0xCD, 0xAB);
    EQ(R(AX), 0x5433);
    EQ(R(PSW) & (Z | CY), CY);
    RUN(0x44, 0x33, 0x54);
    EQ(R(AX), 0x5433);
    EQ(R(PSW) & (Z | CY), Z);
    SET(AX, 0xFFFF);
    RUN(0xD6);                          /* FF x FF, no flags */
    EQ(R(AX), 0xFE01);
    EQ(R(PSW) & (Z | CY), Z);
    /* INC and DEC leave CY (p. 123), INCW and DECW every flag. */
    SET(PSW, 0x06 | CY);
    SET(BC, 0xFF00);
    RUN(0x83);
    EQ(R(BC), 0x0000);
    FLAGS(Z | AC | CY);
    RUN(0x93);
    EQ(R(BC), 0xFF00);
    FLAGS(AC | CY);
    SET(HL, 0xFFFF);
    RUN(0xA7);
    EQ(R(HL), 0);
    FLAGS(AC | CY);
    SET(DE, 0);
    RUN(0xB5);
    EQ(R(DE), 0xFFFF);
    FLAGS(AC | CY);
}

static void test_shifts(void)
{
    init();
    SET(AX, 0xF500);
    RUN(0x31, 0x3A);                    /* SHR A, 3: p. 128 */
    EQ(R(AX) >> 8, 0x1E);
    EQ(R(PSW) & CY, CY);
    SET(AX, 0xAAF5);
    RUN(0x31, 0x3E);                    /* SHRW AX, 3: p. 129 */
    EQ(R(AX), 0x155E);
    EQ(R(PSW) & CY, CY);
    SET(AX, 0x5D00);
    RUN(0x31, 0x39);                    /* SHL A, 3: p. 130 */
    EQ(R(AX) >> 8, 0xE8);
    EQ(R(PSW) & CY, 0);
    SET(BC, 0xC35D);
    RUN(0x31, 0x2C);                    /* SHLW BC, 2 then 1: p. 131 */
    EQ(R(BC), 0x0D74);
    EQ(R(PSW) & CY, CY);
    RUN(0x31, 0x1C);
    EQ(R(BC), 0x1AE8);
    EQ(R(PSW) & CY, 0);
    SET(AX, 0x8C00);
    RUN(0x31, 0x4B);                    /* SAR A, 4: p. 132 */
    EQ(R(AX) >> 8, 0xF8);
    EQ(R(PSW) & CY, CY);
    SET(AX, 0xA28C);
    RUN(0x31, 0x4F);                    /* SARW AX, 4: p. 133 */
    EQ(R(AX), 0xFA28);
    EQ(R(PSW) & CY, CY);
    /* Rotates: the bit that leaves goes to CY, and back in unless CY goes
     * around with it. */
    SET(AX, 0x0100);
    SET(PSW, 0x06);
    RUN(0x61, 0xDB);                    /* ROR */
    EQ(R(AX) >> 8, 0x80);
    EQ(R(PSW) & CY, CY);
    RUN(0x61, 0xEB);                    /* ROL */
    EQ(R(AX) >> 8, 0x01);
    EQ(R(PSW) & CY, CY);
    SET(PSW, 0x06);
    RUN(0x61, 0xFB);                    /* RORC */
    EQ(R(AX) >> 8, 0x00);
    EQ(R(PSW) & CY, CY);
    RUN(0x61, 0xDC);                    /* ROLC */
    EQ(R(AX) >> 8, 0x01);
    EQ(R(PSW) & CY, 0);
    SET(BC, 0x8000);
    RUN(0x61, 0xFE);                    /* ROLWC BC */
    EQ(R(BC), 0x0000);
    EQ(R(PSW) & CY, CY);
    RUN(0x61, 0xFE);
    EQ(R(BC), 0x0001);
}

static void test_bits(void)
{
    init();
    RUN(0x71, 0x12, 0x55);              /* SET1 0FFE55H.1: p. 145 */
    EQ(M8(0xFFE55), 0x02);
    RUN(0x71, 0x14, 0x55);              /* MOV1 CY, 0FFE55H.1 */
    EQ(R(PSW) & CY, CY);
    RUN(0x71, 0x05, 0x55);              /* AND1 CY, 0FFE55H.0 */
    EQ(R(PSW) & CY, 0);
    RUN(0x71, 0x16, 0x55);              /* OR1 */
    EQ(R(PSW) & CY, CY);
    RUN(0x71, 0x17, 0x55);              /* XOR1 */
    EQ(R(PSW) & CY, 0);
    RUN(0x71, 0xC0);                    /* NOT1 CY */
    EQ(R(PSW) & CY, CY);
    SET(HL, 0xFE55);
    RUN(0x71, 0xF1);                    /* MOV1 [HL].7, CY */
    EQ(M8(0xFFE55), 0x82);
    RUN(0x71, 0x18, 0x55, 0xFE);        /* CLR1 !0FE55H.1 */
    EQ(M8(0xFFE55), 0x80);
    RUN(0x71, 0x88);
    EQ(R(PSW) & CY, 0);
    RUN(0x71, 0x0A, 0xFA);              /* SET1 PSW.0 */
    EQ(R(PSW), 0x07);
    /* A port bit is a read and a write of the port: p. 141 */
    RUN(0x71, 0x49, 0x03);
    EQ(bus_addr, 0xFFF03);
    EQ(bus_val, 0x5A | 0x10);
}

static void test_flow(void)
{
    init();
    /* Frames of figure 3-4. */
    SET(CS, 1);
    SET(DE, 0x2345);
    RUN(0x61, 0xEA);                    /* CALL DE goes to CS, DE */
    EQ(R(PC), 0x12345);
    EQ(R(SP), 0xFE7C);
    EQ(M16(0xFFE7C), 0x1002);
    EQ(M16(0xFFE7E), 0x0000);
    flash[0x12345] = 0xD7;              /* RET */
    step(1);
    EQ(R(PC), 0x1002);
    EQ(R(SP), 0xFE80);
    RUN(0xFC, 0x00, 0xE0, 0x03);        /* p. 149 */
    EQ(R(PC), 0x3E000);
    flash[0x80] = 0x00;
    flash[0x81] = 0x30;
    RUN(0x61, 0x84);                    /* CALLT [80H] */
    EQ(R(PC), 0x3000);
    SET(SP, 0xFE80);
    SET(PSW, 0xC7);
    flash[0x7E] = 0x00;
    flash[0x7F] = 0x20;
    RUN(0x61, 0xCC);                    /* BRK: p. 151 */
    EQ(R(PC), 0x2000);
    EQ(R(PSW), 0x47);
    EQ(M16(0xFFE7C), 0x1002);
    EQ(M8(0xFFE7F), 0xC7);
    flash[0x2000] = 0x61;
    flash[0x2001] = 0xEC;               /* RETB */
    step(1);
    EQ(R(PC), 0x1002);
    EQ(R(PSW), 0xC7);
    RUN(0x61, 0xDD);                    /* PUSH PSW: high byte, 00 below */
    EQ(M16(0xFFE7E), 0xC700);
    SET(PSW, 0x06);
    RUN(0x61, 0xCD);
    EQ(R(PSW), 0xC7);
    EQ(R(SP), 0xFE80);
    SET(AX, 0x1234);
    RUN(0xC1);
    EQ(M16(0xFFE7E), 0x1234);
    RUN(0xC4);
    EQ(R(DE), 0x1234);

    /* Greater than, after CMP: p. 168. */
    SET(PSW, 0x06);
    RUN(0x61, 0xC3, 0x10);
    EQ(R(PC), 0x1013);
    SET(PSW, 0x06 | Z);
    RUN(0x61, 0xC3, 0x10);
    EQ(R(PC), 0x1003);
    RUN(0x61, 0xD3, 0xFD);
    EQ(R(PC), 0x1000);
    SET(PSW, 0x07);                     /* p. 172 */
    RUN(0x31, 0x80, 0xFA, 0x10);
    EQ(R(PC), 0x1014);
    EQ(R(PSW), 0x06);
    RUN(0x31, 0x80, 0xFA, 0x10);
    EQ(R(PC), 0x1004);
    /* A skip steps over the prefix with its instruction: p. 174. */
    SET(PSW, 0x07);
    RUN(0x61, 0xC8, 0x11, 0xCF, 0x34, 0x12, 0x56);
    EQ(R(PC), 0x1007);
    SET(PSW, 0x06);
    RUN(0x61, 0xC8, 0x0C, 0x55);
    EQ(R(PC), 0x1002);
}

static unsigned clocks_of(void)
{
    uint64_t before = k0r_clocks(cpu);

    k0r_set_reg(cpu, K0R_PC, CODE);
    step(1);
    return k0r_clocks(cpu) - before;
}

#define CLOCKS(want, ...) do { \
        static const uint8_t b_[] = { __VA_ARGS__ }; \
        memcpy(flash + CODE, b_, sizeof(b_)); \
        EQ(clocks_of(), want); \
    } while (0)

/* Table 5-5: note 1 for RAM and SFRs, note 2 for data in flash. */
static void test_clocks(void)
{
    init();
    SET(HL, 0xE100);
    CLOCKS(1, 0x8B);
    CLOCKS(2, 0x11, 0x8B);
    CLOCKS(2, 0x61, 0xAC);
    CLOCKS(2, 0x71, 0x82);
    CLOCKS(2, 0x0A, 0x30, 0x01);
    CLOCKS(1, 0x4A, 0x30, 0x01);
    CLOCKS(3, 0x11, 0xA0, 0x00, 0xE1);
    CLOCKS(3, 0xCE, 0xFA, 0x06);
    CLOCKS(4, 0x71, 0x0B, 0xFA);
    CLOCKS(4, 0x71, 0x7B, 0xFA);
    CLOCKS(3, 0x31, 0x83, 0x10);        /* BT [HL].0, not taken */
    CLOCKS(5, 0x31, 0x85, 0x10);        /* BF [HL].0, taken */
    SET(PSW, 0x06);
    CLOCKS(4, 0xDE, 0x10);
    CLOCKS(2, 0xDC, 0x10);
    CLOCKS(2, 0x61, 0xD8, 0x00);        /* SKNC over NOP */
    CLOCKS(3, 0x61, 0xD8, 0x11, 0x8B);  /* and over an ES: instruction */
    CLOCKS(3, 0xFD, 0x00, 0x20);
    CLOCKS(5, 0x61, 0x84);
    CLOCKS(6, 0xD7);
    /* Flash, through its mirror and through ES. */
    flash[0x1800] = 1;
    SET(HL, 0x1800);
    CLOCKS(4, 0x8B);
    CLOCKS(4, 0x40, 0x00, 0x18, 0x01);
    CLOCKS(6, 0x31, 0x93, 0x10);        /* BT [HL].1, not taken */
    CLOCKS(7, 0x31, 0x83, 0x10);        /* taken */
    SET(ES, 0);
    CLOCKS(5, 0x11, 0x8B);
    CLOCKS(7, 0x11, 0x31, 0x93, 0x10);
    CLOCKS(8, 0x11, 0x31, 0x83, 0x10);
}

/* Hardware manual U18432, chapter 17. */
static void test_interrupts(void)
{
    uint64_t before;

    init();
    flash[0x08] = 0x00;
    flash[0x09] = 0x20;                 /* INTP0 at 2000 */
    flash[0x2000] = 0x61;
    flash[0x2001] = 0xFC;               /* RETI */

    /* IE clear: nothing. EI holds it back for one more instruction. */
    k0r_set_irq(cpu, 0x08, 2);
    SET(PC, CODE);
    memcpy(flash + CODE, (uint8_t[]){ 0x00, 0x71, 0x7A, 0xFA, 0x00, 0x00 }, 6);
    step(2);
    EQ(R(PC), 0x1004);
    step(1);
    EQ(R(PC), 0x1005);
    EQ(acked, -1);
    before = k0r_clocks(cpu);
    step(1);                            /* taken, RETI done */
    EQ(acked, 0x08);
    EQ(R(PC), 0x1005);
    EQ(R(PSW), 0x86);
    EQ((uint32_t)(k0r_clocks(cpu) - before), 6 + 6);

    /* Level 2 leaves ISP at 1: levels 0 and 1 get in, 2 and 3 do not. */
    flash[0x2000] = 0x00;
    k0r_set_irq(cpu, 0x08, 2);
    step(1);                            /* RETI holds the next one back */
    EQ(R(PC), 0x1006);
    step(1);
    EQ(R(PC), 0x2001);
    EQ(R(PSW), 0x02);
    EQ(M8(0xFFE7F), 0x86);
    SET(PSW, R(PSW) | K0R_IE);
    flash[0x2001] = 0x00;
    k0r_set_irq(cpu, 0x08, 2);
    step(1);
    EQ(R(PC), 0x2002);
    k0r_set_irq(cpu, 0x08, 1);
    step(1);
    EQ(R(PC), 0x2001);
    EQ(R(PSW) & 0x86, 0x00);

    /* HALT ends with a request even while IE is clear. */
    init();
    RUN(0x61, 0xED);
    EQ(step(1), K0R_STOP_HALT);
    EQ(R(PC), 0x1002);
    k0r_set_irq(cpu, 0x08, 3);
    EQ(step(1), K0R_STOP_BUDGET);
    EQ(R(PC), 0x1003);
}

static void test_stops(void)
{
    init();
    RUN(0x21);
    EQ(step(1), K0R_STOP_UNDEF);
    EQ(k0r_trap_pc(cpu), CODE);
    SET(PC, 0x60000);
    EQ(step(1), K0R_STOP_FETCH);
    SET(PC, 0xF1000);                   /* no program in the mirror */
    EQ(step(1), K0R_STOP_FETCH);
    W8(0xFE100, 0x00);                  /* but in RAM */
    SET(PC, 0xFE100);
    EQ(step(1), K0R_STOP_BUDGET);
    EQ(R(PC), 0xFE101);
}

int main(void)
{
    test_reset();
    test_registers();
    test_addressing();
    test_transfer();
    test_arithmetic();
    test_word();
    test_shifts();
    test_bits();
    test_flow();
    test_clocks();
    test_interrupts();
    test_stops();
    printf("exec_test: %d checks, %d failed\n", checks, failures);
    return failures != 0;
}
