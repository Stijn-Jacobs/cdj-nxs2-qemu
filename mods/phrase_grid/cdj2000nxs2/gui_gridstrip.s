! SPDX-License-Identifier: GPL-2.0-or-later
!
! Phrase markers on the overview strip, for the CDJ-2000NXS2 display firmware
! (SH7269, SH-2A, big-endian). This replaces the minute markers under the
! track's overview waveform. The markers keep the firmware's own look (white,
! 1 x 8 pixels at y 60 of the strip, x 9 + position), but stand at the start
! of every phrase instead of every minute: every 32 beats from the beat hot
! cue A is on, or from the grid's first downbeat when there is no hot cue A
! (as gui_gridtick.s counts them). Each phrase is a band of blue between its
! markers (the blue of the player's own selected beat box), in four shades in
! turn (full, 75, 50 and 25 % over black), so the phrases can be counted at a
! glance. A track without a beat grid keeps its minute markers.
!
! The strip is 600 pixels for the whole track. The timeline block at
! 0xfff88074 holds the track's length in the same 1/150 s samples the beat
! grid is placed in: beat i sits at sample (time + offset) * 150 / 1000 (see
! gui_gridtick.s for the grid block), so its marker goes at
! 9 + sample * 600 / length.
!
! The pen and the rectangle go through the firmware's own drawing calls, with
! its drawing context: setpen(ctx, 1, colour) and fillrect(ctx, {x, y, w, h}),
! both taking their last argument by value on the stack.
!
! r0-r7 are clobbered.

        .text
        .global gridstrip
gridstrip:
        sts.l   pr,@-r15
        mov.l   r14,@-r15
        mov.l   r8,@-r15
        mov.l   r9,@-r15
        mov.l   r10,@-r15
        mov.l   r11,@-r15
        mov.l   r12,@-r15
        mov.l   r13,@-r15

        ! the pen: white, as the minute markers were
        mov     #-1,r0
        mov.l   r0,@-r15
        mov.l   ctxp,r1
        mov.l   @r1,r4
        mov     #1,r5
        mov.l   setpen,r1
        jsr     @r1
        nop
        add     #4,r15

        mov.l   tline,r1
        mov.l   @r1,r8                  ! r8 = track length, samples
        tst     r8,r8
        bf      10f
        bra     9f                      ! (too far for bt)
        nop
10:
        mov.l   grid,r9
        mov.l   @(12,r9),r10            ! r10 = beat count
        tst     r10,r10
        bf      20f
        bra     5f                      ! no beat grid: the minute markers
        nop
20:     mov     #32,r14                 ! a phrase is 32 beats
        mov.w   @(4,r9),r0
        mov     r0,r11                  ! r11 = grid offset, ms
        add     #16,r9                  ! r9 = the beat list: {u32 ms, u32 beat in bar}

        mova    prevx,r0
        mov     #-1,r1
        mov.l   r1,@r0                  ! no marker yet
        mov     #0,r1
        mov.l   r1,@(4,r0)              ! markers drawn

        ! r12 = the first phrase's beat: the first one at hot cue A (to 50 ms
        ! before it, for rounding), when A is set and in the grid
        mov.l   cues,r1
        mov.l   @(20,r1),r0
        tst     r0,r0
        bt      12f                     ! no hot cue A
        mov.l   @(24,r1),r13
        mov     #-1,r0
        cmp/eq  r0,r13
        bt      12f
        movi20  #1000,r0
        mulr    r0,r13
        movi20  #7500,r0
        sub     r0,r13                  ! r13 = (A's time - 50 ms) * 150
        mov     #0,r12
11:     cmp/hs  r10,r12
        bt      12f                     ! A past the grid's end
        mov     r12,r0
        shll2   r0
        shll    r0
        mov.l   @(r0,r9),r0
        add     r11,r0
        mov     #-106,r1
        extu.b  r1,r1                   ! 150
        mulr    r0,r1
        cmp/ge  r13,r1
        bt      2f
        bra     11b
        add     #1,r12

        ! else r12 = the first downbeat
12:     mov     #0,r12
1:      cmp/hs  r10,r12
        bt      9f
        mov     r12,r0
        shll2   r0
        shll    r0
        add     #4,r0
        mov.l   @(r0,r9),r0
        cmp/eq  #1,r0
        bt      2f
        bra     1b
        add     #1,r12

        ! a marker at every 32 beats from it, each phrase a band
2:      cmp/hs  r10,r12
        bt      8f
        mov     r12,r0
        shll2   r0
        shll    r0
        mov.l   @(r0,r9),r13
        add     r11,r13
        cmp/pz  r13                     ! a beat a negative grid offset puts
        bf      7f                      ! before the track start: no marker
        mov     #-106,r0
        extu.b  r0,r0                   ! 150
        mulr    r0,r13
        movi20  #1000,r0
        divu    r0,r13                  ! r13 = the beat's sample
        cmp/hi  r8,r13                  ! past the track's end: none either,
        bt      7f                      ! as the firmware places none there
        movi20  #600,r0
        mulr    r0,r13
        mov     r8,r0
        divu    r0,r13
        add     #9,r13                  ! r13 = x on the strip

        bsr     band                    ! the phrase before this one
        mov     r13,r5
        mova    prevx,r0
        mov.l   r13,@r0
        mov.l   @(4,r0),r1
        add     #1,r1
        mov.l   r1,@(4,r0)

        add     #-12,r15                ! fillrect(ctx, {x, 60, 1, 8})
        mov.l   r13,@r15
        mov     #60,r0
        mov.l   r0,@(4,r15)
        mov     #1,r0
        mov.w   r0,@(8,r15)
        mov     #8,r0
        mov.w   r0,@(10,r15)
        mov.l   ctxp,r1
        mov.l   @r1,r4
        mov     r15,r5
        mov.l   fillrect,r1
        jsr     @r1
        nop
        add     #12,r15

7:      bra     2b
        add     r14,r12

        ! the last phrase runs to the strip's end
8:      movi20  #609,r5
        bsr     band
        nop
        bra     9f
        nop

        ! no grid: the minute markers, as the firmware draws them: one a minute
        ! for 1-15 whole minutes (none past that), 36000 / seconds apart
5:      mov     r8,r13
        mov     #-106,r0
        extu.b  r0,r0                   ! 150
        divu    r0,r13                  ! r13 = seconds
        tst     r13,r13
        bt      9f
        mov     r13,r11
        mov     #60,r0
        divu    r0,r11                  ! r11 = whole minutes
        tst     r11,r11
        bt      9f
        mov     #15,r0
        cmp/hi  r0,r11
        bt      9f
        movi20  #36000,r10
        mov     r13,r0
        divu    r0,r10                  ! r10 = pixels a minute
        mov     r10,r13
        add     #9,r13                  ! r13 = x of minute 1
6:      add     #-12,r15                ! fillrect(ctx, {x, 60, 1, 8})
        mov.l   r13,@r15
        mov     #60,r0
        mov.l   r0,@(4,r15)
        mov     #1,r0
        mov.w   r0,@(8,r15)
        mov     #8,r0
        mov.w   r0,@(10,r15)
        mov.l   ctxp,r1
        mov.l   @r1,r4
        mov     r15,r5
        mov.l   fillrect,r1
        jsr     @r1
        nop
        add     #12,r15
        dt      r11
        bf/s    6b
        add     r10,r13

9:      mov.l   @r15+,r13
        mov.l   @r15+,r12
        mov.l   @r15+,r11
        mov.l   @r15+,r10
        mov.l   @r15+,r9
        mov.l   @r15+,r8
        mov.l   @r15+,r14
        lds.l   @r15+,pr
        rts
        nop

        ! band: fill the marker row from just after the last marker (prevx)
        ! up to r5, in the next of the four shades. r0-r7 clobbered.
band:   mova    prevx,r0
        mov.l   @r0,r6
        cmp/pz  r6
        bf      1f                      ! no marker yet
        add     #1,r6                   ! r6 = x
        mov     r5,r7
        sub     r6,r7                   ! r7 = width
        cmp/pl  r7
        bf      1f
        mov.l   @(4,r0),r1
        add     #-1,r1                  ! the phrase's number, from 0
        mov     #3,r2
        and     r2,r1
        shll2   r1
        mova    shades,r0
        add     r1,r0
        mov.l   @r0,r2                  ! its shade
        sts.l   pr,@-r15
        mov.l   r6,@-r15
        mov.l   r7,@-r15
        mov.l   r2,@-r15                ! setpen(ctx, 1, shade)
        mov.l   ctxp,r1
        mov.l   @r1,r4
        mov     #1,r5
        mov.l   setpen,r1
        jsr     @r1
        nop
        add     #4,r15
        mov.l   @r15+,r7
        mov.l   @r15+,r6
        add     #-12,r15                ! fillrect(ctx, {x, 60, width, 8})
        mov.l   r6,@r15
        mov     #60,r0
        mov.l   r0,@(4,r15)
        mov     r7,r0
        mov.w   r0,@(8,r15)
        mov     #8,r0
        mov.w   r0,@(10,r15)
        mov.l   ctxp,r1
        mov.l   @r1,r4
        mov     r15,r5
        mov.l   fillrect,r1
        jsr     @r1
        nop
        add     #12,r15
        mov     #-1,r0                  ! the pen white again, for the markers
        mov.l   r0,@-r15
        mov.l   ctxp,r1
        mov.l   @r1,r4
        mov     #1,r5
        mov.l   setpen,r1
        jsr     @r1
        nop
        add     #4,r15
        lds.l   @r15+,pr
1:      rts
        nop

        .p2align 2
ctxp:   .long   0x1c041c18              ! -> the drawing context
setpen: .long   0x0e505a2e
fillrect: .long 0x0e507ab8
tline:  .long   0xfff88074
cues:   .long   0x0e604f10              ! the hot cues, A at +16
grid:   .long   0x0e5bc26c
prevx:  .long   0                       ! the last marker's x, -1 for none yet
nbands: .long   0                       ! markers drawn so far
shades: .long   0x003cffff              ! the four phrase shades, in turn:
        .long   0x002dbfff              ! blue (0, 60, 255) at 100, 75, 50
        .long   0x001e80ff              ! and 25 % over black (the pen is
        .long   0x000f40ff              ! R, G, B, A)
