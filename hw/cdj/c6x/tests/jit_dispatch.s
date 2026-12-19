; A loop that calls a function and returns through B3, landing with nothing
; in flight, and in the function a write under a condition that holds every
; other pass, read through the cross path in the next cycle: a stall on the
; passes where it was written. Interpreted and compiled, the registers and the
; cycle count at the end must match.
        .text
        .global _start
_start:
        mvkl    .S2 100000, b0
        mvkh    .S2 100000, b0
        zero    .L1 a4
        zero    .L2 b5
        zero    .L1 a1
loop:
        b       .S1 func
        addkpc  .S2 back, b3, 4
back:
        sub     .S2 b0, 1, b0
  [b0]  b       .S1 loop
        nop     5
        idle
        nop
        nop
        nop
        nop
        nop
        nop
        nop
func:
        xor     .L1 1, a1, a1
  [a1]  add     .L1 3, a4, a4
        add     .L2X b5, a4, b5
        b       .S2 b3
        nop     5
