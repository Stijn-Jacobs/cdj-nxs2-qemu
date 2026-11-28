! SPDX-License-Identifier: GPL-2.0-or-later
!
! Key shift for the XDJ-700 MAIN firmware 1.15 (SH7724, SH-4, little-endian),
! the control: while MASTER TEMPO is held, hot cue pad A on the PERFORM screen
! lowers the shift by a semitone, pad B raises it and pad C puts it back to 0,
! within -12..12.
!
! The firmware's own pad handling cannot be used. Its touch tracker 0x08DD0128
! tests the panel report's byte 0x15 whole, and MASTER TEMPO is bit 0x10 of
! that byte, so while the key is held the tracker takes every frame for a
! touch outside every control and ignores the pads until the key is let go;
! the tracker runs in the panel task, which the boot path needs. That also
! means the pads recall and store nothing while MASTER TEMPO is held, so this
! routine hit-tests them itself: a finger is down while the calibrated touch
! x at 0x0B6C7B58 is not 0 (y beside it), the PERFORM screen is screen mode 7
! (0x0BA371D4), and the pads are the firmware's controls 23-25: x 116, 231
! and 345, 99 wide, y 232, 63 high (the table at 0x080D5D38).
!
! Hook: where the key task copies the panel decoder's key word (0x08D4A7D4),
! once a frame. The shift steps when the pad under the finger changes to
! another pad.
!
! MASTER TEMPO's key state is bit 0x04 of the panel decoder's state byte
! 0x0B6C7A7D, set while the key is down.
!
! The shift is 0x100 | (n & 0xFF); main_keyshift.s sends it. The pad of the
! last frame, 1..3 for A..C or 0, is kept at p_last.
!
! r0-r7 are free; r8-r14 are kept.

	.text
keyshiftpad:
	mov.l	p_last,r5
	mov.l	p_mtkey,r1
	mov.b	@r1,r0
	tst	#4,r0
	bt	none
	mov.l	p_screen,r1
	mov.l	@r1,r0
	cmp/eq	#7,r0
	bf	none
	mov.l	p_touch,r1
	mov.l	@(4,r1),r2
	mov.l	@r1,r1
	mov.l	pad_y,r3
	sub	r3,r2
	mov	#63,r3
	cmp/hs	r3,r2
	bt	none
	mov.l	pad_x,r3
	sub	r3,r1
	mov	#99,r3
	cmp/hs	r3,r1
	bf.s	hit
	mov	#1,r7
	mov	#115,r6
	sub	r6,r1
	cmp/hs	r3,r1
	bf.s	hit
	mov	#2,r7
	mov	#114,r6
	sub	r6,r1
	cmp/hs	r3,r1
	bf.s	hit
	mov	#3,r7
none:
	mov	#0,r7
hit:
	mov.l	@r5,r0
	mov.l	r7,@r5
	cmp/eq	r7,r0
	bt	done
	tst	r7,r7
	bt	done
	mov.l	p_shift,r6
	mov.l	@r6,r1
	mov	r1,r0
	shlr8	r0
	cmp/eq	#1,r0
	bt	1f
	mov	#0,r1
1:	exts.b	r1,r1
	mov	r7,r0
	cmp/eq	#3,r0
	bt	reset
	cmp/eq	#1,r0
	bf	raise
	mov	#-12,r0
	cmp/gt	r0,r1
	movt	r0
	bra	store
	sub	r0,r1
raise:
	mov	#12,r0
	cmp/gt	r1,r0
	movt	r0
	bra	store
	add	r0,r1
reset:
	mov	#0,r1
store:
	extu.b	r1,r1
	mov	#1,r0
	shll8	r0
	or	r0,r1
	mov.l	r1,@r6
done:
	rts
	nop

	.p2align 2
p_mtkey:	.long 0x0B6C7A7D
p_screen:	.long 0x0BA371D4
p_touch:	.long 0x0B6C7B58
p_last:		.long 0x08B4BB04
p_shift:	.long 0x08B4BB08
pad_x:		.long 116
pad_y:		.long 232
