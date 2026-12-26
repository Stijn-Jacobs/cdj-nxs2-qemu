/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The special function registers of the 78K0R/Kx3, after tables 3-5 and 3-6
 * of the 78K0R/KH3 hardware manual (U18432EJ5V0UD). The 78K0R/KG3 has the
 * same ones (U17894EJ9V0UD) but for ports 9 and 16 and the second timer unit.
 */
#include "k0r_kx3.h"

typedef struct sfr_row {
    uint32_t addr;
    uint8_t  size, count;       /* count registers, one behind the other */
    uint16_t reset;
    const char *name;           /* a number in it counts up              */
} sfr_row;

static const sfr_row rows[] = {
    { 0xFFF00, 1, 10, 0x00, "P%u" },
    { 0xFFF0B, 1, 5, 0x00, "P%u" },
    { 0xFFF10, 2, 2, 0, "SDR0%u" },
    { 0xFFF14, 2, 2, 0, "SDR1%u" },
    { 0xFFF18, 2, 2, 0, "TDR0%u" },
    { 0xFFF1C, 1, 2, 0, "DACS%u" },
    { 0xFFF1E, 2, 1, 0, "ADCR" },
    { 0xFFF20, 1, 10, 0xFF, "PM%u" },
    { 0xFFF2B, 1, 2, 0xFF, "PM%u" },
    { 0xFFF2D, 1, 1, 0xFE, "PM13" },
    { 0xFFF2E, 1, 2, 0xFF, "PM%u" },
    { 0xFFF30, 1, 1, 0, "ADM" },
    { 0xFFF31, 1, 1, 0, "ADS" },
    { 0xFFF32, 1, 1, 0, "DAM" },
    { 0xFFF34, 1, 1, 0, "P16" },
    { 0xFFF35, 1, 1, 0xFF, "PM16" },
    { 0xFFF37, 1, 1, 0, "KRM" },
    { 0xFFF38, 1, 1, 0, "EGP0" },
    { 0xFFF39, 1, 1, 0, "EGN0" },
    { 0xFFF3A, 1, 1, 0, "EGP1" },
    { 0xFFF3B, 1, 1, 0, "EGN1" },
    { 0xFFF3C, 1, 1, 0, "ISC" },
    { 0xFFF3E, 1, 2, 0, "TIS%u" },
    { 0xFFF44, 2, 2, 0, "SDR0%u" },
    { 0xFFF48, 2, 2, 0, "SDR1%u" },
    { 0xFFF50, 1, 1, 0, "IIC0" },
    { 0xFFF51, 1, 1, 0, "IICF0" },
    { 0xFFF52, 1, 1, 0, "IICC0" },
    { 0xFFF53, 1, 1, 0, "SVA0" },
    { 0xFFF54, 1, 1, 0, "IICCL0" },
    { 0xFFF55, 1, 1, 0, "IICX0" },
    { 0xFFF56, 1, 1, 0, "IICS0" },
    { 0xFFF64, 2, 6, 0, "TDR0%u" },
    { 0xFFF70, 2, 4, 0, "TDR1%u" },
    { 0xFFF90, 2, 1, 0, "RSUBC" },
    { 0xFFF92, 1, 1, 0, "SEC" },
    { 0xFFF93, 1, 1, 0, "MIN" },
    { 0xFFF94, 1, 1, 0x12, "HOUR" },
    { 0xFFF95, 1, 1, 0, "WEEK" },
    { 0xFFF96, 1, 1, 1, "DAY" },
    { 0xFFF97, 1, 1, 1, "MONTH" },
    { 0xFFF98, 1, 1, 0, "YEAR" },
    { 0xFFF99, 1, 1, 0, "SUBCUD" },
    { 0xFFF9A, 1, 1, 0, "ALARMWM" },
    { 0xFFF9B, 1, 1, 0x12, "ALARMWH" },
    { 0xFFF9C, 1, 1, 0, "ALARMWW" },
    { 0xFFF9D, 1, 3, 0, "RTCC%u" },
    { 0xFFFA0, 1, 1, 0, "CMC" },
    { 0xFFFA1, 1, 1, 0xC0, "CSC" },
    { 0xFFFA2, 1, 1, 0, "OSTC" },
    { 0xFFFA3, 1, 1, 0x07, "OSTS" },
    { 0xFFFA4, 1, 1, 0x09, "CKC" },
    { 0xFFFA5, 1, 2, 0, "CKS%u" },
    { 0xFFFA8, 1, 1, 0, "RESF" },
    { 0xFFFA9, 1, 1, 0, "LVIM" },
    { 0xFFFAA, 1, 1, 0x0E, "LVIS" },
    { 0xFFFAB, 1, 1, 0x9A, "WDTE" },
    { 0xFFFAC, 2, 1, 0, "TTBLH" },
    { 0xFFFAE, 2, 1, 0, "TTBLL" },
    { 0xFFFB0, 1, 2, 0, "DSA%u" },
    { 0xFFFB2, 2, 2, 0, "DRA%u" },
    { 0xFFFB6, 2, 2, 0, "DBC%u" },
    { 0xFFFBA, 1, 2, 0, "DMC%u" },
    { 0xFFFBC, 1, 2, 0, "DRC%u" },
    { 0xFFFBE, 1, 1, 0, "BECTL" },
    { 0xFFFC0, 1, 1, 0, "PFCMD" },
    { 0xFFFC2, 1, 1, 0, "PFS" },
    { 0xFFFC4, 1, 1, 0, "FLPMC" },
    { 0xFFFD0, 2, 1, 0, "IF2" },
    { 0xFFFD4, 2, 1, 0xFFFF, "MK2" },
    { 0xFFFD8, 2, 1, 0xFFFF, "PR02" },
    { 0xFFFDC, 2, 1, 0xFFFF, "PR12" },
    { 0xFFFE0, 2, 2, 0, "IF%u" },
    { 0xFFFE4, 2, 2, 0xFFFF, "MK%u" },
    { 0xFFFE8, 2, 2, 0xFFFF, "PR0%u" },
    { 0xFFFEC, 2, 2, 0xFFFF, "PR1%u" },
    { 0xFFFF0, 2, 1, 0, "MULA" },
    { 0xFFFF2, 2, 1, 0, "MULB" },
    { 0xFFFF4, 2, 1, 0, "MULOH" },
    { 0xFFFF6, 2, 1, 0, "MULOL" },
    { 0xFFFF8, 2, 1, 0, "SP" },
    { 0xFFFFA, 1, 1, 0x06, "PSW" },
    { 0xFFFFC, 1, 1, 0, "CS" },
    { 0xFFFFD, 1, 1, 0x0F, "ES" },
    { 0xFFFFE, 1, 1, 0, "PMC" },
    { 0xFFFFF, 1, 1, 0, "MEM" },

    { 0xF0017, 1, 1, 0x10, "ADPC" },
    { 0xF0030, 1, 2, 0, "PU%u" },
    { 0xF0033, 1, 7, 0, "PU%u" },
    { 0xF003B, 1, 4, 0, "PU%u" },
    { 0xF0040, 1, 1, 0, "PIM0" },
    { 0xF0044, 1, 1, 0, "PIM4" },
    { 0xF0049, 1, 1, 0, "PIM9" },
    { 0xF004C, 1, 1, 0, "PIM12" },
    { 0xF004E, 1, 1, 0, "PIM14" },
    { 0xF0050, 1, 1, 0, "POM0" },
    { 0xF0054, 1, 1, 0, "POM4" },
    { 0xF0059, 1, 1, 0, "POM9" },
    { 0xF005C, 1, 1, 0, "POM12" },
    { 0xF005E, 1, 1, 0, "POM14" },
    { 0xF0060, 1, 3, 0, "NFEN%u" },
    { 0xF0064, 1, 1, 0, "PU16" },
    { 0xF00F0, 1, 2, 0, "PER%u" },
    { 0xF00F2, 1, 1, 0x10, "HIOTRM" },
    { 0xF00F3, 1, 1, 0, "OSMC" },
    { 0xF00F4, 1, 1, 0, "RMC" },
    { 0xF00FE, 1, 1, 0, "BCDADJ" },
    { 0xF0100, 2, 4, 0, "SSR0%u" },
    { 0xF0108, 2, 4, 0, "SIR0%u" },
    { 0xF0110, 2, 4, 0x0020, "SMR0%u" },
    { 0xF0118, 2, 4, 0x0087, "SCR0%u" },
    { 0xF0120, 2, 1, 0, "SE0" },
    { 0xF0122, 2, 1, 0, "SS0" },
    { 0xF0124, 2, 1, 0, "ST0" },
    { 0xF0126, 2, 1, 0, "SPS0" },
    { 0xF0128, 2, 1, 0x0F0F, "SO0" },
    { 0xF012A, 2, 1, 0, "SOE0" },
    { 0xF0134, 2, 1, 0, "SOL0" },
    { 0xF0140, 2, 4, 0, "SSR1%u" },
    { 0xF0148, 2, 4, 0, "SIR1%u" },
    { 0xF0150, 2, 4, 0x0020, "SMR1%u" },
    { 0xF0158, 2, 4, 0x0087, "SCR1%u" },
    { 0xF0160, 2, 1, 0, "SE1" },
    { 0xF0162, 2, 1, 0, "SS1" },
    { 0xF0164, 2, 1, 0, "ST1" },
    { 0xF0166, 2, 1, 0, "SPS1" },
    { 0xF0168, 2, 1, 0x0F0F, "SO1" },
    { 0xF016A, 2, 1, 0, "SOE1" },
    { 0xF0174, 2, 1, 0, "SOL1" },
    { 0xF0180, 2, 8, 0xFFFF, "TCR0%u" },
    { 0xF0190, 2, 8, 0, "TMR0%u" },
    { 0xF01A0, 2, 8, 0, "TSR0%u" },
    { 0xF01B0, 2, 1, 0, "TE0" },
    { 0xF01B2, 2, 1, 0, "TS0" },
    { 0xF01B4, 2, 1, 0, "TT0" },
    { 0xF01B6, 2, 1, 0, "TPS0" },
    { 0xF01B8, 2, 1, 0, "TO0" },
    { 0xF01BA, 2, 1, 0, "TOE0" },
    { 0xF01BC, 2, 1, 0, "TOL0" },
    { 0xF01BE, 2, 1, 0, "TOM0" },
    { 0xF01C0, 2, 4, 0xFFFF, "TCR1%u" },
    { 0xF01C8, 2, 4, 0, "TMR1%u" },
    { 0xF01D0, 2, 4, 0, "TSR1%u" },
    { 0xF01D8, 2, 1, 0, "TE1" },
    { 0xF01DA, 2, 1, 0, "TS1" },
    { 0xF01DC, 2, 1, 0, "TT1" },
    { 0xF01DE, 2, 1, 0, "TPS1" },
    { 0xF01E0, 2, 1, 0, "TO1" },
    { 0xF01E2, 2, 1, 0, "TOE1" },
    { 0xF01E4, 2, 1, 0, "TOL1" },
    { 0xF01E6, 2, 1, 0, "TOM1" },
};
#define NROWS (sizeof(rows) / sizeof(rows[0]))

/* The number of the first register of a row whose names count up. */
static unsigned first_number(uint32_t addr)
{
    switch (addr) {
    case 0xFFF0B: return 11;    /* P11   */
    case 0xFFF14: return 2;     /* SDR12 */
    case 0xFFF2B: return 11;    /* PM11  */
    case 0xFFF2E: return 14;    /* PM14  */
    case 0xFFF44: return 2;     /* SDR02 */
    case 0xFFF64: return 2;     /* TDR02 */
    case 0xF0033: return 3;     /* PU3   */
    case 0xF003B: return 11;    /* PU11  */
    default:      return 0;
    }
}

static const sfr_row *find(uint32_t addr, unsigned *index, unsigned *byte)
{
    for (unsigned i = 0; i < NROWS; i++) {
        uint32_t off = addr - rows[i].addr;

        if (off < (uint32_t)rows[i].size * rows[i].count) {
            *index = off / rows[i].size;
            *byte = off % rows[i].size;
            return &rows[i];
        }
    }
    return NULL;
}

const char *k0r_kx3_sfr_name(uint32_t addr)
{
    static char name[2][16];
    static unsigned turn;
    unsigned index, byte;
    const sfr_row *r = find(addr, &index, &byte);
    char *s = name[turn ^= 1];
    size_t n;

    if (!r) {
        return NULL;
    }
    n = snprintf(s, sizeof(name[0]), r->name, first_number(r->addr) + index);
    if (byte) {
        snprintf(s + n, sizeof(name[0]) - n, "H");
    }
    return s;
}

uint8_t k0r_kx3_sfr_reset(uint32_t addr)
{
    unsigned index, byte;
    const sfr_row *r = find(addr, &index, &byte);

    return r ? r->reset >> (8 * byte) : 0;
}
