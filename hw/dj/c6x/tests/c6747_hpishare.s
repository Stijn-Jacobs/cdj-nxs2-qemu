; A program that answers a UHPI host by two blocks of L2, each with its flag in
; its first word: it waits for the host's block, adds the flag to its seven
; words into its own block, sets that block's flag and then clears the host's.
        .text
        .global _start
_start:
        mvkl    .S1 0x1183F000, a4       ; the host's block
        mvkh    .S1 0x1183F000, a4
        mvkl    .S1 0x1183F400, a5       ; the program's
        mvkh    .S1 0x1183F400, a5
wait:
        ldw     .D1T1 *+a4(0), a1        ; a block from the host
        nop     4
        ldw     .D1T1 *+a5(0), a2        ; and the last answer taken
        nop     4
 [!a1]  mvk     .S1 1, a2
        nop     1
 [a2]   b       .S1 wait
        nop     5
        .irp    n, 4, 8, 12, 16, 20, 24, 28
        ldw     .D1T1 *+a4(\n), a6
        nop     4
        add     .L1 a6, a1, a6
        stw     .D1T1 a6, *+a5(\n)
        .endr
        stw     .D1T1 a1, *+a5(0)
        zero    .L1 a3
        stw     .D1T1 a3, *+a4(0)
        b       .S1 wait
        nop     5
