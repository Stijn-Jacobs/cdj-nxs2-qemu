! SPDX-License-Identifier: GPL-2.0-or-later
!
! Phrase marks on the zoomed waveform, for the CDJ-2000NXS2 display firmware
! (SH7269, SH-2A, big-endian). This replaces the downbeat tick of the waveform's
! beat grid. The tick is drawn exactly as the firmware draws it (rows 0-11 of the
! canvas column, mirrored below the waveform by the renderer), but green
! instead of red when the downbeat starts a phrase: every 32 beats from the
! beat hot cue A is on, or from the grid's first downbeat when there is no
! hot cue A. (A DJ who puts A on a track's first real downbeat, past an intro
! the grid counts bars through, gets the phrases counted from there.)
!
! The display keeps the hot cues at 0x0e604f10, 16 bytes each from A at +16:
! +4 flags (0: not set), +8 the time in 1/150 s, the grid's own unit.
!
! The display keeps the track's beat grid as a list of {u32 time in ms,
! u32 beat in the bar (1-4)} at +16 of the grid block, with the beat count at
! +12 and a grid offset in ms (s16) at +4. It places beat i at sample
! (time + offset) * 150 / 1000 of the per-sample marker array the renderer
! scans. A column covers samples [pos - zoom/2, pos - zoom/2 + zoom), so the
! downbeat it shows is the last one placed before the range's end. Comparing
! (time + offset) * 150 with end * 1000 finds it without the division; the
! comparison is signed, since a negative grid offset can put the first beats
! before the track start (the firmware places no marker for those).
!
! In:  r4 = screen column, r5 = the column's sample position,
!      r6 = zoom (samples per column). The function this is called from is a
!      leaf that keeps its return address in PR, so the call site pushes it
!      and the routine takes it back on its way out.
! r0-r7 are clobbered.
!
! The last word is the renderer's canvas address, from the code this replaces.

        .text
        .global gridtick
gridtick:
        mov.l   r8,@-r15
        mov.l   r9,@-r15
        mov     r6,r0
        shlr    r0
        sub     r0,r5
        add     r6,r5                   ! r5 = end of the column's range
        movi20  #1000,r0
        mulr    r0,r5                   ! r5 = end * 1000

        mov.l   grid,r1
        mov.w   @(4,r1),r0
        mov     r0,r7                   ! r7 = grid offset, ms
        mov.l   @(12,r1),r2             ! r2 = hi = beat count
        add     #16,r1                  ! r1 = the beat list
        mov     #0,r3                   ! r3 = lo

        ! r3 = how many beats are placed before the range's end
1:      cmp/hs  r2,r3
        bt      2f
        mov     r3,r6
        add     r2,r6
        shlr    r6                      ! r6 = mid
        mov     r6,r0
        shll2   r0
        shll    r0
        mov.l   @(r0,r1),r0
        add     r7,r0
        mov     #-106,r8
        extu.b  r8,r8                   ! 150
        mulr    r0,r8                   ! r8 = (time + offset) * 150
        cmp/ge  r5,r8                   ! signed: a beat the grid offset puts
                                        ! before the track start stays first
        bf      3f
        bra     1b
        mov     r6,r2                   ! at or past the end: hi = mid
3:      mov     r6,r3
        bra     1b
        add     #1,r3                   ! before it: lo = mid + 1

        ! r3 = this column's downbeat: the last beat 1 before the end
2:      tst     r3,r3
        bt      red
        add     #-1,r3
        mov     r3,r0
        shll2   r0
        shll    r0
        add     #4,r0
        mov.l   @(r0,r1),r0
        cmp/eq  #1,r0
        bf      2b

        ! r2 = the first phrase's beat: the first one at hot cue A (to 50 ms
        ! before it, for rounding), when A is set and in the grid
        mov.l   cues,r0
        mov.l   @(20,r0),r5
        tst     r5,r5
        bt      12f                     ! no hot cue A
        mov.l   @(24,r0),r5
        mov     #-1,r6
        cmp/eq  r6,r5
        bt      12f
        movi20  #1000,r0
        mulr    r0,r5
        movi20  #7500,r0
        sub     r0,r5                   ! r5 = (A's time - 50 ms) * 150
        ! a binary search, as for the column's beat above: this runs for
        ! every downbeat drawn, and A can be anywhere in the track
        mov.l   grid,r0
        mov.l   @(12,r0),r8             ! r8 = hi = beat count
        mov     #0,r2                   ! r2 = lo
11:     cmp/hs  r8,r2
        bt      13f
        mov     r2,r6
        add     r8,r6
        shlr    r6                      ! r6 = mid
        mov     r6,r0
        shll2   r0
        shll    r0
        mov.l   @(r0,r1),r0
        add     r7,r0
        mov     #-106,r9
        extu.b  r9,r9                   ! 150
        mulr    r0,r9
        cmp/ge  r5,r9
        bf      14f
        bra     11b
        mov     r6,r8                   ! at or past A: hi = mid
14:     mov     r6,r2
        bra     11b
        add     #1,r2                   ! before it: lo = mid + 1
13:     mov.l   grid,r0
        mov.l   @(12,r0),r8
        cmp/hs  r8,r2
        bt      12f                     ! A past the grid's end
        cmp/hi  r3,r2
        bt      red                     ! a downbeat before A: no phrase
        bra     5f
        nop

        ! else r2 = the grid's first downbeat, at or before r3
12:     mov     #0,r2
4:      mov     r2,r0
        shll2   r0
        shll    r0
        add     #4,r0
        mov.l   @(r0,r1),r0
        cmp/eq  #1,r0
        bt      5f
        bra     4b
        add     #1,r2

5:      sub     r2,r3                   ! beats since the first phrase's beat
        mov     #31,r0                  ! a phrase is 32 beats
        and     r0,r3
        mov     #4,r0
        cmp/hs  r0,r3
        bt      red                     ! green: the phrase's first downbeat
                                        ! (A may sit mid-bar on a grid a beat off)
        movi20  #0x7e0,r7               ! a phrase starts here: green
        bra     draw                    ! (a 32-bit movi20 may not sit in a delay slot)
        nop

red:    movi20  #0xf800,r7              ! the firmware's own red

        ! the firmware's tick: canvas rows 11 down to 0 of the column
draw:   shll    r4
        mov.l   canvas,r2
        add     r2,r4
        mov     r4,r5
        mov     #60,r6
        shll8   r6
        add     r6,r4                   ! row 10
        mov     #66,r6
        shll8   r6
        add     r6,r5                   ! row 11
        mov     #-12,r6
        shll8   r6                      ! two rows up
        mov     #6,r1
6:      dt      r1
        mov.w   r7,@r5
        mov.w   r7,@r4
        add     r6,r5
        bf/s    6b
        add     r6,r4
        mov.l   @r15+,r9
        mov.l   @r15+,r8
        sts     pr,r1
        lds.l   @r15+,pr
        jmp     @r1
        nop

        .p2align 2
grid:   .long   0x0e5bc26c
cues:   .long   0x0e604f10              ! the hot cues, A at +16
canvas: .long   0                       ! filled in by the patcher
