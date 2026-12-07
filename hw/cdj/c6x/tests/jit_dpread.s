; A hot loop whose MPYDP reads an ADDDP result's high word in E2, one cycle
; after the ADDDP's low word became readable (SPRUFE8 ADDDP/MPYDP operand
; read cycles). Interpreted and compiled, it must sum x = 1..N exactly.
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
        mvkl    .S2 200000, b0
        mvkh    .S2 200000, b0
loop:
        adddp   .L1 a21:a20, a17:a16, a21:a20   ; i: x += 1.0, high word in i+6
        nop     5
        mpydp   .M1 a17:a16, a21:a20, a23:a22   ; i+6: reads x's high word in i+7
        nop     9
        adddp   .L1 a25:a24, a23:a22, a25:a24   ; sum += x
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
