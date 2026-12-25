! SPDX-License-Identifier: GPL-2.0-or-later
!
! Hot cue tags clear of the phrase markers, for the CDJ-2000NXS2 display
! firmware (SH7269, SH-2A, big-endian). The overview strip shows each hot cue
! twice, as a tag with its letter at the top and again at y 60, over the
! markers gui_gridstrip.s draws. This replaces the drawing of a tag: the top
! one as the firmware does it (black 12 x 10, the colour 11 x 10 one pixel in,
! the letter), the bottom one as a 12 x 2 bar in the cue's colour just under
! the markers (y 68), so it shows where the cue falls without hiding them.
!
! In: r2 = 0 for no tag, r13 = the cue (+4 its x), r14 = the tag's y (0 or
! 60), and the strip drawer's frame at r15: +0 the cue's colour, +4 the tag's
! x, +32 its letter image. r0-r7 are clobbered.

        .text
        .global gridtag
gridtag:
        tst     r2,r2
        bt      9f                      ! not shown
        sts.l   pr,@-r15
        mov.l   r8,@-r15
        mov.l   r9,@-r15
        mov.l   r10,@-r15
        mov     r15,r8
        add     #16,r8                  ! r8 = the strip drawer's frame
        mov.l   @(4,r8),r9              ! r9 = x
        mov     r14,r0
        cmp/eq  #60,r0
        bf      1f
        mov.l   @r8,r6                  ! the bottom one: a bar
        bsr     pen
        nop
        mov     r9,r4
        mov     #68,r5
        mov     #12,r6
        bsr     rect
        mov     #2,r7
        bra     8f
        nop
1:      mov.l   black,r6
        bsr     pen
        nop
        mov     r9,r4
        mov     r14,r5
        mov     #12,r6
        bsr     rect
        mov     #10,r7
        mov.l   @r8,r6
        bsr     pen
        nop
        mov     r9,r4
        add     #1,r4
        mov     r14,r5
        mov     #11,r6
        bsr     rect
        mov     #10,r7
        mov.l   ctxp,r1                 ! the letter
        mov.l   @r1,r4
        mov.l   @(4,r13),r5
        add     #4,r5
        mov     r14,r6
        mov.l   @(32,r8),r7
        mov.l   letter,r0
        jsr     @r0
        nop
8:      mov.l   @r15+,r10
        mov.l   @r15+,r9
        mov.l   @r15+,r8
        lds.l   @r15+,pr
9:      rts
        nop

        ! setpen(ctx, 1, r6); r0-r7 clobbered
pen:    sts.l   pr,@-r15
        mov.l   r6,@-r15
        mov.l   ctxp,r1
        mov.l   @r1,r4
        mov     #1,r5
        mov.l   setpen,r1
        jsr     @r1
        nop
        add     #4,r15
        lds.l   @r15+,pr
        rts
        nop

        ! fillrect(ctx, {r4, r5, r6, r7}); r0-r7 clobbered
rect:   sts.l   pr,@-r15
        add     #-12,r15
        mov.l   r4,@r15
        mov.l   r5,@(4,r15)
        mov     r6,r0
        mov.w   r0,@(8,r15)
        mov     r7,r0
        mov.w   r0,@(10,r15)
        mov.l   ctxp,r1
        mov.l   @r1,r4
        mov     r15,r5
        mov.l   fillrect,r1
        jsr     @r1
        nop
        add     #12,r15
        lds.l   @r15+,pr
        rts
        nop

        .p2align 2
ctxp:   .long   0x1c041c18              ! -> the drawing context
setpen: .long   0x0e505a2e
fillrect: .long 0x0e507ab8
letter: .long   0x1c002b4c              ! draw a hot cue tag's letter
black:  .long   0x000000ff
