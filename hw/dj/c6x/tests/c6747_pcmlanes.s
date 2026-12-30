; A program for c6747run's -pcmlink lane options: it sets McASP0 up as a
; four-slot TDM frame, receive serializers AXR0[0], [1], [4] and transmit
; serializers AXR0[3], [6], [7], and gives each direction an EDMA3 channel
; that moves three words per slot event through one 12-word ring in L2:
; the words the receive event brings in are the words the transmit event
; takes out, serializer for serializer, in the same slot.
; Then it spins. DATDLY is RDATDLY and XDATDLY, the bits both directions wait
; after the frame sync, 1 for whole words unless the assembler is given another.
        .macro  poke addr, val
        mvkl    .S1 \addr, a4
        mvkh    .S1 \addr, a4
        mvkl    .S2 \val, b4
        mvkh    .S2 \val, b4
        stw     .D1T2 b4, *a4
        .endm

        .equ    RING,  0x11801000
        .equ    PORT,  0x01D02000
        .equ    PARAM, 0x01C04000
        .equ    MCASP, 0x01D00000
        .ifndef RXFORM
        .equ    RXFORM, 0x80F0
        .equ    RXMASK, 0xFFFFFFFF
        .endif
        .ifndef DATDLY
        .equ    DATDLY, 1
        .endif

        .text
        .global _start
_start:
        ; Channel 0, McASP0 receive: three words (AB-synchronised) from the
        ; data port to the ring, four events to a lap, then the link set.
        poke    PARAM+0x00, 0x00000004        ; OPT: SYNCDIM
        poke    PARAM+0x04, PORT
        poke    PARAM+0x08, 0x00030004        ; BCNT 3, ACNT 4
        poke    PARAM+0x0C, RING
        poke    PARAM+0x10, 0x00040000        ; dst B index 4
        poke    PARAM+0x14, 0x00004400        ; link: set 32
        poke    PARAM+0x18, 0x000C0000        ; dst C index 12
        poke    PARAM+0x1C, 4                 ; CCNT
        poke    PARAM+0x400, 0x00000004
        poke    PARAM+0x404, PORT
        poke    PARAM+0x408, 0x00030004
        poke    PARAM+0x40C, RING
        poke    PARAM+0x410, 0x00040000
        poke    PARAM+0x414, 0x00004400
        poke    PARAM+0x418, 0x000C0000
        poke    PARAM+0x41C, 4
        ; Channel 1, McASP0 transmit: the same ring to the data port.
        poke    PARAM+0x20, 0x00000004
        poke    PARAM+0x24, RING
        poke    PARAM+0x28, 0x00030004
        poke    PARAM+0x2C, PORT
        poke    PARAM+0x30, 0x00000004        ; src B index 4
        poke    PARAM+0x34, 0x00004420        ; link: set 33
        poke    PARAM+0x38, 0x0000000C        ; src C index 12
        poke    PARAM+0x3C, 4
        poke    PARAM+0x420, 0x00000004
        poke    PARAM+0x424, RING
        poke    PARAM+0x428, 0x00030004
        poke    PARAM+0x42C, PORT
        poke    PARAM+0x430, 0x00000004
        poke    PARAM+0x434, 0x00004420
        poke    PARAM+0x438, 0x0000000C
        poke    PARAM+0x43C, 4
        poke    0x01C01030, 3                   ; EESR: channels 0 and 1

        poke    MCASP+0x64, RXMASK            ; RMASK
        poke    MCASP+0xA4, 0xFFFFFFFF        ; XMASK
        poke    MCASP+0x68, DATDLY<<16|RXFORM ; RFMT: 32-bit slots
        poke    MCASP+0xA8, DATDLY<<16|0x80F0 ; XFMT
        poke    MCASP+0x6C, 0x00000200        ; AFSRCTL: RMOD 4 slots
        poke    MCASP+0xAC, 0x00000200        ; AFSXCTL: XMOD 4 slots
        poke    MCASP+0xB0, 0x00000007        ; ACLKXCTL: ASYNC 0
        poke    MCASP+0x78, 0x0F              ; RTDM
        poke    MCASP+0xB8, 0x0F              ; XTDM
        poke    MCASP+0x180, 2                ; SRCTL0: receive
        poke    MCASP+0x184, 2                ; SRCTL1
        poke    MCASP+0x190, 2                ; SRCTL4
        poke    MCASP+0x18C, 1                ; SRCTL3: transmit
        poke    MCASP+0x198, 1                ; SRCTL6
        poke    MCASP+0x19C, 1                ; SRCTL7
        poke    MCASP+0x60, 0x18              ; RGBLCTL: receive running
        ; Release the transmitter a good two slots later: with ASYNC clear
        ; it runs on the receiver's slots, not from its own release.
        mvk     .S1 60, a1
wait:
        sub     .L1 a1, 1, a1
 [a1]   b       .S1 wait
        nop     5
        poke    MCASP+0xA0, 0x1800            ; XGBLCTL: transmit running
spin:
        b       .S1 spin
        nop     5
