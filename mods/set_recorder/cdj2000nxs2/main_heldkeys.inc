! SPDX-License-Identifier: GPL-2.0-or-later
!
! The recorder's two keys, for the CDJ-2000NXS2 MAIN firmware 1.87 (SH7724,
! SH-4, little-endian): TAG LIST and INFO held together are main_setlog.s's
! alone, so neither opens its page over the waveform. main_setkeys.s is this for
! TAG LIST, main_setkeysinfo.s for INFO: OTHER = the way from the key's record
! to the other's, OUT = where its function ends, r0 given back.
!
! The player keeps a record of 16 bytes for each key: @0 is it down, @4 the
! rounds since, @8 what is to be done about it (0 nothing, 1 it was pressed, 2
! it has been held for LONG rounds), @12 the function that does it. That one
! runs in the user interface's task, when something happened to a key, and
! sets @8 to 0 once it has done its work: nothing more comes of the key until
! it is pressed again. So the two are kept from the player by setting @8 of
! both to 0 when both are down: here, and in main_setlog.s as long as they are.
!
! Two keys never come down in the same moment, and over the waveform both open
! their page on the press. So a press of one alone waits for WAIT ms, by the
! player's clock: how long a round is follows the panel's frames, about 3 ms.
! Meanwhile @4 is kept STEP short of LONG, so that the player calls again and
! again, and then it is given the press as if it had just seen it. If the key is
! let go sooner the press is given then, and the player finds the key up a round
! later.
!
! Hook: in the head of the key's function, where it is about to make its second
! call, through r6; r12 = the key's record. To leave the function r6 is made OUT
! and r0 its answer, 0. It runs for this key only: not at a start, and not in
! the task that takes in the panel's frames.

	.equ	DOWN, 0
	.equ	ROUNDS, 4
	.equ	WHAT, 8

	.equ	LONG, 110		! the player's own number of rounds for a long press
	.equ	STEP, 2
	.equ	NEW, 40			! a press with fewer rounds has not been here yet
	.equ	WAIT, 120		! ms
	.equ	SAVED_R0, 0		! in what the hook gives back, at r4
	.equ	SAVED_R6, 24

	.equ	SINCE, 0		! when the press that waits came, 0: none does
	.equ	COUNT, 4		! its rounds so far

	.text
	.global held
held:
	mova	waits,r0
	mov	r0,r6
	mov	r12,r7
	add	#OTHER,r7		! r7 = the other key's record
	mov.l	@(DOWN,r12),r1
	tst	r1,r1
	bt	up
	mov.l	@(DOWN,r7),r0
	tst	r0,r0
	bf	both
	mov.l	p_tick,r5
	mov.l	@r5,r5
	mov.l	@(WHAT,r12),r2
	mov.l	@(ROUNDS,r12),r3
	mov	r2,r0
	cmp/eq	#1,r0
	bf	1f
	mov	#NEW,r1
	cmp/hs	r1,r3
	bt	1f
	mov	r5,r0			! a new press
	or	#1,r0
	mov.l	r0,@(SINCE,r6)
	bra	arm
	mov.l	r3,@(COUNT,r6)
1:	mov.l	@(SINCE,r6),r1
	tst	r1,r1
	bt	9f			! it had its press
	sub	r1,r5
	mov	#WAIT,r1
	cmp/ge	r1,r5
	bt	due
	mov	r2,r0
	cmp/eq	#1,r0
	bt	leave			! called for another key
	mov	#LONG - STEP,r0
	sub	r0,r3
	mov.l	@(COUNT,r6),r0
	add	r0,r3
	mov.l	r3,@(COUNT,r6)
arm:	mov	#LONG - STEP,r0
	mov.l	r0,@(ROUNDS,r12)
	mov	#1,r0
	bra	leave
	mov.l	r0,@(WHAT,r12)

due:	mov	#LONG - STEP,r0
	sub	r0,r3
	mov.l	@(COUNT,r6),r0
	add	r0,r3
	mov	#NEW,r0
	cmp/hs	r0,r3
	bt	give
	bra	give
	mov	r0,r3
up:	mov.l	@(SINCE,r6),r0
	tst	r0,r0
	bt	9f
	mov	#NEW,r3
give:	mov	#0,r0
	mov.l	r0,@(SINCE,r6)
	mov.l	r3,@(ROUNDS,r12)
	mov	#1,r0
	mov.l	r0,@(DOWN,r12)
	mov.l	r0,@(WHAT,r12)
9:	rts
	nop

both:	mov	#0,r0
	mov.l	r0,@(SINCE,r6)
	mov.l	r0,@(WHAT,r12)
	mov.l	r0,@(WHAT,r7)
leave:	mov	#0,r0
	mov.l	r0,@(SAVED_R0,r4)
	mov.l	p_out,r0
	rts
	mov.l	r0,@(SAVED_R6,r4)

	.p2align 2
p_out:	.long	OUT
p_tick:	.long	0x0B0C5258
waits:	.long	0, 0
