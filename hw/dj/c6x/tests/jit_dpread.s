; A hot loop whose MPYDP reads an ADDDP result's high word in E2, one cycle
; after the ADDDP's low word became readable (SPRUFE8 ADDDP/MPYDP operand
; read cycles). A second MPYDP reads a src1 high word in E3 that an MV of its
; own packet writes, as an XDJ-AZ mixer biquad does. Interpreted and compiled,
; both must sum x = 1..N exactly.
        .text
        .global _start
_start:
        zero    .L1 a16
        mvkl    .S1 0x3ff00000, a17      ; 1.0
        mvkh    .S1 0x3ff00000, a17
        zero    .L1 a20                  ; x
        zero    .L1 a21
        zero    .L1 a24                  ; sum
        zero    .L1 a25
        zero    .L1 a28                  ; sum of the copies
        zero    .L1 a29
        zero    .L1 a27
        mvkl    .S2 200000, b0
        mvkh    .S2 200000, b0
loop:
        adddp   .L1 a21:a20, a17:a16, a21:a20   ; i: x += 1.0, high word in i+6
        nop     5
        mpydp   .M1 a17:a16, a21:a20, a23:a22   ; i+6: reads x's high word in i+7
        nop     9
        mv      .L1 a22, a26
        mpydp   .M1 a27:a26, a17:a16, a31:a30   ; x's copy, its high word read in E3
||      mv      .S1 a23, a27
        nop     9
        adddp   .L1 a25:a24, a23:a22, a25:a24   ; sum += x
        nop     6
        adddp   .L1 a29:a28, a31:a30, a29:a28
        sub     .S2 b0, 1, b0
        [b0]    b .S1 loop
        nop     5
        nop     6
        idle
        nop
        nop
        nop
        nop
        nop
        nop
        nop
