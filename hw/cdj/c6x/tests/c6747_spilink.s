; An SPI0 slave the way the XDJ-AZ mixer DSP drives it, for c6747run's
; -spilink: each frame SPIBUF drained, DMA requests off, receive (event 14,
; 128 words) and transmit (event 15, 64 words) parameter sets loaded, requests
; on, GP5[3] toggled, then wait for the receive to complete. Both sets use one buffer and
; the transmit runs first, so each reply is the start of the frame before.
; The parameter sets' image is at 0x11801000, the buffer at 0x11800800.
        .text
        .global _start
_start:
        mvkl    .S1 0x01C41000, a10      ; SPI0
        mvkh    .S1 0x01C41000, a10
        mvkl    .S1 0x01C041C0, a11      ; PaRAM set 14, then 15
        mvkh    .S1 0x01C041C0, a11
        mvkl    .S1 0x01C01000, a12      ; EDMA3 CC global registers
        mvkh    .S1 0x01C01000, a12
        mvkl    .S1 0x01E26064, a13      ; GPIO OUT_DATA45
        mvkh    .S1 0x01E26064, a13
        mvkl    .S1 0x00080000, a15      ; GP5[3]
        mvkh    .S1 0x00080000, a15
        zero    .L1 a14
        mvk     .S1 1, a0
        stw     .D1T1 a0, *+a10(0)       ; GCR0 out of reset
        mvkl    .S1 0x01000000, a0
        mvkh    .S1 0x01000000, a0
        stw     .D1T1 a0, *+a10(4)       ; GCR1 enable, slave
        mvkl    .S1 0xC000, a0
        mvkh    .S1 0xC000, a0
        stw     .D1T1 a0, *+a12(0x30)    ; EESR: events 14 and 15
frame:
drain:
        ldw     .D1T1 *+a10(0x40), a0    ; SPIBUF, until RXEMPTY
        nop     4
        extu    .S1 a0, 0, 31, a0
        [!a0]   b .S1 drain
        nop     5
        mvk     .S1 0x5D, a0
        stw     .D1T1 a0, *+a10(8)       ; INT0: DMA requests off
        mvkl    .S1 0x11801000, a1
        mvkh    .S1 0x11801000, a1
        mv      .L1 a11, a2
        mvk     .S2 16, b0
copy:
        ldw     .D1T1 *a1++, a3
        nop     4
        stw     .D1T1 a3, *a2++
        sub     .S2 b0, 1, b0
        [b0]    b .S1 copy
        nop     5
        mvkl    .S1 0x1005D, a0
        mvkh    .S1 0x1005D, a0
        stw     .D1T1 a0, *+a10(8)       ; INT0: DMA requests on
        xor     .L1 a14, a15, a14
        stw     .D1T1 a14, *+a13(0)      ; ready
wait:
        ldw     .D1T1 *+a12(0x68), a0    ; IPR
        nop     4
        extu    .S1 a0, 17, 31, a0       ; bit 14
        [!a0]   b .S1 wait
        nop     5
        mvkl    .S1 0x4000, a0
        mvkh    .S1 0x4000, a0
        stw     .D1T1 a0, *+a12(0x70)    ; ICR
        b       .S1 frame
        nop     5
