! SPDX-License-Identifier: GPL-2.0-or-later
!
! The tag fetch shared by main_wave3data.s and main_wave3ovfetch.s, included
! in each so that every blob stays one self-contained piece of code: the
! firmware's own generic ANLZ tag fetch, transcribed instruction for
! instruction. The file that includes it names what it fetches in str_tag and
! str_ext, and lists p_tag and p_ext in its reloc_tab.
!
! In: r4 = the ANLZ handle, r5 = the hash, r6 = &out_size, r7 = &out_ptr.
fetch_tag:
	mov.l	r13,@-r15
	mov.l	r14,@-r15
	sts.l	pr,@-r15
	sts.l	macl,@-r15
	add	#-60,r15
	mov	#0,r2
	mov	r7,r13
	cmp/eq	r2,r4
	mov	r6,r14
	mov.l	r2,@(8,r15)
	mov.l	r2,@(4,r15)
	bt/s	1f
	mov.l	r2,@r15
	cmp/eq	r2,r14
	bt	1f
	cmp/eq	r2,r13
	bf	2f
1:
	bra	13f
	mov	#-1,r0
2:
	mov	r15,r1
	mov.l	r1,@-r15
	mov	r15,r6
	add	#8,r6
	mov.l	r6,@-r15
	mov	r15,r7
	add	#16,r7
	mov.l	r7,@-r15
	mov.l	p_fetchfn,r2
	mov.l	p_ext,r7
	mov.l	p_tag,r6
	jsr	@r2
	nop
	sts	fpscr,r2
	mov.l	p_fpmask_tag,r1
	mov.l	r0,@(52,r15)
	mov.l	r1,@(56,r15)
	and	r1,r2
	lds	r2,fpscr
	cmp/pz	r0
	bt/s	3f
	add	#12,r15
	bra	11f
	nop
3:
	mov.l	@(4,r15),r5
	mov	#0,r1
	cmp/eq	r1,r5
	bf	4f
	bra	12f
	nop
4:
	mov.l	p_helper1_tag,r2
	mov	r15,r4
	mov	#0,r7
	add	#12,r4
	mov	#4,r6
	jsr	@r2
	mov.l	r7,@(12,r15)
	sts	fpscr,r1
	mov.l	@(44,r15),r2
	mov.l	@(4,r15),r4
	add	#4,r4
	and	r2,r1
	lds	r1,fpscr
	mov	#0,r1
	cmp/eq	r1,r4
	bf/s	5f
	mov.l	r4,@(48,r15)
	bra	9f
	nop
5:
	mov.l	@(12,r15),r6
	tst	r6,r6
	bf	6f
	bra	9f
	nop
6:
	mov.l	p_helper1_tag,r7
	mov	r15,r4
	mov.l	@(48,r15),r5
	add	#16,r4
	jsr	@r7
	mov	#24,r6
	sts	fpscr,r2
	mov.l	@(44,r15),r1
	mov.l	p_helper2_tag,r7
	mov	r15,r4
	mov.l	p_tag,r5
	add	#16,r4
	mov	#4,r6
	and	r1,r2
	jsr	@r7
	lds	r2,fpscr
	sts	fpscr,r4
	tst	r0,r0
	mov.l	@(44,r15),r2
	and	r2,r4
	bt/s	7f
	lds	r4,fpscr
	bra	9f
	nop
7:
	mov.l	@(20,r15),r7
	mov	#-1,r4
	shll8	r4
	shll16	r4
	mov	r7,r5
	mov	r7,r1
	and	r4,r5
	shlr16	r5
	shlr8	r5
	shlr8	r4
	extu.b	r5,r2
	mov	r7,r5
	and	r4,r1
	shlr8	r4
	shlr8	r1
	and	r4,r5
	and	r4,r1
	shll8	r5
	shll8	r4
	shll16	r7
	or	r1,r2
	and	r4,r5
	shll8	r7
	shll8	r4
	or	r5,r2
	and	r4,r7
	or	r7,r2
	mov.l	@(24,r15),r7
	mov.l	r2,@(20,r15)
	mov	r7,r2
	mov	r7,r5
	and	r4,r2
	shlr16	r2
	shlr8	r2
	shlr8	r4
	extu.b	r2,r1
	mov	r7,r2
	and	r4,r5
	shlr8	r4
	shlr8	r5
	and	r4,r2
	and	r4,r5
	shll8	r2
	shll8	r4
	shll16	r7
	or	r5,r1
	and	r4,r2
	shll8	r7
	shll8	r4
	or	r2,r1
	and	r4,r7
	or	r7,r1
	mov.l	r1,@(24,r15)
	mov	#28,r1
	mov.l	p_mask_ff00_tag,r2
	add	r15,r1
	mov.l	r2,@(52,r15)
	mov.w	@r1,r0
	extu.w	r0,r5
	mov.w	@(2,r1),r0
	extu.b	r5,r6
	and	r2,r5
	mov	#-8,r7
	shad	r7,r5
	mov.w	p_ff00_tag,r7
	shll8	r6
	extu.b	r5,r5
	and	r7,r6
	or	r6,r5
	mov.w	r5,@r1
	extu.w	r0,r5
	extu.b	r5,r6
	and	r2,r5
	mov	#-8,r2
	shad	r2,r5
	mov.l	@(32,r15),r2
	shll8	r6
	extu.b	r5,r0
	and	r7,r6
	or	r6,r0
	mov	r2,r6
	and	r4,r6
	mov.w	r0,@(2,r1)
	shlr8	r4
	mov.w	@(8,r1),r0
	shlr16	r6
	and	r4,r2
	shlr8	r6
	shlr8	r2
	shlr8	r4
	extu.b	r6,r5
	and	r4,r2
	or	r2,r5
	mov.l	@(32,r15),r2
	mov	r2,r6
	shll16	r2
	and	r4,r6
	shll8	r6
	shll8	r4
	and	r4,r6
	or	r6,r5
	shll8	r2
	shll8	r4
	extu.w	r0,r6
	and	r4,r2
	mov.l	@(52,r15),r4
	or	r2,r5
	mov.l	r5,@(32,r15)
	mov	r6,r5
	extu.b	r6,r6
	and	r4,r5
	mov	#-8,r4
	shad	r4,r5
	mov.l	@(24,r15),r4
	shll8	r6
	extu.b	r5,r0
	and	r7,r6
	or	r6,r0
	mov.w	r0,@(8,r1)
	mov.l	@(20,r15),r1
	cmp/hs	r4,r1
	bt	9f
	mov.l	@(32,r15),r6
	tst	r6,r6
	bt	9f
	mov.w	@(30,r15),r0
	mov.l	@(32,r15),r2
	extu.w	r0,r7
	mov.l	@(24,r15),r4
	mul.l	r7,r2
	mov.l	@(20,r15),r5
	sts	macl,r1
	sub	r5,r4
	cmp/hs	r1,r4
	bf	9f
	add	#20,r4
	tst	r4,r4
	bt/s	11f
	mov.l	r4,@r14
	mov.l	p_malloc_tag,r2
	jsr	@r2
	nop
	sts	fpscr,r5
	mov	#0,r1
	cmp/eq	r1,r0
	mov.l	@(44,r15),r2
	mov	r0,r4
	mov.l	r0,@r13
	and	r2,r5
	bt/s	8f
	lds	r5,fpscr
	mov.l	p_memset_tag,r7
	mov	#0,r5
	jsr	@r7
	mov.l	@r14,r6
	mov.l	@r13,r4
	mov.l	@(32,r15),r2
	mov.l	r2,@r4
	mov.l	@r13,r5
	mov.w	@(30,r15),r0
	mov.w	r0,@(8,r5)
	mov	#36,r0
	mov.l	@r13,r7
	mov.l	@(24,r15),r14
	mov.l	@(20,r15),r4
	sub	r4,r14
	mov.l	r14,@(4,r7)
	mov.l	@r13,r1
	mov.w	@(r0,r15),r0
	mov.w	r0,@(10,r1)
	mov	#38,r0
	mov.l	@r13,r2
	mov.b	@(r0,r15),r0
	mov.b	r0,@(12,r2)
	mov	#39,r0
	mov.l	@r13,r4
	mov.b	@(r0,r15),r0
	mov.b	r0,@(13,r4)
	mov.l	@r13,r14
	mov	r14,r5
	add	#20,r5
	mov.l	r5,@(16,r14)
	mov.l	@r13,r1
	mov.l	@(48,r15),r5
	mov.l	@(20,r15),r14
	add	r14,r5
	mov.l	@(44,r15),r14
	mov.l	@(4,r1),r6
	mov.l	@(16,r1),r4
	sts	fpscr,r1
	and	r14,r1
	lds	r1,fpscr
	mov.l	p_helper1_tag,r1
	jsr	@r1
	mov.l	r5,@(56,r15)
	sts	fpscr,r13
	and	r14,r13
	bra	11f
	lds	r13,fpscr
8:
	mov	#0,r6
	mov.l	r6,@r14
9:
	mov.l	@r13,r4
	mov	#0,r1
	cmp/eq	r1,r4
	bt	10f
	mov.l	p_free_tag,r1
	jsr	@r1
	nop
	sts	fpscr,r5
	mov.l	p_fpmask_tag,r2
	mov	#0,r1
	mov.l	r1,@r13
	and	r2,r5
	lds	r5,fpscr
10:
	mov	#0,r6
	mov.l	r6,@r14
11:
	mov.l	@(4,r15),r4
	mov	#0,r1
	cmp/eq	r1,r4
	bt	12f
	mov.l	p_free_tag,r6
	jsr	@r6
	nop
12:
	mov.l	@(40,r15),r0
13:
	add	#60,r15
	lds.l	@r15+,macl
	lds.l	@r15+,pr
	mov.l	@r15+,r14
	rts
	mov.l	@r15+,r13
	.p2align 2
p_tag:	.long str_tag
p_ext:	.long str_ext
p_fetchfn:	.long 0x082545F8
p_fpmask_tag:	.long 0xFFE7FFFF
p_helper1_tag:	.long 0x085336DC
p_helper2_tag:	.long 0x085341D4
p_mask_ff00_tag:	.long 0x0000FF00
p_malloc_tag:	.long 0x08344A9C
p_memset_tag:	.long 0x08533D50
p_free_tag:	.long 0x08344B42
p_ff00_tag:	.word 0xFF00
