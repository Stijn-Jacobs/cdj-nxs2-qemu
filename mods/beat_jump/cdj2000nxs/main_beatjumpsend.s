! SPDX-License-Identifier: GPL-2.0-or-later
!
! Beat jump for the CDJ-2000NXS MAIN firmware 1.44 (SH7763, SH-4A,
! little-endian), the jump itself.
!
! Hook: the task that feeds the DSP, where every pass of it comes together
! (0x041C18B0..0x041C18BC). r10 is then the deck's DSP link block; the deck's
! own block is at 0xD4 on the task's stack.
!
! The DSP has a command, 8, that moves the play position inside the ring of
! decoded sound it holds: a direction (0 forward, 1 back), samples (0..293) and
! frames of 294 samples (1/150 s). The task sends whatever command stands in
! the link block at +0x24, with its arguments from +0x28. The firmware never
! sends this one. The sound goes on in the same frame, so there is no gap.
!
! The distance is the time from the beat playing now to the beat the jump asks
! for, both from the track's beat grid (16 bytes an entry from +0x14, the time
! in ms at +4 of the entry). Moving by it keeps the place inside the beat,
! whatever time the command takes to get there. In ms, d is 3d/20 frames.
!
! No jump: without a beat grid, past either end of it, while not playing, and
! to a place the ring does not hold.
!
! The DSP takes the command with its next frame of sound. When a cue, a search
! or a stop comes in the same moment there is no next frame, the task goes on
! waiting for the DSP and the DSP for the task. A jump that is not taken within
! TAKE passes (3 ms each) is therefore made one of no length, and withdrawn
! WITHDRAW passes after that. The passes are counted at +20 of the shared words.
!
! The code after the span tests T, so it is set again from the span's r0.

	.set	BEHIND_LEAST, 2		! frames
	.set	AHEAD_LEAST, 75
	.set	TAKE, 100
	.set	WITHDRAW, 5

	.text
beatjumpsend:
	sts.l	pr,@-r15
	mov.l	r4,@-r15
	mov.l	r8,@-r15
	mov.l	r9,@-r15
	mov.l	p_work,r3
	mov.l	@(0x24,r10),r0
	cmp/eq	#8,r0
	bf	1f
	mov.l	@(0x0C,r10),r0
	cmp/eq	#1,r0
	bt	waiting			! for the DSP to take it
1:	mov	#0,r0
	mov.l	r0,@(20,r3)
	mov.l	@r3,r8			! beats, -1 for none
	mov	r8,r0
	cmp/eq	#-1,r0
	bt	done
	mov.l	@(0x24,r10),r0
	tst	r0,r0
	bf	done			! a command is under way: the next pass
	mov	#-1,r0
	mov.l	r0,@r3
	mov.l	@r10,r0
	tst	r0,r0
	bf	done			! about to do something else
	mov.l	@(4,r10),r0
	cmp/eq	#2,r0
	bf	done			! not playing

	mov.w	o_deck,r0
	mov.l	@(r0,r5),r9
	mov.w	o_track,r0
	mov.l	@(r0,r10),r1
	mov.w	o_grid,r0
	mov.l	@(r0,r1),r1
	tst	r1,r1
	bt	done
	mov.w	o_beat,r0
	mov.l	@(r0,r9),r2		! the beat playing now
	cmp/pz	r2
	bf	done
	mov.l	@(4,r1),r6		! beats in the grid
	cmp/hs	r6,r2
	bt	done
	mov	r2,r7
	add	r8,r7
	cmp/hs	r6,r7
	bt	done
	shll2	r2
	shll2	r2
	shll2	r7
	shll2	r7
	add	#0x18,r1
	mov	r1,r0
	mov.l	@(r0,r2),r2
	mov.l	@(r0,r7),r7
	sub	r2,r7			! ms to go
	mov	#0,r8
	cmp/pz	r7
	bt	1f
	neg	r7,r7
	mov	#1,r8
1:	mov	r7,r6
	add	r7,r7
	add	r6,r7
	mov.l	p_twentieth,r0
	dmulu.l	r0,r7
	sts	mach,r2
	shlr2	r2
	shlr2	r2			! frames
	mov	#20,r0
	mulu.w	r0,r2
	sts	macl,r0
	sub	r0,r7
	mov.w	o_samples,r0
	mulu.w	r0,r7
	sts	macl,r7
	mov.l	p_tenth,r0
	dmulu.l	r0,r7
	sts	mach,r7
	shlr2	r7
	shlr	r7			! samples

	tst	r8,r8
	bf	2f
	mov.w	o_ahead,r0
	mov.w	o_least,r1
	bra	3f
	nop
2:	mov.w	o_behind,r0
	mov	#BEHIND_LEAST,r1
3:	mov.l	@(r0,r9),r0
	add	r0,r0			! kept in 1/75 s
	add	r2,r1
	cmp/hs	r0,r1
	bt	done

	mov.l	r8,@(0x28,r10)
	mov.l	r7,@(0x2C,r10)
	mov.l	r2,@(0x30,r10)
	mov	#0,r0
	mov.l	r0,@(0x34,r10)
	mov.l	r0,@(0x38,r10)
	mov	#8,r0
	mov.l	r0,@(0x24,r10)
done:
	mov.l	@r15+,r9
	mov.l	@r15+,r8
	mov.l	@r15+,r4
	lds.l	@r15+,pr
	mov.l	@r4,r0
	rts
	cmp/eq	#1,r0

waiting:
	mov.l	@(20,r3),r0
	add	#1,r0
	mov.l	r0,@(20,r3)
	mov	#8,r4
	cmp/eq	#TAKE,r0
	bt	1f
	cmp/eq	#TAKE+WITHDRAW,r0
	bf	done
	mov	#0,r4
	mov.l	r4,@(0x24,r10)
	mov.l	r4,@(0x0C,r10)
1:	mov	#0,r5
	mov	#0,r6
	mov	#0,r7
	mov.l	r5,@-r15
	mov.l	r5,@-r15
	mov.l	p_command,r1
	jsr	@r1
	nop
	bra	done
	add	#8,r15

	.p2align 1
o_deck:		.word 0xD4
o_track:	.word 0xA0
o_grid:		.word 0x120
o_beat:		.word 0x2F0
o_behind:	.word 0x2B4
o_ahead:	.word 0x2B8
o_least:	.word AHEAD_LEAST
o_samples:	.word 147
	.p2align 2
p_twentieth:	.long 0xCCCCCCCD
p_tenth:	.long 0xCCCCCCCD
p_work:		.long 0x040FFFE0
p_command:	.long 0x041C72C6	! command, its first three arguments, two on the stack
