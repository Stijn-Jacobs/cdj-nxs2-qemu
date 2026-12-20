/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * How long a transfer on the SPI link between MAIN and the display board
 * takes.
 *
 * The display's RSPI channel 1 (0xE800E800) is the master and drives RSPCK.
 * MAIN's MSIOF1 is the slave: SITMDR1 = 0x62200000 has TRMD clear and no code
 * in MAIN's image stores SITSCR, so MAIN programs no bit rate at all. Both
 * ends of a transfer therefore last what the display's RSPI registers say.
 *
 * Each of the two boards is its own QEMU process and sees only its own
 * registers, so both include this file: the display computes from the live
 * registers, MAIN from the values the display firmware programs.
 */
#ifndef CDJ_NXS2_RSPI_LINK_H
#define CDJ_NXS2_RSPI_LINK_H

/*
 * P1, the clock the RSPI divides. The display firmware's 1 ms tick is CMT
 * CMCOR 0x1045 at P0/8, which makes P0 33.33 MHz, P1 is twice P0 on the
 * SH7269, and the firmware hands 66,670,000 to a driver as its clock rate.
 */
#define SH7269_P1_HZ            66666666

/* What the display firmware's RSPI init at 0x0E500706 leaves programmed.
 * It never writes SSLND or SPND. */
#define CDJ_GUI_RSPI_SPBR       0x02
#define CDJ_GUI_RSPI_SPCMD0     0x8200      /* SCKDEN, 32-bit words, BRDV 0 */
#define CDJ_GUI_RSPI_SPCKD      0x07

/*
 * One word on the wire, in ns: the RSPCK lead (SPCKD), the data bits, the SSL
 * negation delay (SSLND) and the next-access delay (SPND, plus two P1 cycles),
 * with RSPCK = P1 / (2 * (SPBR + 1) * 2^BRDV). A delay whose enable bit in
 * SPCMD is clear is one RSPCK. SSL is taken to toggle on every word (SSLKP
 * clear), which the firmware selects and MAIN's one-word-per-sync MSIOF mode
 * needs.
 *
 * The firmware's values give 8 + 32 + 1 + 1 RSPCK of 6 P1 cycles each, plus 2:
 * 254 P1 cycles, 3.81 us per word and 3.90 ms per 0x400-longword chunk.
 */
static inline int64_t cdj_rspi_word_ns(uint8_t spbr, uint16_t spcmd,
                                       uint8_t spckd, uint8_t sslnd,
                                       uint8_t spnd)
{
    unsigned spb = (spcmd >> 8) & 0xF;
    unsigned bits = (spb & 0xE) == 2 ? 32 : spb == 0xF ? 16 : 8;
    unsigned lead = (spcmd & 0x8000) ? (spckd & 7) + 1 : 1;
    unsigned negate = (spcmd & 0x4000) ? (sslnd & 7) + 1 : 1;
    unsigned next = (spcmd & 0x2000) ? (spnd & 7) + 1 : 1;
    unsigned rspck_p1 = (2 * (spbr + 1)) << ((spcmd >> 2) & 3);
    unsigned word_p1 = (lead + bits + negate + next) * rspck_p1 + 2;

    return (int64_t)word_p1 * 1000000000 / SH7269_P1_HZ;
}

#endif
