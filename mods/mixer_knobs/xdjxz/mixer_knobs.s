! SPDX-License-Identifier: GPL-2.0-or-later
!
! The mixer's knobs and faders in the frame the mixer MCU sends the player,
! for the XDJ-XZ's mixer MCU (SH7269, SH-2A, big-endian). patch_image.py
! places this routine in unused RAM and calls it from the frame builder, in
! the place of the builder's last five values and its return.
!
! The MCU keeps what it reads of the mixer in a table of 47 words of 10 bits:
! the panel's knobs, and its own converter's channel faders and crossfader. The
! word behind them, which nothing uses, gets the type of SOUND COLOR FX (0 for
! off, 1 to 6), so that it is sent as one knob more.
! Of the 52 bytes of a frame the builder leaves four words alone, at 2, 22,
! 42 and 50, and the player reads none of them. Each gets one knob:
!
!       bits 15-10  the knob's place in the table, from 1 (0: no knob here)
!       bits  9-0   its value
!
! A knob that moved by more than 2 since it was last sent goes first, the
! search going on where the last frame's stopped, so more than four moving at
! once take turns. The words left over go round the whole table: a smaller
! change, and a player that starts later, gets every value in 12 frames.
!
! In: r3 = the frame + 24, r4 = the panel's version words; the caller's pr is
! on the stack. r0-r7 are free, the builder is done with them.

        .equ    KNOBS,48
        .equ    COLOR,0xA9              ! the type, from the table on
        .equ    FIRST,4                 ! state: the two places before the values
        .equ    END,FIRST+2*KNOBS

        .text
        .global knobs
knobs:
        mov.w   @(8,r4),r0              ! what the builder had left to do
        mov.w   r0,@(20,r3)
        mov.w   @(10,r4),r0
        mov.w   r0,@(22,r3)
        mov.l   last,r4
        mov.w   @r4,r0
        mov.w   r0,@(24,r3)

        add     #-24,r3                 ! r3 = the frame
        mov.l   table,r1
        mov.b   @(COLOR,r1),r0
        mov.w   r0,@(2*(KNOBS-1),r1)
        add     #-FIRST,r1              ! r1 + place = the value now
        mova    state,r0
        mov     r0,r2                   ! r2 + place = the value last sent
        mova    words,r0
        mov     r0,r4                   ! r4 = where the next word goes

        mov.w   @r2,r5                  ! r5 = the place looked at last
        mov     #KNOBS,r6
look:
        bsr     next
        nop
        mov     r5,r0
        mov.w   @(r0,r1),r7
        mov.w   @(r0,r2),r0
        sub     r7,r0
        add     #2,r0
        mov     #4,r7
        cmp/hi  r7,r0                   ! more than 2 up or down?
        bf      still
        bsr     put
        nop
        bt      full
still:
        dt      r6
        bf      look
        mov.w   r5,@r2

        mov.w   @(2,r2),r0              ! the rest: on round the table
        mov     r0,r5
fill:
        bsr     next
        nop
        bsr     put
        nop
        bf      fill
        mov     r5,r0
        mov.w   r0,@(2,r2)
        bra     done
        nop
full:
        mov.w   r5,@r2
done:
        lds.l   @r15+,pr                ! back to the builder's caller
        rts
        nop

next:                                   ! r5 = the place after r5
        add     #2,r5
        mov     #END,r0
        cmp/hs  r0,r5
        bf      1f
        mov     #FIRST,r5
1:      rts
        nop

put:                                    ! the knob at r5 into the next word; T: that was the last
        mov     r5,r0
        mov.w   @(r0,r1),r7
        mov.w   r7,@(r0,r2)
        mov     #3,r0
        shll8   r0
        or      #255,r0
        and     r0,r7
        mov     r5,r0                   ! FIRST + 2 * n -> n + 1
        shlr    r0
        add     #-1,r0
        shll8   r0
        shll2   r0
        or      r0,r7
        mov.w   @r4+,r0
        mov.w   r7,@(r0,r3)
        mov.w   @r4,r0
        rts
        tst     r0,r0

        .align  2
words:  .word   2, 22, 42, 50, 0, 0
state:  .word   END-2, END-2            ! the first look begins at the first knob
        .fill   KNOBS, 2, 0
        .align  2
table:  .long   0xFFF86770              ! patch.py: the table's address
last:   .long   0                       ! the address the replaced code loads
