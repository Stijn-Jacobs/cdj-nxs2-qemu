! SPDX-License-Identifier: GPL-2.0-or-later
!
! Smart Cue for the CDJ-2000NXS2 MAIN firmware 1.87 (SH7724, SH-4,
! little-endian): notes the hot cue that is called. main_smartcue.s makes it
! the main cue once the deck plays from it.
!
! Hook: the entry of the hot cue recall 0x08435384, after its register
! pushes. The slot is the recall's r4 (1..8 for pads A..H), at offset 16 of
! the saved r0-r7 the trampoline hands in r4.
!
! The noted slot is one word near the end of the erased run; anything outside
! 1..8 means none, which includes the erased 0xFFFFFFFF it starts as.
!
! r0-r7 are free; r8-r14 are kept.

	.text
smartcuecall:
	mov.l	@(16,r4),r0
	mov.l	p_noted,r1
	rts
	mov.l	r0,@r1

	.p2align 2
p_noted:	.long 0x081FFFE4
