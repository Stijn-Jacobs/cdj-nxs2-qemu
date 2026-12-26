; SPDX-License-Identifier: GPL-2.0-or-later
;
; The resampling loop of both players' dsp_keyshiftdsp.s: b0 output samples of
; each channel, read from the scratch copies at a20 (left) and b20 (right)
; with a cubic through four frames, and then the last 5 of the a19 frames that
; were pulled moved to the front of the copies.
;
; In: a24 the position and a16 the step, both Q20; a30, b30 where the samples
; go; a25 2^-20, a26 0.5, a27 1.5, a28 1.0, a29 2.5.
sample:
        shru    .S1     a24, 20, a2
        extu    .S1     a24, 12, 12, a9                 ; the fraction, Q20
        sub     .L1     a2, 1, a2                       ; k - 1
        mv      .L2X    a2, b19
        addaw   .D1     a20, a2, a3
        addaw   .D2     b20, b19, b18
        ldw     .D1T1   *+a3(0), a4                     ; x[k - 1]
||      ldw     .D2T2   *+b18(0), b4
        ldw     .D1T1   *+a3(4), a5                     ; x[k]
||      ldw     .D2T2   *+b18(4), b5
        ldw     .D1T1   *+a3(8), a6                     ; x[k + 1]
||      ldw     .D2T2   *+b18(8), b6
        ldw     .D1T1   *+a3(12), a7                    ; x[k + 2]
||      ldw     .D2T2   *+b18(12), b7
        intsp   .L1     a9, a9
        nop     3
        mpysp   .M1     a25, a9, a9                     ; f
        nop     3
        mpysp   .M1     a9, a26, a21                    ; f / 2
        mpysp   .M1     a9, a9, a31                     ; f^2
        mpysp   .M1     a9, a27, a18                    ; 3f / 2
        nop     3
        subsp   .L1     a28, a21, a23                   ; 1 - f / 2
        subsp   .L1     a21, a26, a8                    ; f / 2 - 1 / 2
        subsp   .L1     a18, a29, a18                   ; 3f / 2 - 5 / 2
        nop     3
        mpysp   .M1     a9, a23, a23                    ; f - f^2 / 2
        mpysp   .M1     a31, a8, a8                     ; w2 = f^3 / 2 - f^2 / 2
        mpysp   .M1     a31, a18, a18                   ; f^2 (3f / 2 - 5 / 2)
        nop     3
        subsp   .L1     a23, a26, a23                   ; f - f^2 / 2 - 1 / 2
        addsp   .L1     a28, a18, a18                   ; w0 = 1 + f^2 (3f / 2 - 5 / 2)
        nop     3
        mpysp   .M1     a9, a23, a23                    ; wm1 = f^2 - f^3 / 2 - f / 2
        nop     3
        addsp   .L1     a23, a18, a31
        nop     3
        addsp   .L1     a31, a8, a31
        nop     3
        subsp   .L1     a28, a31, a21                   ; w1 = 1 - wm1 - w0 - w2
        nop     3
        mv      .L2X    a23, b26
        mv      .L2X    a18, b27
        mv      .L2X    a21, b28
        mv      .L2X    a8, b29
        mpysp   .M1     a4, a23, a4                     ; the four terms, both channels
||      mpysp   .M2     b4, b26, b4
        mpysp   .M1     a5, a18, a5
||      mpysp   .M2     b5, b27, b5
        mpysp   .M1     a6, a21, a6
||      mpysp   .M2     b6, b28, b6
        mpysp   .M1     a7, a8, a7
||      mpysp   .M2     b7, b29, b7
        nop     3
        addsp   .L1     a4, a5, a4
||      addsp   .L2     b4, b5, b4
        addsp   .L1     a6, a7, a6
||      addsp   .L2     b6, b7, b6
        nop     3
        addsp   .L1     a4, a6, a4
||      addsp   .L2     b4, b6, b4
        nop     3
        stw     .D1T1   a4, *a30++
||      stw     .D2T2   b4, *b30++
        add     .L1     a24, a16, a24
        sub     .L2     b0, 1, b0
  [b0]  b       .S1     sample
        nop     5

        ; the last 5 frames of the copy are the next pass's history
        addaw   .D1     a20, a19, a3
        mv      .L2X    a19, b19
        addaw   .D2     b20, b19, b18
        ldw     .D1T1   *+a3(0), a4
||      ldw     .D2T2   *+b18(0), b4
        ldw     .D1T1   *+a3(4), a5
||      ldw     .D2T2   *+b18(4), b5
        ldw     .D1T1   *+a3(8), a6
||      ldw     .D2T2   *+b18(8), b6
        ldw     .D1T1   *+a3(12), a7
||      ldw     .D2T2   *+b18(12), b7
        ldw     .D1T1   *+a3(16), a8
||      ldw     .D2T2   *+b18(16), b9
        nop     4
        stw     .D1T1   a4, *+a20(0)
||      stw     .D2T2   b4, *+b20(0)
        stw     .D1T1   a5, *+a20(4)
||      stw     .D2T2   b5, *+b20(4)
        stw     .D1T1   a6, *+a20(8)
||      stw     .D2T2   b6, *+b20(8)
        stw     .D1T1   a7, *+a20(12)
||      stw     .D2T2   b7, *+b20(12)
        stw     .D1T1   a8, *+a20(16)
||      stw     .D2T2   b9, *+b20(16)
