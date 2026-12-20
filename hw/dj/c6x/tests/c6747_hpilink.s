; A program a UHPI host boots, for c6747run's -hpilink: it adds the two
; operands at 0x11801000, reads the SYSCFG KICK0 register the host has
; written, stores the sum and that word at 0x11800100, then writes the DSP's
; HPIC with DSPINT (clear) and HINT (set) and spins.
        .text
        .global _start
_start:
        mvkl    .S1 0x11801000, a4       ; operands
        mvkh    .S1 0x11801000, a4
        mvkl    .S1 0x01C14038, a5       ; KICK0
        mvkh    .S1 0x01C14038, a5
        mvkl    .S1 0x11800100, a6       ; results
        mvkh    .S1 0x11800100, a6
        mvkl    .S1 0x01E10030, a7       ; HPIC
        mvkh    .S1 0x01E10030, a7
        ldw     .D1T1 *+a4(0), a0
        ldw     .D1T1 *+a4(4), a1
        ldw     .D1T1 *+a5(0), a2
        nop     4
        add     .L1 a0, a1, a3
        nop     1
        stw     .D1T1 a3, *+a6(0)
        stw     .D1T1 a2, *+a6(4)
        mvk     .S1 6, a8
        stw     .D1T1 a8, *+a7(0)
spin:
        b       .S1 spin
        nop     5
