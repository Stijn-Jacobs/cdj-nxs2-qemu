! SPDX-License-Identifier: GPL-2.0-or-later
!
! The BPM readout to two decimals (132.46 where the firmware shows 132.5), for
! the CDJ-2000NXS2 display firmware (SH7269, SH-2A, big-endian). After a mod by
! Matthew Salcido.
!
! The readout is a group of image widgets over the box's own image: three big
! digits, the point and one small digit. This stands at the head of the
! firmware's "draw an image widget" (r5 = the widget) and passes every other
! widget on. The readout's characters are drawn from the BPM in hundredths
! instead, moved left to make room, and the small digit a second time for the
! hundredths. A widget gets its image and place for the one call and then its
! own back, so the firmware finds it as it left it.
!
! A widget: +4 its tag, +8 its parent, +0x18 and +0x1c its left and right
! edge (u16), +0x44 its image. The group is tagged 0x0e000324, or 0x0e00032b
! in the other colour, and its characters group - 2 (hundreds)
! to group - 6 (the small digit), with 0x0a, an image's kind, for the group's
! 0x0e in the top byte. Digit n is image 0x30f + 2n, small 0x323 +
! 2n, and one more in the other colour.
!
! Two decimals fit only while the hundreds digit is a 1 or not there: from 200
! BPM up, and without hundredths from MAIN, the firmware's readout stays.
!
! The call site pushed the caller's PR and is not returned to: this is the
! whole function, and its body returns to the caller. The word at +8 is the
! BPM x 100, 0 for none, which gui_bpmtake.s stores.

        .text
        .global bpmdraw
bpmdraw:
        mova    bpm,r0
        lds.l   @r15+,pr
        bra     draw
        mov.l   @r0,r2                  ! r2 = the BPM x 100
bpm:    .long   0

        ! the head the call replaced, then the function's body
image:  mov.l   r11,@-r15
        mov.l   r12,@-r15
        mov.l   r13,@-r15
        mov.l   r14,@-r15
        sts.l   pr,@-r15
        movi20  #-156,r3
        mov.l   body,r0
        jmp     @r0
        add     r3,r15

draw:   mov.l   @(8,r5),r1              ! the parent
        tst     r1,r1
        bt      image
        mov.l   @(4,r1),r1
        mov.l   group,r0
        cmp/eq  r0,r1
        bt/s    1f
        mov     #0,r3                   ! r3 = the colour
        add     #7,r0
        cmp/eq  r0,r1
        bf      image
        mov     #1,r3
1:      mov.l   @(4,r5),r0
        sub     r0,r1
        extu.w  r1,r1                   ! without the kinds, which differ
        add     #-2,r1                  ! r1 = 0 hundreds, 1 tens, 2 ones, 3 point, 4 small digit
        mov     #4,r0
        cmp/hi  r0,r1
        bt      image                   ! the box
        movi20  #1000,r0
        cmp/hs  r0,r2
        bf      image                   ! no hundredths
        movi20  #20000,r0
        cmp/hs  r0,r2
        bt      image                   ! no room

        mov.l   r8,@-r15
        mov.l   r9,@-r15
        mov.l   r10,@-r15
        mov.l   r11,@-r15
        sts.l   pr,@-r15
        mov     r5,r8                   ! r8 = the widget
        mov     r2,r9                   ! r9 = the BPM x 100
        mov     r1,r11                  ! r11 = which character
        mov     #68,r0
        mov.l   @(r0,r5),r10            ! r10 = its image
        mova    first,r0
        mov.l   r3,@r0

        mov     r11,r0
        cmp/eq  #3,r0
        bt/s    4f
        mov     r10,r6                  ! the point keeps its image
        tst     r11,r11
        bf      3f
        movi20  #10000,r0               ! 99.96 is 100.0 to the firmware:
        cmp/hs  r0,r9                   ! no hundreds digit here
        bf      5f
3:      mova    places,r0
        mov     r11,r1
        shll2   r1
        bsr     digit
        mov.l   @(r0,r1),r0
4:      mova    moves,r0
        mov     r11,r1
        shll    r1
        bsr     paint
        mov.w   @(r0,r1),r5
        mov     r11,r0
        cmp/eq  #4,r0
        bf      5f
        bsr     digit                   ! the hundredths, small as well
        mov     #1,r0
        bsr     paint
        mov     #1,r5
5:      lds.l   @r15+,pr
        mov.l   @r15+,r11
        mov.l   @r15+,r10
        mov.l   @r15+,r9
        rts
        mov.l   @r15+,r8

        ! r6 = the image of the digit at place r0 (1 for the hundredths), of
        ! the size of character r11; r0-r2 clobbered
digit:  mov     r9,r2
        divu    r0,r2
        mov     r2,r1
        mov     #10,r0
        divu    r0,r1
        mulr    r0,r1
        sub     r1,r2                   ! r2 = the digit
        mov     r11,r0
        cmp/eq  #4,r0
        bf      1f
        add     #10,r2
1:      shll    r2
        mova    first,r0
        mov.l   @r0,r6
        add     r2,r6
        movi20  #0x30f,r0
        rts
        add     r0,r6

        ! the widget r8 drawn r5 pixels to the right, with image r6
paint:  sts.l   pr,@-r15
        mov     r8,r1
        add     #24,r1
        mov.w   @(4,r1),r0
        mov.l   r0,@-r15
        add     r5,r0
        mov.w   r0,@(4,r1)
        mov.w   @r1,r0
        mov.l   r0,@-r15
        add     r5,r0
        mov.w   r0,@r1
        mov.l   r6,@(44,r1)
        bsr     image
        mov     r8,r5
        mov     r8,r1
        add     #24,r1
        mov.l   @r15+,r0
        mov.w   r0,@r1
        mov.l   @r15+,r0
        mov.w   r0,@(4,r1)
        lds.l   @r15+,pr
        rts
        mov.l   r10,@(44,r1)

        .p2align 2
body:   .long   0x0e5186ac              ! the function past its head
group:  .long   0x0e000324              ! the readout
first:  .long   0                       ! the colour of the readout being drawn
places: .long   10000, 1000, 100, 0, 10
        ! how far each character moves: to x 680, 697, 721, 744 and 748 from
        ! 684, 709, 734, 758 and 762, the hundredths one right of the last
moves:  .short  -4, -12, -13, -14, -14
