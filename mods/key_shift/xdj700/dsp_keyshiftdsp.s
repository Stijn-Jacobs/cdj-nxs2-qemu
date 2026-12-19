; SPDX-License-Identifier: GPL-2.0-or-later
;
; Key shift for the XDJ-700's C6747 program (MAIN 1.15), the DSP half: the
; pitch moves by n semitones and the tempo stays at the speed MAIN sends.
;
; The program plays through its resampler, which moves pitch and tempo
; together, or, with MASTER TEMPO, through a phase vocoder that stretches the
; stream by the speed r and keeps its pitch. With a shift the vocoder always
; runs, and the stream is resampled by p = 2^(n/12) on its way in, between
; the per-channel rings the step fills and the staging buffers the vocoder
; reads. The resampled stream carries pitch p and runs p times fast, so the
; vocoder stretches it by r / p: the tempo comes back to r and the pitch
; stays p. The vocoder still takes 512 r source frames a hop, as stock
; MASTER TEMPO does at speed r.
;
; The vocoder's step 0xC001CBF4 runs once per state, 32 states a hop. In
; state 0 it shifts the staging buffers by the hop (0xC001CB28), appends the
; hop frames the rings hold to their tails (0xC001CB80, an EDMA copy from
; 0x80000000 / 0x80001000 to 0x8000F000 / 0x80012000 less the hop), and
; forms the next hop, 512 r with a carry, into DP+496. In every state it then
; takes its share of that hop, hop / 32 or one more, from the head of the
; stream FIFO at 0x1182AD70 into the rings, and its caller drops that many
; frames from the FIFO.
;
; n is the low half of the block's word 5, which the program publishes to
; 0x1182DEBE and never reads; 0 there, all a stock MAIN ever sends, is no
; shift, and then every hook below leaves the program's values as they were.
;
;   ks_mt        the state handler's call of the setter 0xC0009E6C at
;                0xC00033C0: its MASTER TEMPO argument b4, the MT word, or 1
;                with a shift, so the setter engages the vocoder with MT off
;   ks_mt_load   the same for the load path's setter 0xC0009B38 at 0xC00040B0
;   ks_hop       the step's speed read for the hop (0xC001CC34): r / p in
;                place of r, and p kept for the hop's pulls and its append
;   ks_pull      the step's hop read for the pulls (0xC001CD34): floor(carry
;                + hop p) source frames over the 32 states in place of hop
;   ks_append    the step's call of the append (0xC001CC30): the hop frames
;                interpolated from the rings at step p, written back to the
;                rings ahead of the append, which copies them on as before
;
; r / p is held to at most 2, the vocoder's own bound on r: past it the shift
; gives way (p = r / 2), so the tempo still follows the fader. With a shift r
; is held below 2 - 1/128, so that hop p, the frames the rings take, stays
; below their 1024.
;
; The interpolation is the 4-point cubic Hermite, in a scratch copy per
; channel: the last 5 source frames of the hop before, then the frames
; pulled for this one. Positions are Q20 in that copy; a hop's first output
; sits at 2 + the fraction the hop before carried over.
;
; Every float operation is waited out in full (3 delay slots for MPYSP,
; ADDSP, SUBSP, INTSP and SPINT, 4 for a load, 5 for a branch).

; The program's own addresses, as MAIN 1.15 has them. The assembled words are
; patched at the mvkl / mvkh pairs that build them (DSP_SYMBOLS in patch.py)
; with the addresses of the program being patched.
        .set    PUBLISHED_SHIFT, 0x1182DEBE
        .set    SETTER, 0xC0009E6C
        .set    SETTER_LOAD, 0xC0009B38
        .set    APPEND, 0xC001CB80
        .set    HOP, 496                        ; DP+496, the hop in frames
        .set    SPEED, 316                      ; DP+316, the speed in Q20
        .set    RING_L, 0x80000000
        .set    RING_R, 0x80001000
        .set    R_MAX, 0x001FE000               ; 2 - 1/128, Q20
        .set    HISTORY, 5
        .set    SCRATCH_WORDS, 1032             ; history, 1024 frames, the 4-point reach

        .text

; The program's edits branch here, at fixed offsets: ks_mt, ks_mt_load,
; ks_hop, ks_pull, ks_append.
        b       .S2     ks_mt
        nop     5
        b       .S2     ks_mt_load
        nop     5
        b       .S2     ks_hop
        nop     5
        b       .S2     ks_pull
        nop     5
        b       .S2     ks_append
        nop     5
        .p2align 5

; active, p (Q20), carry (Q20), switched on
ks_state:
        .word   0, 0, 0, 0
; 2^(n / 12) for n = -12..12
ks_ratio:
        .word   0x3F000000, 0x3F079C7D, 0x3F0FACD6, 0x3F1837F0, 0x3F214518, 0x3F2ADC08, 0x3F3504F3
        .word   0x3F3FC887, 0x3F4B2FF5, 0x3F5744FD, 0x3F6411F0, 0x3F71A1BF, 0x3F800000, 0x3F879C7D
        .word   0x3F8FACD6, 0x3F9837F0, 0x3FA14518, 0x3FAADC08, 0x3FB504F3, 0x3FBFC887, 0x3FCB2FF5
        .word   0x3FD744FD, 0x3FE411F0, 0x3FF1A1BF, 0x40000000
        .p2align 5

; b4 = MT word | (n != 0), then on to the setter. From the setter call's own
; branch, after its delay slots have loaded b4 and set b3; the setter does not
; read a16, b16 or b17.
ks_mt_load:
        mvkl    .S2     SETTER_LOAD, b17
        mvkh    .S2     SETTER_LOAD, b17
        b       .S1     mt
        nop     5
ks_mt:
        mvkl    .S2     SETTER, b17
        mvkh    .S2     SETTER, b17
mt:
        mvkl    .S1     PUBLISHED_SHIFT, a16
        mvkh    .S1     PUBLISHED_SHIFT, a16
        ldh     .D1T1   *a16, a16
        nop     4
        b       .S2     b17
        cmpeq   .L2X    0, a16, b16
        xor     .L2     1, b16, b16
        or      .L2     b16, b4, b4
        nop     2

; b6 = the speed the hop and the vocoder are formed from: r, or r / p with a
; shift. From callp in place of ldw *+b14(316),b6; b3 is free in the step
; until it reloads it. Uses a0, a1, a16-a23, b0, b1, b16, b17.
ks_hop:
        mvkl    .S1     PUBLISHED_SHIFT, a16
        mvkh    .S1     PUBLISHED_SHIFT, a16
        mvkl    .S1     ks_state, a17
        mvkh    .S1     ks_state, a17
        ldh     .D1T1   *a16, a1                        ; n
        ldw     .D1T1   *+a17(0), a0                    ; active on the hop before
        ldw     .D2T2   *+b14(SPEED), b6                ; r, Q20
        nop     4
  [!a1] b       .S1     hop_off
        mvkl    .S1     ks_ratio, a18
        mvkh    .S1     ks_ratio, a18
        add     .L1     12, a1, a19
        sub     .L1     12, a1, a20
        mvkl    .S2     R_MAX, b16
        mvkh    .S2     R_MAX, b16
        ldw     .D1T1   *+a18[a20], a20                 ; 1 / p = p(-n)
        ldw     .D1T1   *+a18[a19], a21                 ; p
        cmpgtu  .L2     b6, b16, b0
  [b0]  mv      .L2     b16, b6                         ; r below R_MAX
        mvkl    .S1     0x4A000000, a22                 ; 2.0, Q20
        mvkh    .S1     0x4A000000, a22
        intspu  .L2     b6, b17
        mvkl    .S1     0x49800000, a23                 ; 2^20
        mvkh    .S1     0x49800000, a23
        nop     2
        mpysp   .M2X    b17, a20, b17                   ; r / p, Q20
        mpysp   .M1     a21, a23, a21
        nop     3
        cmpgtsp .S2X    b17, a22, b1                    ; past 2: the shift gives way
        spint   .L1     a21, a21                        ; p, Q20
        nop     3
  [b1]  shru    .S1X    b6, 1, a21                      ; p = r / 2
  [b1]  mv      .L2X    a22, b17
        spint   .L2     b17, b6                         ; r / p, Q20
        nop     3
        stw     .D1T1   a21, *+a17(4)
  [a0]  b       .S2     b3
  [!a0] mvk     .S1     1, a19                          ; switched on: no carry and a clear history
  [!a0] stw     .D1T1   a19, *+a17(0)
  [!a0] stw     .D1T1   a19, *+a17(12)
  [!a0] zero    .L1     a19
  [!a0] stw     .D1T1   a19, *+a17(8)
        b       .S2     b3
        nop     5
hop_off:
        zero    .L1     a19
        stw     .D1T1   a19, *+a17(0)
        b       .S2     b3
        nop     5

; b8 = the frames the hop takes from the stream over its 32 states. From
; callp in place of ldw *+b14(496),b8; b0, b9 and b31 are the step's and
; kept, b3 is free. Uses a1, a16-a19.
ks_pull:
        ldw     .D2T2   *+b14(HOP), b8
        mvkl    .S1     ks_state, a16
        mvkh    .S1     ks_state, a16
        ldw     .D1T1   *+a16(0), a1                    ; active
        ldw     .D1T1   *+a16(4), a17                   ; p, Q20
        ldw     .D1T1   *+a16(8), a18                   ; carry, Q20
        nop     4
        mpy32   .M1X    a17, b8, a19
        nop     3
        add     .L1     a18, a19, a19
        b       .S2     b3
        nop     4
  [a1]  shru    .S2X    a19, 20, b8

; The append, by callp from the step with b3 the way back: with a shift and
; a hop, the hop's outputs go to the rings' first hop words, then on to the
; append with nothing else changed. a10-a15 and b10-b15 are kept.
ks_append:
        mvkl    .S2     ks_state, b16
        mvkh    .S2     ks_state, b16
        ldw     .D2T2   *+b16(0), b0                    ; active
        ldw     .D2T2   *+b14(HOP), b6                  ; the hop, at least 1 to resample
        mvkl    .S2     APPEND, b17
        mvkh    .S2     APPEND, b17
        nop     3
  [b0]  cmplt   .L2     0, b6, b0
  [!b0] b       .S2     b17
        nop     5

        ldw     .D2T1   *+b16(4), a16                   ; p, Q20
        ldw     .D2T1   *+b16(8), a17                   ; carry, Q20
        ldw     .D2T2   *+b16(12), b1                   ; switched on
        mvkl    .S1     ks_scratch_l, a20
        mvkh    .S1     ks_scratch_l, a20
        mvkl    .S2     ks_scratch_r, b20
        mvkh    .S2     ks_scratch_r, b20
        mpy32   .M1X    a16, b6, a18
        nop     3
        add     .L1     a17, a18, a18                   ; carry + hop p
        shru    .S1     a18, 20, a19                    ; N, the frames pulled
        extu    .S1     a18, 12, 12, a18                ; the carry of the next hop
        stw     .D2T1   a18, *+b16(8)
        zero    .L1     a21
        zero    .L2     b21
  [b1]  stw     .D1T1   a21, *+a20(0)
  [b1]  stw     .D2T2   b21, *+b20(0)
  [b1]  stw     .D1T1   a21, *+a20(4)
  [b1]  stw     .D2T2   b21, *+b20(4)
  [b1]  stw     .D1T1   a21, *+a20(8)
  [b1]  stw     .D2T2   b21, *+b20(8)
  [b1]  stw     .D1T1   a21, *+a20(12)
  [b1]  stw     .D2T2   b21, *+b20(12)
  [b1]  stw     .D1T1   a21, *+a20(16)
  [b1]  stw     .D2T2   b21, *+b20(16)
        stw     .D2T2   b21, *+b16(12)

        ; scratch[5..5 + N) = ring[0..N)
        mvkl    .S1     RING_L, a22
        mvkh    .S1     RING_L, a22
        mvkl    .S2     RING_R, b22
        mvkh    .S2     RING_R, b22
        addk    .S1     4 * HISTORY, a20
        addk    .S2     4 * HISTORY, b20
        mv      .L2X    a19, b0
  [!b0] b       .S1     copied
        nop     5
copy:
        ldw     .D1T1   *a22++, a23
||      ldw     .D2T2   *b22++, b23
        sub     .L2     b0, 1, b0
        nop     3
        stw     .D1T1   a23, *a20++
||      stw     .D2T2   b23, *b20++
  [b0]  b       .S1     copy
        nop     5
copied:
        mvkl    .S1     ks_scratch_l, a20
        mvkh    .S1     ks_scratch_l, a20
        mvkl    .S2     ks_scratch_r, b20
        mvkh    .S2     ks_scratch_r, b20

        ; the hop outputs, from 2 + carry at step p, to ring[0..hop)
        mvk     .S1     2, a24
        shl     .S1     a24, 20, a24
        add     .L1     a24, a17, a24
        mvkl    .S1     0x35800000, a25                 ; 2^-20
        mvkh    .S1     0x35800000, a25
        mvkl    .S1     0x3F000000, a26                 ; 0.5
        mvkh    .S1     0x3F000000, a26
        mvkl    .S1     0x3FC00000, a27                 ; 1.5
        mvkh    .S1     0x3FC00000, a27
        mvkl    .S1     0x3F800000, a28                 ; 1.0
        mvkh    .S1     0x3F800000, a28
        mvkl    .S1     0x40200000, a29                 ; 2.5
        mvkh    .S1     0x40200000, a29
        mvkl    .S1     RING_L, a30
        mvkh    .S1     RING_L, a30
        mvkl    .S2     RING_R, b30
        mvkh    .S2     RING_R, b30
        mv      .L2     b6, b0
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

        ; the last 5 frames of the copy are the next hop's history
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
        b       .S2     b17
        nop     5
        .p2align 5

ks_scratch_l:
        .space  4 * SCRATCH_WORDS
ks_scratch_r:
        .space  4 * SCRATCH_WORDS
