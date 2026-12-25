! SPDX-License-Identifier: GPL-2.0-or-later
!
! Beat jump for the CDJ-2000NXS MAIN firmware 1.44 (SH7763, SH-4A,
! little-endian), the control: while QUANTIZE is held, four pairs of keys jump
! back and forward by 4, 8, 16 and 32 beats and do nothing else.
!
! Hook: the UI task, right after it copies the panel's key state to its own
! block (0x042ED06C..0x042ED078). The actions of that task are taken from the
! copy, so a key taken out of it here is a key they do not see. The key state is
! a string of bytes; read as one word from 0x04E3504C:
!
!   CALL < >  0x10 0x08   SEARCH << >>  0x4000 0x2000
!   TRACK SEARCH |<< >>|  0x10000 0x8000   LOOP IN/OUT  0x40000 0x20000
!
! and QUANTIZE is bit 7 of the byte at +7.
!
! A key that goes down while QUANTIZE is held stays taken out until it is let
! go, also when QUANTIZE is let go first. The jump is left for the DSP link
! task as a signed number of beats (main_beatjumpsend.s). While a loop plays no
! key is taken: there the CALL keys halve and double the loop.
!
! The other actions of these keys are started by the panel's receive task,
! before the copy is made, when a key is down in a report and was not in the one
! before. The keys of that report are kept from 0x051E2204 until the next one, so
! while QUANTIZE is held the arrow keys are set there: none of them ever goes
! down for that task. It can come in between, hence the locked store.
!
! The firmware switches QUANTIZE when it is pressed, in the same pass or in the
! next one. After a jump it is put back to what it was before the press, with
! the two calls the key's own handler makes.
!
! The words shared with main_beatjumpsend.s lie at the end of the erased range
! and start as -1:
!   +0 the jump asked for   +4 the keys taken out
!   +8 QUANTIZE before it was pressed   +12 the keys down on the pass before
!   +16 1 from a jump until QUANTIZE is let go
!
! The code after the span tests T, so it is set again from the span's r0.

	.text
beatjump:
	sts.l	pr,@-r15
	mov.l	r4,@-r15
	mov.l	r8,@-r15
	mov.l	p_keys,r1
	mov.l	p_work,r3
	mov.l	@r1,r5
	mov.l	p_ours,r6
	and	r5,r6			! our keys that are down
	mov.l	@(12,r3),r7
	mov.l	r6,@(12,r3)
	not	r7,r7
	and	r6,r7			! those that went down now
	mov.l	@(4,r3),r2
	and	r6,r2
	mov.b	@(7,r1),r0
	mov	#0,r8
	cmp/pz	r0
	movt	r8			! QUANTIZE is up
	bt	1f
	mov.l	p_looping,r0
	mov.b	@r0,r0
	tst	r0,r0
	bf	1f
	mov.l	p_before,r6
	mov.l	p_ours,r4
4:	movli.l	@r6,r0
	or	r4,r0
	movco.l	r0,@r6
	bf	4b
	or	r7,r2
	tst	r7,r7
	bt	1f
	mova	jumps,r0
2:	mov.l	@r0+,r6
	tst	r6,r7
	bt/s	2b
	mov.l	@r0+,r6
	mov.l	r6,@r3
	mov	#1,r0
	mov.l	r0,@(16,r3)
1:	mov.l	r2,@(4,r3)
	not	r2,r2
	and	r2,r5
	mov.l	r5,@r1

	mov.l	p_getquantize,r1
	jsr	@r1
	nop
	mov.l	p_work,r3
	mov	r0,r2
	mov.l	@(16,r3),r0
	cmp/eq	#1,r0
	bt	jumped
	tst	r8,r8
	bt	done
	bra	done
	mov.l	r2,@(8,r3)
jumped:
	tst	r8,r8
	bt	3f
	mov	#0,r0
	mov.l	r0,@(16,r3)
3:	mov.l	@(8,r3),r4
	cmp/eq	r2,r4
	bt	done
	mov	#1,r1
	cmp/hi	r1,r4			! not known yet
	bt	done
	mov.l	p_setquantize,r1
	jsr	@r1
	nop
	mov.l	p_changed,r1
	jsr	@r1
	mov	#0x40,r4
done:
	mov.l	@r15+,r8
	mov.l	@r15+,r4
	mov.l	@r4,r0
	lds.l	@r15+,pr
	rts
	cmp/eq	#1,r0

	.p2align 2
! key, beats
jumps:
	.long 0x00000010, -4
	.long 0x00000008, 4
	.long 0x00004000, -8
	.long 0x00002000, 8
	.long 0x00010000, -16
	.long 0x00008000, 16
	.long 0x00040000, -32
	.long 0x00020000, 32
p_ours:		.long 0x0007E018
p_keys:		.long 0x04E3504C
p_before:	.long 0x051E2204
p_work:		.long 0x040FFFE0
p_getquantize:	.long 0x042A0A3E
p_setquantize:	.long 0x042A0A32
p_changed:	.long 0x04256DB2
p_looping:	.long 0x0491B845		! 1 while a loop plays
