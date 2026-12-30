! SPDX-License-Identifier: GPL-2.0-or-later
!
! Closes the recorder's row and question where the CDJ-2000NXS2 display
! firmware (SH7269, SH-2A, big-endian) closes the small windows of its play
! screen, for a screen that shows none. gui_recshow.s opens them again when
! the painter runs next.
!
! A hook at the head of the firmware's close. r0-r7 are clobbered.

	.text
	.global recclose
recclose:
	sts.l	pr,@-r15
	mov.l	r8,@-r15
	mov.l	p_painter,r1
	mov.l	p_show,r2
	bsr	find
	nop
	tst	r0,r0
	bt	9f
	mov	r0,r8
	add	#8 + 8,r8		! its windows, two
	bsr	close
	nop
	bsr	close
	add	#4,r8
	mov	#0,r0
	add	#-8,r8			! and it draws the next set, whatever it says
	mov.l	r0,@r8
9:	mov.l	@r15+,r8
	lds.l	@r15+,pr
	rts
	nop

close:	mov.l	@r8,r4
	tst	r4,r4
	bt	1f
	sts.l	pr,@-r15
	mov.l	p_close,r1
	jsr	@r1
	nop
	mov	#0,r0
	mov.l	r0,@r8
	lds.l	@r15+,pr
1:	rts
	nop
	.p2align 2
p_painter:	.long	0x1C008A14	! the hook in the painter of those windows
p_close:	.long	0x0E50812A
p_show:	.ascii	"RSHW"

	.include "gui_recfind.inc"
