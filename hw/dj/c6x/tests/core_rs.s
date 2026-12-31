; The RS header bit against hand-encoded compact moves (SPRU732J 3.9.2.2, G-1,
; G-2): RS moves only 3-bit register fields to A16-A23/B16-B23; the 5-bit
; srcms:src2 of LSDmvto and dstms:dst of LSDmvfr name any register directly.
; gas cannot emit these under an RS header, and binutils decodes them wrongly,
; so the words are written out by hand. Every decoy register holds a value
; that identifies it if the move reads the wrong one.
        .text
        .global _start
_start:
        mvk     .S2 0x06, b6
        mvk     .S2 0x22, b22
        mvk     .S2 0x19, b19
        mvk     .S1 0x17, a17
        mvk     .S1 0x25, a25
        mvk     .S1 0x16, a16
        mvk     .S1 0x01, a1
        mvk     .S1 0x09, a9
        nop     5
        .align  5
packet:
        .short  0x4307          ; mv .L1 b6,b18       LSDmvto s=1 src2=6 dst=2
        .short  0xB98E          ; mv .S1X b19,a21     LSDmvto s=0 x=1 src2=19 dst=5
        .short  0x24D6          ; mv .D1 a17,a9       LSDmvfr s=0 src2=1 dst=9
        .short  0x9047          ; mv .L2X a16,b4      LSDmvfr s=1 x=1 src2=0 dst=4
        nop
        nop
        nop
        nop
        nop
        .word   0xE0680000      ; header: L1 L2 compact, RS
        nop     5
; Lx3c/Lx1c compares (SPRUFE8B D-9, D-10): dst is A0/A1/B0/B1 under RS too;
; only src2 (3 bits) moves to A16-A23/B16-B23.
        mvk     .S1 0x70, a0
        mvk     .S1 0x71, a1
        mvk     .S2 0x40, b0
        mvk     .S2 0x41, b1
        mvk     .S1 1, a17
        mvk     .S2 5, b23
        mvk     .S1 0, a19
        mvk     .S1 -1, a20
        mvk     .S2 0, b21
        mvk     .S2 0x2C, b16
        mvk     .S2 0x2D, b17
        nop     5
        .align  5
packet2:
        .short  0x28A6          ; cmpeq .L1 1,a17,a1      Lx3c dst=1 src2=1
        .short  0x1BA7          ; || cmplt .L2 0,b23,b1   Lx1c op=0 dst=1 src2=7
        .short  0x71A6          ; cmpgt .L1 1,a19,a0      Lx1c op=1 dst=0 src2=3
        .short  0xF2A7          ; || cmpgtu .L2 1,b21,b0  Lx1c op=3 dst=0 src2=5
        mv      .S1 a1, a10     ; || (header p-bit of hw3)
        .short  0x9A26          ; cmpltu .L1 0,a20,a1     Lx1c op=2 dst=1 src2=4
        .short  0x0C6E          ; nop
        nop
        nop
        nop
        .word   0xE168000D      ; header: words 0,1,3 compact, RS, p(hw0,2,3)
        nop     5
done:
        idle
        b       .S1 done
        nop     5
