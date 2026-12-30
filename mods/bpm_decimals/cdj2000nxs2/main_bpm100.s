! SPDX-License-Identifier: GPL-2.0-or-later
!
! The BPM to hundredths for the display, for the CDJ-2000NXS2 MAIN firmware
! 1.87 (SH7724, SH-4A, little-endian); gui_bpmtake.s takes it from there and
! gui_bpmdraw.s draws it. After a mod by Matthew Salcido.
!
! MAIN works out the BPM x 1000000 for every deck state it sends, leaves it in
! a word and sends the BPM x 10 only. The code that builds and sends the state
! is no place for a hook: the update mode's screens go through it too. So this
! runs on every pass of the Player instead and puts the BPM x 100 into a word
! the state carries as it is: the screen's brightness in percent, of which the
! display uses the lower half alone.
!
! The one function that reads that word back sets it when it is not the level
! wanted, which does no harm, and asks whether it is 5, the dimmed screen, to
! wake it. So a 5 is left alone. The top bit marks a half that is not a BPM
! (main_recsend.s takes turns with this): that one is left alone too, and no
! BPM here reaches it. The word is changed with movli/movco, for a
! level another task sets meanwhile to stay.
!
! Hook: the entry of the pad pass's mode switch, as main_smartcue.s. r0-r7 are
! free; mach and macl are kept.

	.text
bpm100:
	sts	mach,r6
	sts	macl,r7
	mov.l	p_bpm,r0
	mov.l	@r0,r0
	mov.l	half,r3
	add	r3,r0
	mov.l	tenth,r3
	dmulu.l	r3,r0
	sts	mach,r2
	mov	#-13,r3
	shld	r3,r2			! r2 = the BPM x 100, rounded
	lds	r6,mach
	lds	r7,macl
	mov.w	top,r3
	extu.w	r3,r3
	cmp/hs	r3,r2
	bt	9f
	shll16	r2
	mov.l	p_light,r1
1:	movli.l	@r1,r0
	cmp/pz	r0
	bf	9f
	extu.w	r0,r0
	cmp/eq	#5,r0
	bt	9f
	or	r2,r0
	movco.l	r0,@r1
	bf	1b
9:	rts
	nop

top:	.word	0x8000
	.p2align 2
p_bpm:	.long	0x0b568c7c		! the BPM x 1000000
p_light:	.long	0x10dc1540	! the screen's brightness
half:	.long	5000
tenth:	.long	0xd1b71759		! / 10000 with the shift by 13
