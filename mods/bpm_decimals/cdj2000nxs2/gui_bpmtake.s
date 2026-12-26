! SPDX-License-Identifier: GPL-2.0-or-later
!
! The BPM to hundredths as it reaches the display, for the CDJ-2000NXS2
! display firmware (SH7269, SH-2A, big-endian). MAIN sends it in the top half
! of the deck state's word for the screen's brightness (main_bpm100.s), of
! which the display uses the lower half alone.
!
! A hook where the display is about to copy a new deck state (r5 = the
! message's state) to where its screens read it. It takes the BPM out, leaves
! the word as the firmware's MAIN sends it, and hands the BPM to
! gui_bpmdraw.s: the word at +8 of that routine, whose address is in the call
! at its place. Without that call (the place still holds the firmware's code)
! there is nobody to hand it to.
!
! MAIN's hundredths can be one state older than its BPM x 10 beside them, so
! while the tempo moves the two may differ a little. Further apart than 2 BPM
! (a track just loaded, or no track) they do not belong together, and 0 is
! handed over: the display shows one decimal. So it does for the one state in
! which only the hundredths have reached 100 BPM, as the firmware then still
! hides the hundreds digit.
!
! MAIN sets the brightness again several times a second, and a state that goes
! out before the Player's next pass has no hundredths. The last ones are kept
! for that, for 100 states and no longer: a dimmed screen's states have none.
!
! r0-r7 are clobbered.

        .text
        .global bpmtake
bpmtake:
        mov.l   @(20,r4),r1             ! the r5 the hook was entered with
        mov     #104,r0
        mov.l   @(r0,r1),r2             ! r2 = the BPM x 10, -1 for no track
        movi20  #0x1d0,r0
        add     r0,r1
        mov.w   @r1,r6
        extu.w  r6,r6                   ! r6 = the BPM x 100, 0 from a stock MAIN
        mov     #0,r0
        mov.w   r0,@r1

        mova    kept,r0
        tst     r6,r6
        bt      4f
        mov.l   r6,@r0
        mov     #100,r1
        bra     5f
        mov.l   r1,@(4,r0)
4:      mov.l   @(4,r0),r1
        tst     r1,r1
        bt      5f
        add     #-1,r1
        mov.l   r1,@(4,r0)
        mov.l   @r0,r6
5:
        mov     r2,r3
        mov     #10,r0
        mulr    r0,r3
        mov     r6,r1
        sub     r3,r1
        movi20  #200,r0
        add     r0,r1
        movi20  #400,r0
        cmp/hi  r0,r1
        bt      1f
        movi20  #1000,r0
        cmp/hs  r0,r2
        bt      2f
        movi20  #10000,r0
        cmp/hs  r0,r6
        bf      2f
1:      mov     #0,r6

2:      mov.l   place,r1
        mov.w   @r1,r0
        movi20  #0x4f22,r2              ! sts.l pr,@-r15, the call's first instruction
        cmp/eq  r2,r0
        bf      3f
        mov.l   @(12,r1),r1             ! the routine it calls
        mov.l   r6,@(8,r1)
3:      rts
        nop

        .p2align 2
place:  .long   0x0e51869c              ! draw an image widget
kept:   .long   0                       ! the last hundredths
        .long   0                       ! for how many states more
