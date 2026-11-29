! SPDX-License-Identifier: GPL-2.0-or-later
!
! Key shift for the XDJ-700 MAIN firmware 1.15 (SH7724, SH-4, little-endian),
! the wire half: hands the deck's semitone shift to the DSP in the speed
! block, where the DSP half of the mod reads it.
!
! Site: the call at 0x08BEF1AC that writes the 8-word speed block (r15 + r10,
! r10 = 0xC0) to the DSP's words 0x11837BC0..0x11837BDC over the host port
! (0x08BF3720). Every mode arm of the block builder branches there, so the
! block is finished. The builder reads the block back from the DSP first
! (0x08BF37CC) and then writes word 5 as mode << 16 on every pass
! (0x08BEEACC), so its low half is 0 in every mode and the DSP sees it at
! 0x11837BD4. The routine replaces the call: it ORs the shift into that low
! half, makes the call, and redoes the byte load that followed it.
!
! The shift is one word, 0x100 | (n & 0xFF) for n semitones (-12..12,
! main_keyshiftpad.s steps it, main_keyshiftload.s sets it to 0 on a load);
! any other value, the stock bytes it starts as among them, means no shift.
!
! With a shift the DSP runs its MASTER TEMPO engine whatever the MT key says.
! MAIN moves a speed strictly between 0xFFF2F and 0x1000D1 other than 1.0 out
! of the band that engine does not engage in only while MASTER TEMPO is on
! (0x08BEF2A8, which the builder calls with the MT flag, bit 30 of word 1).
! With MASTER TEMPO off and a shift, the routine runs it on the speed word
! with the flag set.
!
! r0-r7 are free; r8-r14 are kept.

	.text
keyshift:
	sts.l	pr,@-r15
	mov	r15,r5
	add	#4,r5
	add	r10,r5
	mov.l	p_shift,r1
	mov.l	@r1,r2
	mov	r2,r0
	shlr8	r0
	cmp/eq	#1,r0
	bf	send
	mov	r2,r0
	extu.b	r0,r0
	tst	r0,r0
	bt	send
	exts.b	r0,r2
	extu.w	r2,r2
	mov.l	@(20,r5),r1
	or	r2,r1
	mov.l	r1,@(20,r5)
	mov.l	@(4,r5),r1
	mov.l	p_mt,r2
	tst	r2,r1
	bf	send

	add	#-4,r15
	mov	r5,r6
	mov.l	@r5,r4
	mov	#1,r5
	mov	r15,r7
	mov.l	p_snap,r1
	jsr	@r1
	nop
	sts	fpscr,r0
	mov.l	p_mask,r1
	and	r1,r0
	lds	r0,fpscr
	add	#4,r15
send:
	mov	r15,r4
	add	#4,r4
	mov.l	p_send,r1
	jsr	@r1
	add	r10,r4
	mov	#11,r0
	shll8	r0
	add	#-124,r0
	mov.b	@(r0,r11),r6
	lds.l	@r15+,pr
	rts
	nop

	.p2align 2
p_shift:	.long 0x08B4BB08
p_mt:		.long 0x40000000
p_snap:		.long 0x08BEF2A8
p_mask:		.long 0xFFE7FFFF
p_send:		.long 0x08BF3720
