! SPDX-License-Identifier: GPL-2.0-or-later
!
! The recorder's row and its question on the screen, for the CDJ-2000NXS2
! display firmware (SH7269, SH-2A, big-endian). gui_reclook.inc has the
! places, colours and texts, main_recsend.s what the seven words mean and
! gui_rectake.s receives them.
!
! A hook in the painter of the play screen's small windows, which runs on
! every pass of the screen task, over the browser too. The row and the box are
! windows of their own, made and drawn with the calls the firmware's messages
! use, so nothing of the screen beneath is touched or has to be redrawn. They
! are drawn only when something in them changes. A window there is no
! room for is tried again after 2 s and is missed by nobody. After 5 s without
! a single word both go away: MAIN has no recorder, or left the deck.
!
! The time of a recording runs on the display's own clock. MAIN's time sets it
! and puts it right, so it does not stop or jump when words come late.
!
! gui_recclose.s closes them where the firmware closes its own.
!
! r0-r7 are clobbered.

	.equ	FROM, 0			! gui_rectake.s, once found
	.equ	DRAWN, 4		! 0 until all is drawn
	.equ	ROW, 8			! the windows, 0 while closed
	.equ	BOX, 12
	.equ	WAIT, 16		! passes until a window is tried again
	.equ	SET, 20			! the words on the screen, the time in 1 and
					! 2 in seconds: from bit 12 up, low 12 bits
	.equ	CTX, 36			! where to draw
	.equ	INK, 40
	.equ	SIZE, 44
	.equ	FONT, 48
	.equ	STR, 52			! what the text calls take: pointer, length,
					! two of the font's own, 0
	.equ	BUFFER, 72		! 80 characters, UTF-16
	.equ	GROUND, 236		! what the small letters stand on
	.equ	ALL, 240		! 0 when only the time is another one
	.equ	GIVEN, 244		! MAIN's last time in s, its mode above
	.equ	ZERO, 248		! the clock at 0:00:00
	.equ	VARS, 252

	.text
	.global recshow
recshow:
	bra	1f
	nop
	.ascii	"RSHW"
vars:	.space	VARS			! +8, as gui_recclose.s has it
	.p2align 2
1:	sts.l	pr,@-r15
	mov.l	r8,@-r15
	mov.l	r9,@-r15
	mov.l	r10,@-r15
	mov.l	r11,@-r15
	mov.l	r12,@-r15
	mov.l	r13,@-r15
	mov.l	r14,@-r15
	mov.l	3f,r8
	mova	2f,r0
	add	r0,r8
	mov.l	@(FROM,r8),r9
	tst	r9,r9
	bf	4f
	mov.l	p_arrival,r1
	mov.l	p_take,r2
	bsr	find
	nop
	tst	r0,r0
	bt	9f
	mov.l	r0,@(FROM,r8)
	mov	r0,r9
4:	add	#8,r9
	mov.l	@(4,r9),r1		! before the clock: it can move on
	mov.l	p_clock,r13
	mov.l	@r13,r13		! r13 = now
	mov	r13,r2
	sub	r1,r2
	movi20	#5000,r0
	cmp/hs	r0,r2
	bt	7f
	mov.l	@(WAIT,r8),r1
	tst	r1,r1
	bt	5f
	add	#-1,r1
	mov.l	r1,@(WAIT,r8)
	bra	9f
	nop
5:	mov.l	@r9,r0
	cmp/eq	#0x7f,r0
	bf	9f
	add	#-16,r15		! the words as they are now
	mov	r9,r3
	add	#8,r3
	mov	r15,r2
	mov	#4,r5
1:	mov.l	@r3+,r0
	mov.l	r0,@r2
	dt	r5
	bf/s	1b
	add	#4,r2
	bsr	clock
	nop
	mov	r15,r3
	tst	r0,r0
	bt	5f
	bra	9f
	add	#16,r15
5:	mov	r8,r2
	add	#SET,r2
	mov	#0,r11			! what differs
	mov	#0,r12			! and beside the time
	mova	beside,r0
	mov	r0,r14
	mov	#4,r5
6:	mov.l	@r3+,r0
	mov.l	@r2,r1
	mov.l	r0,@r2
	xor	r1,r0
	or	r0,r11
	mov.l	@r14+,r1
	and	r1,r0
	or	r0,r12
	dt	r5
	bf/s	6b
	add	#4,r2
	add	#16,r15
	mov.l	@(DRAWN,r8),r0
	mov	#1,r1
	mov.l	r1,@(DRAWN,r8)
	tst	r0,r0			! the first, or the windows were closed
	bf	1f
	mov	#1,r12
	mov	#1,r11
1:	tst	r11,r11
	bt	9f
	mov.l	r12,@(ALL,r8)
	bsr	draw
	nop
	tst	r0,r0
	bt	9f
	mov	#127,r0
	mov.l	r0,@(WAIT,r8)
	mov	#0,r0
	mov.l	r0,@(DRAWN,r8)
	bra	9f
	nop
7:	mov	r8,r4			! no word for 5 s
	bsr	close
	add	#ROW,r4
	mov	r8,r4
	bsr	close
	add	#BOX,r4
	mov	#0,r0
	mov.l	r0,@(DRAWN,r8)
	mov.l	r0,@(GIVEN,r8)
	mov.l	r0,@r9			! all of them have to come again
9:	mov.l	@r15+,r14
	mov.l	@r15+,r13
	mov.l	@r15+,r12
	mov.l	@r15+,r11
	mov.l	@r15+,r10
	mov.l	@r15+,r9
	mov.l	@r15+,r8
	lds.l	@r15+,pr
	rts
	nop
	.p2align 2
2:
3:	.long	vars-2b
p_arrival:	.long	0x0E5015F8	! the hook where a deck state comes in
p_take:	.ascii	"RCTK"
p_clock:	.long	0x0F6D3EAC	! the display's clock, in ms
beside:	.long	0xFFFF0000, 0x0000FFFF, 0xFFFFFFFF, 0xFFFF0000

	.include "gui_recfind.inc"

! The time for the words that end at r2: words 1 and 2 come as minutes, and as seconds with the minutes' low 6 bits above
! them, so that two of different rounds are known for what they are and left.
! They go back as seconds. In: r13 = now. r0 = 1 while no time has
! come yet.
clock:
	mov	r2,r10
	add	#-16,r10
	mov.w	@r10,r0
	extu.w	r0,r7
	shlr8	r7			! r7 = the mode
	mov.w	@(2,r10),r0
	mov	r0,r4
	mov.w	@(4,r10),r0
	mov	r0,r5
	mov	r5,r1
	shlr2	r1
	shlr2	r1
	shlr2	r1
	mov	#63,r2
	mov	r4,r0
	and	r2,r0
	cmp/eq	r1,r0
	bf	3f
	and	r2,r5
	movi20	#60,r0
	mulr	r0,r4
	add	r4,r5			! r5 = MAIN's time in s
	mov	r7,r4
	shll16	r4
	shll8	r4
	or	r5,r4
	mov.l	@(GIVEN,r8),r1
	cmp/eq	r1,r4
	bt	3f
	mov.l	r4,@(GIVEN,r8)
	movi20	#1000,r0
	mulr	r0,r5
	mov	r13,r6
	sub	r5,r6			! 0:00:00 by this one, which is late if
	xor	r4,r1			! anything: the earliest is the best
	shlr16	r1
	shlr8	r1
	tst	r1,r1
	bf	2f
	mov.l	@(ZERO,r8),r1
	mov	r6,r0
	sub	r1,r0
	movi20	#2500,r1
	cmp/hs	r1,r0
	bf	3f
2:	mov.l	r6,@(ZERO,r8)
3:	mov.l	@(GIVEN,r8),r5
	tst	r5,r5
	bt	9f
	extu.b	r5,r1			! its low 24 bits
	shlr8	r5
	extu.w	r5,r5
	shll8	r5
	or	r1,r5
	mov	r7,r0
	cmp/eq	#2,r0			! only a recording's time runs
	bt	4f
	cmp/eq	#3,r0
	bf	5f
4:	mov.l	@(ZERO,r8),r1
	mov	r13,r5
	sub	r1,r5
	movi20	#1000,r0
	divu	r0,r5
5:	mov	r5,r0
	movi20	#0xfff,r1
	and	r1,r0
	mov.w	r0,@(4,r10)
	mov	#-12,r1
	shld	r1,r5
	mov	r5,r0
	mov.w	r0,@(2,r10)
	rts
	mov	#0,r0
9:	rts
	mov	#1,r0

! Closes the window whose pointer r4 points at, if it is open.
close:
	mov.l	@r4,r0
	tst	r0,r0
	bt	1f
	sts.l	pr,@-r15
	mov.l	r4,@-r15
	mov.l	p_close,r1
	jsr	@r1
	mov	r0,r4
	mov.l	@r15+,r4
	mov	#0,r0
	mov.l	r0,@r4
	lds.l	@r15+,pr
1:	rts
	nop
	.p2align 2
p_close:	.long	0x0E50812A

! Opens the window whose pointer r4 points at, unless it is open: at r5, r6,
! r7 = width << 16 | height, r0 = its place in the order. r0 = 0 when it is
! there, and CTX then points at it.
open:
	mov.l	@r4,r1
	tst	r1,r1
	bf	3f
	sts.l	pr,@-r15
	mov.l	r4,@-r15
	add	#-52,r15
	mov	r15,r2
	mov	#13,r3
	mov	#0,r1
1:	mov.l	r1,@r2
	dt	r3
	bf/s	1b
	add	#4,r2
	mov.l	r7,@(8,r15)
	mov.l	r0,@(20,r15)
	mov.l	r5,@(28,r15)
	mov.l	r6,@(32,r15)
	mov	#9,r1			! 16 bits a pixel
	mov.l	r1,@(12,r15)
	mov.l	p_open,r1
	jsr	@r1
	mov	r15,r5
	add	#52,r15
	mov.l	@r15+,r4
	tst	r0,r0
	bt	2f
	mov	#0,r1
	mov.l	r1,@r4
	lds.l	@r15+,pr
	rts
	nop
2:	mov.l	@r4,r4
	mov.l	r4,@(CTX,r8)
	mov	#1,r5
	mov.l	p_show,r1
	jsr	@r1
	mov	#9,r6
	lds.l	@r15+,pr
	rts
	mov	#0,r0
3:	mov.l	r1,@(CTX,r8)
	rts
	mov	#0,r0
	.p2align 2
p_open:	.long	0x0E507C90
p_show:	.long	0x0E5059B0

! The colour r0 for what is drawn next. Keeps r4-r7.
colour:
	sts.l	pr,@-r15
	mov.l	r4,@-r15
	mov.l	r5,@-r15
	mov.l	r6,@-r15
	mov.l	r7,@-r15
	mov.l	r0,@-r15
	mov.l	@(CTX,r8),r4
	mov.l	p_pen,r1
	jsr	@r1
	mov	#1,r5
	add	#4,r15
	mov.l	@r15+,r7
	mov.l	@r15+,r6
	mov.l	@r15+,r5
	mov.l	@r15+,r4
	lds.l	@r15+,pr
	rts
	nop
	.p2align 2
p_pen:	.long	0x0E505A2E

! Fills r4, r5, width r6, height r7 with the colour r0. Keeps r4-r7.
fill:
	sts.l	pr,@-r15
	bsr	colour
	nop
	mov.l	r4,@-r15
	mov.l	r5,@-r15
	mov.l	r6,@-r15
	mov.l	r7,@-r15
	mov	r6,r0
	shll16	r0
	or	r7,r0
	mov.l	r0,@-r15
	mov.l	r5,@-r15
	mov.l	r4,@-r15
	mov.l	p_fill,r1
	jsr	@r1
	mov.l	@(CTX,r8),r4
	add	#12,r15
	mov.l	@r15+,r7
	mov.l	@r15+,r6
	mov.l	@r15+,r5
	mov.l	@r15+,r4
	lds.l	@r15+,pr
	rts
	nop
	.p2align 2
p_fill:	.long	0x0E507AB8

! The font the firmware's messages use, in letters of SIZE.
font:
	sts.l	pr,@-r15
	mov.l	p_language,r1
	jsr	@r1
	nop
	mov	r0,r5
	mov.l	p_fonts,r1
	jsr	@r1
	mov	#0,r4
	mov	r0,r3
	mov.b	@(6,r3),r0
	mov	r8,r2
	add	#STR,r2
	mov.b	r0,@(6,r2)
	mov	#0,r0
	mov.b	r0,@(7,r2)
	mov.l	r0,@(8,r2)
	mov.l	r0,@(16,r2)
	mov.l	@(8,r3),r0
	mov.l	r0,@(12,r2)
	mov.l	@(12,r3),r4
	mov.l	p_font,r1
	jsr	@r1
	nop
	mov.l	r0,@(FONT,r8)
	mov	r0,r4
	mov.l	@(SIZE,r8),r1
	mov	r1,r0
	shll8	r1
	or	r0,r1
	shll16	r1
	mov	#0,r0
	mov.l	r0,@-r15
	mov.l	r1,@-r15		! width and height
	mov	#3,r0			! those two are given
	mov.l	r0,@-r15
	mov.l	p_style,r1
	jsr	@r1
	nop
	add	#12,r15
	lds.l	@r15+,pr
	rts
	nop
	.p2align 2
p_language:	.long	0x0E51AEFE
p_fonts:	.long	0x0E513F10
p_font:	.long	0x0E513F22
p_style:	.long	0x0E506A70

! Puts the five words at STR on the stack, for the text calls.
	.macro	string
	mov	r8,r1
	add	#STR + 20,r1
	mov	#5,r2
.Ls\@:	add	#-4,r1
	mov.l	@r1,r3
	dt	r2
	bf/s	.Ls\@
	mov.l	r3,@-r15
	.endm

! r0 = the width in pixels of the text in BUFFER.
width:
	sts.l	pr,@-r15
	mov.l	r4,@-r15
	mov.l	r5,@-r15
	add	#-16,r15
	mov	r15,r6
	string
	mov.l	p_layer,r1
	mov.l	@r1,r5
	mov.l	p_measure,r1
	jsr	@r1
	mov.l	@(FONT,r8),r4
	add	#20,r15
	mov.l	@r15,r0
	add	#16,r15
	mov.l	@r15+,r5
	mov.l	@r15+,r4
	lds.l	@r15+,pr
	rts
	nop
	.p2align 2
p_measure:	.long	0x0E506C1C

! Writes the text in BUFFER at r4, r5 in INK. Keeps r4-r5.
write:
	sts.l	pr,@-r15
	mov.l	@(INK,r8),r0
	bsr	colour
	nop
	mov.l	r4,@-r15
	mov.l	r5,@-r15
	mov.l	r5,@-r15
	mov.l	r4,@-r15
	string
	mov.l	p_layer,r1
	mov.l	@r1,r7
	mov.l	@(CTX,r8),r4
	mov.l	@(FONT,r8),r5
	mov.l	p_text,r1
	jsr	@r1
	mov	#17,r6
	add	#28,r15
	mov.l	@r15+,r5
	mov.l	@r15+,r4
	lds.l	@r15+,pr
	rts
	nop
	.p2align 2
p_layer:	.long	0x0E598F8C
p_text:	.long	0x0E50795C

! Makes BUFFER from the text r4, with what its bytes under 6 stand for.
! Clobbers r0-r7.
compose:
	sts.l	pr,@-r15
	mov	r8,r5
	add	#BUFFER,r5
	bsr	part
	nop
	mov	#0,r0
	mov.w	r0,@r5
	mov	r8,r1
	add	#BUFFER,r1
	mov	r8,r2
	add	#STR,r2
	mov.l	r1,@r2
	sub	r1,r5
	shlr	r5
	mov	r5,r0
	mov.w	r0,@(4,r2)
	lds.l	@r15+,pr
	rts
	nop

! One text, or one inside it, to r5.
part:
	sts.l	pr,@-r15
part_next:
1:	mov.b	@r4+,r0
	extu.b	r0,r0
	tst	r0,r0
	bt	9f
	mov	#6,r1
	cmp/hs	r1,r0
	bt	8f
	cmp/eq	#1,r0
	bt	time
	cmp/eq	#2,r0
	bt	2f
	cmp/eq	#3,r0
	bt	3f
	mov	r0,r2
	mov	r8,r1
	add	#SET + 12,r1		! the question's players
	mov.w	@r1,r3
	mov	r2,r0
	cmp/eq	#4,r0
	bt	4f
	mov	#-6,r0
	extu.w	r3,r3
	shld	r0,r3
	bra	4f
	nop
2:	mov	r8,r1
	add	#SET + 10,r1
	mov.w	@r1,r3
4:	bsr	numbers
	nop
	bra	1b
	nop
3:	mov.l	r4,@-r15
	bsr	reason
	nop
	bsr	part
	nop
	bra	1b
	mov.l	@r15+,r4
8:	mov.w	r0,@r5
	bra	1b
	add	#2,r5
9:	lds.l	@r15+,pr
	rts
	nop

! H:MM:SS
time:
	mov	r8,r1
	add	#SET,r1
	mov.w	@(2,r1),r0
	mov	r0,r3
	movi20	#0xfff,r2
	and	r2,r3
	mov	#12,r0
	shld	r0,r3
	mov.w	@(4,r1),r0
	and	r2,r0
	or	r0,r3
	mov	r3,r2
	movi20	#3600,r0
	divu	r0,r2			! hours
	mov	r2,r1
	mulr	r0,r1
	sub	r1,r3
	mov	#10,r0
	cmp/hs	r0,r2
	bf	1f
	bsr	two
	nop
	bra	2f
	nop
1:	mov	r2,r0
	add	#0x30,r0
	mov.w	r0,@r5
	add	#2,r5
2:	bsr	colon
	mov	#60,r0
	mov	r3,r2
	divu	r0,r2
	mov	r2,r1
	mulr	r0,r1
	bsr	two
	sub	r1,r3
	bsr	colon
	nop
	bsr	two
	mov	r3,r2
	bra	part_next
	nop
colon:
	mov	#0x3A,r1
	mov.w	r1,@r5
	rts
	add	#2,r5
! r2 in two digits.
two:
	mov	#10,r0
	mov	r2,r1
	divu	r0,r1
	mov	r1,r6
	mulr	r0,r6
	sub	r6,r2
	add	#0x30,r1
	add	#0x30,r2
	mov.w	r1,@r5
	add	#2,r5
	mov.w	r2,@r5
	rts
	add	#2,r5

! The players in r3, a bit each: 1+4.
numbers:
	mov	#0x31,r1
	mov	#0,r2
	mov	#6,r6
1:	mov	r3,r0
	tst	#1,r0
	bt	3f
	tst	r2,r2
	bt	2f
	mov	#0x2B,r0
	mov.w	r0,@r5
	add	#2,r5
2:	mov.w	r1,@r5
	add	#2,r5
	mov	#1,r2
3:	extu.w	r3,r3
	shlr	r3
	dt	r6
	bf/s	1b
	add	#1,r1
	rts
	nop

! r4 = the text of the reason. Keeps r5.
reason:
	mov	r8,r1
	add	#SET,r1
	mov.w	@r1,r0
	shlr2	r0
	shlr2	r0
	shlr	r0
	and	#7,r0
	shll2	r0
	mov.l	2f,r2
	mov	r0,r1
	mova	1f,r0
	add	r0,r2			! look
	mov	r2,r4
	mov.l	3f,r3
	add	r0,r3			! reasons
	add	r3,r1
	mov.l	@r1,r1
	rts
	add	r1,r4
	.p2align 2
1:
2:	.long	look-1b
3:	.long	reasons-1b

! The row, and the box when there is a question. r0 = 0 when both are there.
draw:
	sts.l	pr,@-r15
	mov	r8,r4
	add	#ROW,r4
	movi20	#ROW_X,r5
	movi20	#ROW_Y,r6
	movi20	#ROW_W,r7
	shll16	r7
	mov	#ROW_H,r0
	or	r0,r7
	bsr	open
	mov	#ROW_ORDER,r0
	mov	r0,r14
	tst	r0,r0
	bf	1f
	bsr	row
	nop
1:	mov	r8,r1
	add	#SET + 12,r1
	mov.w	@r1,r2
	movi20	#0xfff,r0
	and	r0,r2
	tst	r2,r2
	bf	2f
	mov	r8,r4
	bsr	close
	add	#BOX,r4
	bra	9f
	nop
2:	mov	r8,r4
	add	#BOX,r4
	movi20	#BOX_X,r5
	movi20	#BOX_Y,r6
	movi20	#BOX_W,r7
	shll16	r7
	movi20	#BOX_H,r0
	or	r0,r7
	bsr	open
	mov	#BOX_ORDER,r0
	or	r0,r14
	tst	r0,r0
	bf	9f
	mov.l	@(ALL,r8),r0
	tst	r0,r0
	bt	9f
	bsr	box
	nop
9:	mov	r14,r0
	lds.l	@r15+,pr
	rts
	nop

! The small letters: BUFFER at r4, r5 in INK on GROUND, their edges half way
! between the two. The player's own font has one size only. Keeps r4-r5.
small:
	sts.l	pr,@-r15
	mov.l	r4,@-r15
	mov.l	r5,@-r15
	mov.l	r9,@-r15
	mov.l	r10,@-r15
	mov.l	r11,@-r15
	mov.l	r12,@-r15
	mov.l	r13,@-r15
	mov.l	r14,@-r15
	mov	r4,r14
	mov	r5,r9
	mov	r8,r13
	add	#BUFFER,r13
1:	bsr	letter
	mov.w	@r13+,r0
	tst	r0,r0
	bt	4f
	mov	r0,r11
	mov.b	@r11+,r0
	mov.l	r0,@-r15		! its width
	mov.b	@r11+,r0
	mov	r0,r10			! rectangles in the half tone
	mov.b	@r11+,r0
	mov.l	r0,@-r15		! and in the full one
	mov.l	@(INK,r8),r12
	mov.l	@(GROUND,r8),r1
	mov.l	c_halves,r2
	shlr	r12
	shlr	r1
	and	r2,r12
	and	r2,r1
	add	r1,r12
	mov	#1,r1
	bsr	some
	or	r1,r12
	mov.l	@r15+,r10
	bsr	some
	mov.l	@(INK,r8),r12
	mov.l	@r15+,r0
	bra	1b
	add	r0,r14
4:	mov.l	@r15+,r14
	mov.l	@r15+,r13
	mov.l	@r15+,r12
	mov.l	@r15+,r11
	mov.l	@r15+,r10
	mov.l	@r15+,r9
	mov.l	@r15+,r5
	mov.l	@r15+,r4
	lds.l	@r15+,pr
	rts
	nop
	.p2align 2
c_halves:	.long	0x7F7F7F7F

! r10 rectangles from r11 on, in r12, in the letter at r14, r9.
some:
	sts.l	pr,@-r15
	bra	2f
	nop
1:	mov.b	@r11+,r0
	extu.b	r0,r4
	mov	r4,r6
	mov	#15,r1
	and	r1,r6
	add	#1,r6
	shlr2	r4
	shlr2	r4
	add	r14,r4
	mov.b	@r11+,r0
	extu.b	r0,r5
	mov	r5,r7
	and	r1,r7
	add	#1,r7
	shlr2	r5
	shlr2	r5
	add	r9,r5
	bsr	fill
	mov	r12,r0
	add	#-1,r10
2:	tst	r10,r10
	bf	1b
	lds.l	@r15+,pr
	rts
	nop

! r0 = where the small letter r0 is, 0 for the end of a text. A character
! there is none of is a space. Clobbers r1-r2.
letter:
	extu.w	r0,r1
	tst	r1,r1
	bt	2f
	add	#-0x20,r1
	mov	#0x3A,r0
	cmp/hi	r0,r1
	bf	1f
	mov	#0,r1
1:	mov.l	4f,r2
	mova	3f,r0
	add	r0,r2
	shll	r1
	add	r2,r1
	mov.w	@r1,r0
	rts
	add	r2,r0
2:	rts
	mov	#0,r0
	.p2align 2
3:
4:	.long	letters-3b

! r0 = the width of the text in BUFFER in small letters. Keeps r4-r5.
small_width:
	sts.l	pr,@-r15
	mov	r8,r3
	add	#BUFFER,r3
	mov	#-2,r6
1:	bsr	letter
	mov.w	@r3+,r0
	tst	r0,r0
	bt	2f
	mov.b	@r0,r0
	bra	1b
	add	r0,r6
2:	mov	r6,r0
	lds.l	@r15+,pr
	rts
	nop

! r12 = the entry of `look` for the mode.
row:
	sts.l	pr,@-r15
	mov.l	7f,r11
	mova	row_base,r0
	add	r0,r11			! look
	mov	r8,r1
	add	#SET,r1
	mov.w	@r1,r0
	extu.w	r0,r0
	shlr8	r0
	and	#15,r0
	mov	#LOOKS,r1
	cmp/hs	r1,r0
	bf	1f
	mov	#0,r0
1:	mov	r0,r13			! the mode
	shll2	r0
	shll2	r0
	mov	r11,r12
	add	r0,r12

	mov.l	@(8,r12),r0
	mov.l	r0,@(GROUND,r8)
	mova	8f,r0
	mov.l	8f,r1
	add	r1,r0
	mov.b	@(r0,r13),r0
	tst	r0,r0
	bf	1f
	mov	#1,r0			! its time is in the text
	mov.l	r0,@(ALL,r8)
1:	mov.l	@(ALL,r8),r0
	tst	r0,r0
	bt	1f
	mov	#0,r4
	mov	#0,r5
	movi20	#ROW_W,r6
	mov	#ROW_H,r7
	bsr	fill
	mov.l	@(8,r12),r0
1:	mov.l	@(4,r12),r0
	mov.l	r0,@(INK,r8)
	mov.l	@r12,r4
	bsr	compose
	add	r11,r4

	mov.b	@(12,r12),r0
	cmp/eq	#3,r0
	bf	2f
	bsr	small_width
	nop
	movi20	#ROW_W,r4
	sub	r0,r4
	shar	r4
	bra	3f
	nop
2:	mov	#ROW_LEFT,r4
	tst	r0,r0
	bt	3f
	mov	r0,r2
	mov.l	@(ALL,r8),r0
	tst	r0,r0
	bt	6f
	bsr	mark
	mov	r2,r0
6:	add	#20,r4
3:	mov.l	@(ALL,r8),r0
	tst	r0,r0
	bt	6f
	bsr	small
	mov	#ROW_TEXT_Y,r5
6:	bsr	small_width
	nop
	mov	r0,r10
	add	r4,r10
	add	#ROW_GAP,r10
	mova	8f,r0
	mov.l	8f,r1
	add	r1,r0
	mov.b	@(r0,r13),r0
	tst	r0,r0
	bt	4f
	mov	r10,r4
	mov	#ROW_TEXT_Y,r5
	mov	#ROW_TIME,r6
	mov	#9,r7
	bsr	fill
	mov.l	@(8,r12),r0
	mov.l	c_white,r0
	mov.l	r0,@(INK,r8)
	mov.l	p_time,r4
	bsr	compose
	add	r11,r4
	mov	r10,r4
	bsr	small
	mov	#ROW_TEXT_Y,r5
4:	mov.l	@(ALL,r8),r0
	tst	r0,r0
	bt	5f
	mov.b	@(13,r12),r0
	tst	r0,r0
	bt	5f
	bsr	cells
	mov	r0,r10
5:	lds.l	@r15+,pr
	rts
	nop
	.p2align 2
row_base:
7:	.long	look-row_base
8:	.long	timed-8b
c_white:	.long	WHITE
p_time:	.long	t_time-look

! The dot (r0 = 1) or ring (2) at r4, 14 high: three rectangles, and for the
! ring the same smaller in black. Keeps r4.
mark:
	sts.l	pr,@-r15
	mov.l	r9,@-r15
	mov	r0,r9
	mov	#MARK_Y,r5
	mov	#14,r6
	bsr	disc
	mov.l	@(INK,r8),r2
	mov	r9,r0
	cmp/eq	#2,r0
	bf	1f
	add	#3,r4
	mov	#MARK_Y + 3,r5
	mov	#8,r6
	bsr	disc
	mov.l	@(8,r12),r2
	add	#-3,r4
1:	mov.l	@r15+,r9
	lds.l	@r15+,pr
	rts
	nop

! A disc of r6 across at r4, r5 in the colour r2. Keeps r4.
disc:
	sts.l	pr,@-r15
	mov.l	r4,@-r15
	mov.l	r10,@-r15
	mov	r2,r10
	mov	r6,r7			! its middle, full width
	add	#-6,r7
	add	#3,r5
	bsr	fill
	mov	r10,r0
	add	#1,r4			! a little narrower and higher
	add	#-2,r6
	add	#-2,r5
	add	#4,r7
	bsr	fill
	mov	r10,r0
	add	#2,r4
	add	#-4,r6
	add	#-1,r5
	add	#2,r7
	bsr	fill
	mov	r10,r0
	mov.l	@r15+,r10
	mov.l	@r15+,r4
	lds.l	@r15+,pr
	rts
	nop

! The players and the mixer (r10 = 1), or this deck alone (2).
cells:
	sts.l	pr,@-r15
	mov.l	r9,@-r15
	mov.l	r14,@-r15
	mov	r8,r1
	add	#SET,r1
	mov.w	@(6,r1),r0
	movi20	#0xfff,r2
	and	r2,r0
	mov	r0,r13
	mov.w	@(8,r1),r0
	and	r2,r0
	mov	r0,r9			! players 5 and 6, and the mixer
	mov	#63,r3
	and	r3,r0
	mov	#12,r3
	shld	r3,r0
	or	r0,r13			! all six, 3 bits each
	mov	#-6,r3
	shld	r3,r9
	mov.w	@r1,r0
	shlr2	r0
	and	#7,r0
	mov	r0,r12			! this deck's number
	mov	#1,r14
	movi20	#CELL_X,r4
1:	mov	r13,r0
	and	#7,r0
	tst	r0,r0
	bt	3f
	mov	r0,r6
	mov	r10,r0
	cmp/eq	#1,r0
	bt	2f
	cmp/eq	r14,r12
	bf	3f
2:	mov	r14,r7
	bsr	cell
	add	#0x30,r7
3:	mov	#-3,r3
	shld	r3,r13
	add	#CELL_STEP,r4
	add	#1,r14
	mov	r14,r0
	cmp/eq	#7,r0
	bf	1b
	mov	r10,r0
	cmp/eq	#1,r0
	bf	4f
	mov	r9,r0
	and	#3,r0
	tst	r0,r0
	bt	4f
	mov	r0,r6
	movi20	#CELL_MIXER,r4
	bsr	cell
	mov	#0x4D,r7		! M
4:	mov.l	@r15+,r14
	mov.l	@r15+,r9
	lds.l	@r15+,pr
	rts
	nop

! One of them at r4: r6 = how it is recorded, r7 = its letter. Keeps r4.
cell:
	sts.l	pr,@-r15
	mov.l	r4,@-r15
	mov.l	r11,@-r15
	mov.l	r12,@-r15
	mov	r7,r11
	mov	r6,r12
	add	#-1,r12
	shll2	r12
	mov	r12,r0
	add	r0,r12
	add	r0,r12			! 12 bytes each
	mova	cell_looks,r0
	add	r0,r12
	mov	#CELL_Y,r5
	mov	#CELL_W,r6
	mov	#CELL_H,r7
	bsr	fill
	mov.l	@r12,r0
	add	#1,r4
	add	#1,r5
	add	#-2,r6
	add	#-2,r7
	bsr	fill
	mov.l	@(4,r12),r0
	mov	r12,r3			! lost: struck from corner to corner
	mova	cell_lost,r0
	cmp/eq	r0,r3
	bf	2f
	mov	#3,r6
	mov	#2,r7
	add	#CELL_H - 4,r5
	mov	#8,r1
	mov.l	r1,@-r15
1:	mov.l	c_strike,r0
	bsr	fill
	nop
	add	#2,r4
	add	#-2,r5
	mov.l	@r15,r1
	dt	r1
	bf/s	1b
	mov.l	r1,@r15
	add	#4,r15
	mov.l	@(8,r15),r4
	add	#1,r4
	mova	cell_lost,r0
	mov	r0,r12
2:	mov.l	@(8,r12),r0
	mov.l	r0,@(INK,r8)
	mov.l	@(4,r12),r0
	mov.l	r0,@(GROUND,r8)
	mov	r8,r5
	add	#BUFFER,r5
	mov.w	r11,@r5
	mov	#0,r0
	mov.w	r0,@(2,r5)
	mov	r8,r2
	add	#STR,r2
	mov.l	r5,@r2
	mov	#1,r0
	mov.w	r0,@(4,r2)
	bsr	small_width
	nop
	mov	#CELL_W - 2,r1
	sub	r0,r1
	shar	r1
	add	r1,r4
	bsr	small
	mov	#ROW_TEXT_Y,r5
	mov.l	@r15+,r12
	mov.l	@r15+,r11
	mov.l	@r15+,r4
	lds.l	@r15+,pr
	rts
	nop
	.p2align 2
c_strike:	.long	BLACK
cell_looks:				! the edge, the inside, the letter
	.long	WHITE, BLACK, WHITE	! 1 no mod: from what it broadcasts
	.long	WHITE, WHITE, BLACK	! 2 exactly
cell_lost:
	.long	RED, RED, WHITE		! 3 lost
	.long	WHITE, BLACK, WHITE	! 4 another version, as 1
	.long	GREY, GREY, BLACK	! 5 has the mod, nothing comes in

! The question, in the look of the player's own messages.
box:
	sts.l	pr,@-r15
	mov.l	r14,@-r15
	mov	#0,r4
	mov	#0,r5
	movi20	#BOX_W,r6
	movi20	#BOX_H,r7
	mov.l	c_ink,r0
	mov.l	r0,@(INK,r8)
	mov.l	c_edge,r0
	bsr	fill
	nop
	add	#1,r4
	add	#1,r5
	add	#-2,r6
	add	#-2,r7
	mov.l	c_fill,r0
	bsr	fill
	nop
	mov	#BOX_TEXT,r0
	mov.l	r0,@(SIZE,r8)
	bsr	font
	nop
	mov	r8,r1
	add	#SET + 12,r1
	mov.w	@r1,r0
	movi20	#0xfff,r2
	and	r2,r0
	mov	r0,r13
	mov	#BOX_TEXT_Y,r14
	and	#63,r0
	tst	r0,r0
	bf	1f
	add	#BOX_LINE / 2,r14
1:	mov	r13,r0
	mov	#-6,r1
	shld	r1,r0
	tst	r0,r0
	bf	2f
	add	#BOX_LINE / 2,r14
2:	bsr	line
	mov	#0,r4
	mov	r13,r0
	and	#63,r0
	tst	r0,r0
	bt	3f
	bsr	line
	mov	#4,r4
3:	mov	r13,r0
	mov	#-6,r1
	shld	r1,r0
	tst	r0,r0
	bt	4f
	bsr	line
	mov	#8,r4
4:	bsr	line
	mov	#12,r4
	bsr	line
	mov	#16,r4
	mov.l	@r15+,r14
	lds.l	@r15+,pr
	rts
	nop

! The box's text number r4 / 4 in the middle at r14, and r14 a line on.
line:
	sts.l	pr,@-r15
	mova	lines,r0
	mov.l	@(r0,r4),r4
	add	r0,r4
	bsr	compose
	nop
	bsr	width
	nop
	movi20	#BOX_W,r4
	sub	r0,r4
	shar	r4
	bsr	write
	mov	r14,r5
	lds.l	@r15+,pr
	rts
	add	#BOX_LINE,r14
	.p2align 2
c_fill:	.long	BOX_FILL
c_edge:	.long	BOX_EDGE
c_ink:	.long	BOX_INK
lines:	.long	b_rough-lines, b_without-lines, b_other-lines, b_runs-lines, b_no-lines

	.include "gui_reclook.inc"
	.include "gui_recletters.inc"
