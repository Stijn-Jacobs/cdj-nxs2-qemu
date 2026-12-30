! SPDX-License-Identifier: GPL-2.0-or-later
!
! How the recorder's three display routines find each other. Each is a hook, so
! the code at its site jumps to the site's trampoline, which lists the hooks
! of that site; the one meant starts with a branch, a nop and its four letters.
!
! In: r1 = the site, r2 = the letters. r0 = the routine, 0 for none.
! Clobbers r1-r7.
find:
	mov.w	@r1,r0
	shlr8	r0
	extu.b	r0,r0
	movi20	#0xd1,r3		! the call's load of the trampoline
	cmp/eq	r3,r0
	bf	8f
	mov.l	@(8,r1),r1
	mov	r1,r4
	movi20	#0x20000,r3		! the routines lie before it
	mov	r1,r5
	sub	r3,r5
	mov	#48,r3
1:	mov.l	@r4+,r6
	mov	r6,r0
	tst	#3,r0
	bf	2f
	cmp/hs	r5,r6
	bf	2f
	cmp/hs	r1,r6
	bt	2f
	mov.l	@(4,r6),r7
	cmp/eq	r2,r7
	bt	3f
2:	dt	r3
	bf	1b
8:	rts
	mov	#0,r0
3:	rts
	mov	r6,r0
