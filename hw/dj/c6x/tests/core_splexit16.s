; The 16-bit SPKERNEL's delay (SPRUGH7 Figure H-5: instruction bit 0 is the
; field's top bit). Post-loop code reuses the loop's store pointer, as the
; XDJ-AZ mixer's converter at 0x11810878 does, and may only once the last
; iteration has stored. gas cannot emit the compact form under a header, so
; that fetch packet's compact words are written out by hand.
        .text
        .global _start
_start:
        mvkl    .S1 0x00810600, a4       ; 8 u16 values
        mvkh    .S1 0x00810600, a4
        mvkl    .S2 0x00810700, b6       ; u32 output
        mvkh    .S2 0x00810700, b6
        mvkl    .S2 0x04020000, b5       ; template
        mvkh    .S2 0x04020000, b5
        mvk     .S2 8, b10
        mvc     .S2 b10, ilc
        nop     3
        .align  5
        sploop  6
        ldhu    .D1T1 *a4++, a3
        nop     4
        add     .L2X b5, a3, b4
        nop     4
        mv      .S2 b4, b7
        nop     5
        mv      .L2 b7, b8
        .short  0x4C6E          ; nop 3
        .short  0x0C6E          ; nop 1
        .short  0x0C6E          ; nop 1
        .short  0x9C67          ; spkernel 3,0 (binutils prints 1,1)
        stw     .D2T2 b8, *b6++
        mv      .L2 b6, b11
||      mvk     .S2 0, b6
        mvk     .L1 1, a3
        nop
        .word   0xE0600008      ; header: words 0 and 1 compact, SPKERNEL || STW
done:
        idle
        b       .S1 done
        nop     5
