! SPDX-License-Identifier: GPL-2.0-or-later
!
! Long beat jumps for the CDJ-2000NXS2 MAIN firmware 1.87 (SH7724, SH-4,
! little-endian): a 2 beat jump becomes 32 beats and a 4 beat jump 64, where
! the player can make a jump that long. Where it cannot, the jump stays as it
! is: the firmware drops a jump it refuses, and the key would do nothing.
!
! Hook: the Player's beat jump pass 0x084414A0, where it loads the arguments
! of the jump it is about to post (0x0842B746). Every check of the pass has
! passed by then, for the 2 or 4 beats of the key. The long jump has to pass
! what the firmware asks of one:
!
!     no loop, and no jump back into one: the pass's own word for that, in r4
!     what the pass asks of more than 8 beats: 0x084474A8() is not 1 and the
!         tempo 0x08429366() is 80.00 BPM or more
!     a beat grid: without one the seek 0x08315AB4 gives up above 16 beats.
!         It tests the same three words
!     beats enough on that side: 0x08429BB0(reverse, quantize), which counts
!         what is loaded and stops at the track's ends
!
! The firmware clears the size and precision bits of fpscr after every call;
! so does this routine.
!
! In: r4 = the saved r0-r7, r5 = the pass's r15. Of the saved registers r4 is
! the loop word, r5 the beats and r6 the direction (1 = back); the pass's
! quantize word is at 12(r5). r0-r7 are free; r8-r14 are kept.

	.text
beatjumplong:
	mov.l	@(20,r4),r0
	cmp/eq	#2,r0
	bt	asked
	cmp/eq	#4,r0
	bf	out
asked:
	mov.l	@(16,r4),r1
	tst	r1,r1
	bf	out

	mov.l	p_ctx,r1		! the grid
	mov.l	@(32,r1),r2
	mov	#109,r0
	shll2	r0
	mov.l	@(r0,r2),r2
	tst	r2,r2
	bt	out
	mov	#66,r0
	shll2	r0
	mov.l	@(r0,r2),r2
	tst	r2,r2
	bt	out
	mov	#-4,r0
	extu.b	r0,r0
	shll2	r0			! 0x3F0
	mov.l	@(r0,r1),r2
	tst	r2,r2
	bt	out

	sts.l	pr,@-r15
	mov.l	r8,@-r15
	mov.l	r9,@-r15
	mov.l	r10,@-r15
	mov	r4,r8
	mov.l	p_mask,r9
	mov.l	@(12,r5),r10

	mov.l	p_media,r1
	jsr	@r1
	nop
	bsr	fpfix
	nop
	cmp/eq	#1,r0
	bt	done
	mov.l	p_tempo,r1
	jsr	@r1
	nop
	bsr	fpfix
	nop
	mov	#125,r1
	shll2	r1
	shll2	r1
	shll2	r1			! 8000
	cmp/ge	r1,r0
	bf	done

	tst	r10,r10
	movt	r0
	xor	#1,r0
	mov	r0,r5
	mov.l	p_room,r1
	jsr	@r1
	mov.l	@(24,r8),r4
	bsr	fpfix
	nop
	mov.l	@(20,r8),r1
	shll2	r1
	shll2	r1			! 2 or 4 beats, times 16
	cmp/ge	r1,r0
	bf	done
	mov.l	r1,@(20,r8)
done:
	mov.l	@r15+,r10
	mov.l	@r15+,r9
	mov.l	@r15+,r8
	lds.l	@r15+,pr
out:
	rts
	nop

fpfix:
	sts	fpscr,r1
	and	r9,r1
	rts
	lds	r1,fpscr

	.p2align 2
p_ctx:		.long 0x099470CC
p_mask:		.long 0xFFE7FFFF
p_media:	.long 0x084474A8
p_tempo:	.long 0x08429366
p_room:		.long 0x08429BB0
