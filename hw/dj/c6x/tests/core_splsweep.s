; Interrupts across every cycle of four loops (SPRUFE8B 7.9.2, 7.10.3, 7.13):
; core_test.c pulses INT4 once at each cycle, then twice (every pair, so the
; second also lands in a loop resumed from the first), and compares memory and
; the registers an interrupt may not change with the uninterrupted run.
;   1  SPLOOP  ii 1, 24 iterations   dst1[i] = src[i]
;   2  SPLOOPD ii 2, 24 iterations   dst2[i] = src[i]   (ILC 22, table 7-4)
;   3  SPLOOPW ii 1, 24 iterations   dst3[i] = src[i]   do { } while (--n > 0)
;   4  SPLOOPW ii 3, 10 iterations   dst4[i] = src[i]   do { } while (--n > 0)
; The SPLOOPW loops store in their last cycle and know their exit 4 cycles
; earlier: an interrupted drain must stop on that boundary (7.10.3), or the
; drained iterations past the end store and the return to SPLOOPW stores more.
; Their early stages (load, count, compare) may run fewer times when
; interrupted (7.10.4): those registers are not compared. No instruction in a
; loop may read, over a cross path, a register the cycle before wrote (7.15.2;
; loads are exempt): the C6747 then runs a wrong number of iterations. The ISR keeps IRP
; and ITSR in B20/B21 for the test's tally of where interrupts were taken.
        .text
        .global _start
_start:
        zero    .L1 a15                  ; ISR count, before GIE
        mvkl    .S2 0x00800400, b0
        mvkh    .S2 0x00800400, b0
        mvc     .S2 b0, istp
        mvk     .S2 0x13, b1             ; NMIE + INT4
        mvc     .S2 b1, ier
        mvc     .S2 csr, b2
        or      .L2 1, b2, b2
        mvc     .S2 b2, csr              ; GIE

        mvkl    .S1 0x00810000, a4
        mvkh    .S1 0x00810000, a4
        mvkl    .S2 0x00810400, b6
        mvkh    .S2 0x00810400, b6
        mvk     .S2 24, b1
        mvc     .S2 b1, ilc
        nop     3
        sploop  1
        ldw     .D1T1 *a4++, a5
        nop     4
        mv      .L2X a5, b5
        spkernel 6, 0
||      stw     .D2T2 b5, *b6++

        mvkl    .S1 0x00810000, a6
        mvkh    .S1 0x00810000, a6
        mvkl    .S2 0x00810600, b8
        mvkh    .S2 0x00810600, b8
        mvk     .S2 22, b1
        sploopd 2
||      mvc     .S2 b1, ilc
        ldw     .D1T1 *a6++, a7
        nop     4
        mv      .L2X a7, b7
        nop
        spkernel 3, 0
||      stw     .D2T2 b7, *b8++

        mvkl    .S1 0x00810000, a8
        mvkh    .S1 0x00810000, a8
        mvkl    .S2 0x00810800, b12
        mvkh    .S2 0x00810800, b12
        mvk     .S1 24, a12
  [a1]  sploopw 1
||      mvk     .S1 1, a1
        ldw     .D1T1 *a8++, a9
        add     .S1 -1, a12, a12
        cmplt   .L1 0, a12, a1
        nop     2
        mv      .L2X a9, b11
        spkernel
||      stw     .D2T2 b11, *b12++

        mvkl    .S1 0x00810000, a10
        mvkh    .S1 0x00810000, a10
        mvkl    .S2 0x00810A00, b9
        mvkh    .S2 0x00810A00, b9
        mvk     .S1 10, a13
  [a2]  sploopw 3
||      mvk     .S1 1, a2
        ldw     .D1T1 *a10++, a11
        add     .S1 -1, a13, a13
        cmplt   .L1 0, a13, a2
        nop     2
        mv      .L2X a11, b14
        nop     2
        spkernel
||      stw     .D2T2 b14, *b9++
done:
        idle
        b       .S1 done
        nop     5

        .org    0x480                    ; ISTP 0x00800400 + 4 * 0x20
        b       .S1 isr
        nop     5
        nop
        nop

        .org    0x600
isr:
        add     .L1 1, a15, a15
||      mvc     .S2 irp, b20             ; where it was taken (not compared)
        mvc     .S2 itsr, b21
        b       .S2 irp
        nop     5
