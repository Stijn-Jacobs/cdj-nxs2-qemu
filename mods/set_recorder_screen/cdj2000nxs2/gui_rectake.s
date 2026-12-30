! SPDX-License-Identifier: GPL-2.0-or-later
!
! The recorder's words as they reach the display, for the CDJ-2000NXS2 display
! firmware (SH7269, SH-2A, big-endian). main_recsend.s has their layout and
! sends them in the top half of the deck state's word for the screen's
! brightness, of which the display uses the lower half alone.
!
! A hook where the display is about to copy a new deck state (r5 = the
! message's state). It takes a word of ours out, so that gui_bpmtake.s, which
! runs behind it, sees a state without hundredths, and keeps it as the last of
! its kind. The display takes fewer states on some of its pages than MAIN has
! words, so any of them can be missed; what is there then is a little older. A
! damaged one does not get here: the display adds up every message.
! gui_recshow.s reads them in another task.
!
! r0-r7 are clobbered.

	.text
	.global rectake
rectake:
	bra	1f
	nop
	.ascii	"RCTK"
seen:	.long	0			! +8: a bit for each word that has come
at:	.long	0			! +12: when the last one came
set:	.space	16			! +16: the last of each

1:	mov.l	@(20,r4),r1		! the r5 the hook was entered with
	movi20	#0x1d0,r0
	add	r0,r1
	mov.l	2f,r3
	mova	3f,r0
	add	r0,r3			! r3 = seen
	mov.l	p_clock,r5
	mov.l	@r5,r5
	mov.w	@(2,r1),r0
	extu.w	r0,r0
	cmp/eq	#5,r0			! the dimmed screen has no words: what
	bf	4f			! is there stays
	mov.l	r5,@(at-seen,r3)
4:	mov.w	@r1,r2
	cmp/pz	r2
	bt	9f
	mov	#0,r0
	mov.w	r0,@r1
	mov	r2,r1
	extu.w	r1,r1
	shlr8	r1
	shlr2	r1
	shlr2	r1
	mov	r1,r0
	and	#7,r0
	cmp/eq	#7,r0
	bt	9f
	mov	r0,r1			! which one
	movi20	#0xfff,r0
	and	r0,r2
	mov	r1,r0
	add	r1,r0
	add	#set-seen,r0
	mov.w	r2,@(r0,r3)
	mov.l	r5,@(at-seen,r3)
	mov	#1,r0
	shld	r1,r0
	mov.l	@r3,r2
	or	r0,r2
	mov.l	r2,@r3
9:	rts
	nop
	.p2align 2
3:
2:	.long	seen-3b
p_clock:	.long	0x0F6D3EAC	! the display's clock, in ms
