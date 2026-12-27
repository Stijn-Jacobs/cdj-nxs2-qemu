! SPDX-License-Identifier: GPL-2.0-or-later
!
! Smart Cue for the CDJ-2000NXS2 MAIN firmware 1.87 (SH7724, SH-4,
! little-endian), the working half: once the deck plays from the hot cue that
! main_smartcuecall.s or main_smartcueset.s noted, that hot cue becomes the
! main cue. Stock 1.87 leaves the main cue where it was.
!
! Hook: the entry of the pad pass's mode switch 0x08442D96, after its pushes
! of r8-r14 and pr. The pad pass 0x08443050 calls it on every Player pass.
!
! The Player keeps a record of 0x6C bytes for each cue at 0x0B055D2C, the main
! cue in slot 0 and pads A..H in slots 1..8: the state at +4 (0 empty, 1 set)
! and three words from +0xC that say what the cue is on; its position itself is
! in the transport task's own record. The main cue is set the way
! the firmware sets a hot cue while the deck stands at the main cue
! (0x08435B60), with the two slots the other way round:
!
!     0x08433F68(0, 0, words)
!                           slot 0 waits for the three words, without a loop
!     0x0842B3DC(n, 0, 0, mode, *0x0B058C04)
!                           posts command 0x13, which copies cue n to cue 0 in
!                           the transport task and in the DSP; slot 0 takes the
!                           waiting words when the answer comes back
!
! The transport task puts the deck in the command's mode: 0 plays, 1 pauses, 2
! pauses in VINYL mode. The hot cue set picks it from the Player state and the
! JOG MODE word 0x0B058C00 (1 in VINYL mode), and so does this routine. The
! command moves neither the playhead nor the slot the deck plays from.
!
! It waits until the word 0x0AC9F0DC says that the command before it is
! answered, the current slot 0x0B058BF4 is n, the Player state 0x0B058BFC is
! playing (3), looping (4), paused (5) or stopped at a cue (7), and the platter
! is not held (byte 0x0B058C11): with the platter held the answer would send
! the deck back to the current slot. A slot that has been emptied is forgotten.
!
! The firmware clears the size and precision bits of fpscr after every call;
! so does this routine.
!
! r0-r7 are free; r8-r14 are kept, and so is macl, which the switch pushes only
! after the hook.

	.text
smartcue:
	mov.l	p_noted,r1
	mov.l	@r1,r2
	mov	r2,r0
	add	#-1,r0
	mov	#8,r3
	cmp/hs	r3,r0
	bt	idle

	mov	r2,r0			! r3 = record n: 0x6C n = 128 n - 20 n
	shll2	r0
	mov	r0,r3
	shll2	r3
	add	r3,r0
	shll2	r3
	shll	r3
	sub	r0,r3
	mov.l	p_slots,r4
	add	r4,r3
	mov.l	@(4,r3),r0
	tst	r0,r0
	bt	forget
	cmp/eq	#1,r0
	bf	idle

	mov.l	p_current,r5
	mov.l	@r5,r0
	cmp/eq	r2,r0
	bf	idle
	mov.l	p_busy,r5
	mov.l	@r5,r0
	tst	r0,r0
	bf	idle
	mov.l	p_held,r5
	mov.b	@r5,r0
	cmp/eq	#1,r0
	bt	idle
	mov.l	p_state,r5
	mov.l	@r5,r0
	mov	#0,r6			! r6 = the mode the deck is in
	cmp/eq	#3,r0
	bt	ready
	cmp/eq	#4,r0
	bt	ready
	mov	#1,r6
	cmp/eq	#5,r0
	bt	1f
	cmp/eq	#7,r0
	bf	idle
1:	mov.l	p_jogmode,r5
	mov.l	@r5,r0
	cmp/eq	#1,r0
	bf	ready
	mov	#2,r6

ready:
	mov	#0,r0
	mov.l	r0,@r1
	sts.l	pr,@-r15
	mov.l	r8,@-r15
	mov.l	r9,@-r15
	mov	r2,r8
	mov	r6,r9

	mov.l	@(20,r3),r0
	mov.l	r0,@-r15
	mov.l	@(16,r3),r0
	mov.l	r0,@-r15
	mov.l	@(12,r3),r0
	mov.l	r0,@-r15
	mov	#0,r4
	mov.l	p_wait,r1
	jsr	@r1
	mov	#0,r5
	bsr	fpfix
	add	#12,r15

	mov.l	p_cuearg,r1
	mov.l	@r1,r0
	mov.l	r0,@-r15
	mov	r8,r4
	mov	#0,r5
	mov	#0,r6
	mov.l	p_copy,r1
	jsr	@r1
	mov	r9,r7
	bsr	fpfix
	add	#4,r15

	mov.l	@r15+,r9
	mov.l	@r15+,r8
	lds.l	@r15+,pr
	rts
	nop

forget:
	mov	#0,r0
	mov.l	r0,@r1
idle:
	rts
	nop

fpfix:
	mov.l	p_mask,r1
	sts	fpscr,r0
	and	r1,r0
	rts
	lds	r0,fpscr

	.p2align 2
p_noted:	.long 0x081FFFE4
p_slots:	.long 0x0B055D2C
p_current:	.long 0x0B058BF4
p_busy:		.long 0x0AC9F0DC
p_held:		.long 0x0B058C11
p_state:	.long 0x0B058BFC
p_jogmode:	.long 0x0B058C00
p_wait:		.long 0x08433F68
p_cuearg:	.long 0x0B058C04
p_copy:		.long 0x0842B3DC
p_mask:		.long 0xFFE7FFFF
