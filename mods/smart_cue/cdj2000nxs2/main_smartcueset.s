! SPDX-License-Identifier: GPL-2.0-or-later
!
! Smart Cue for the CDJ-2000NXS2 MAIN firmware 1.87 (SH7724, SH-4,
! little-endian): notes the hot cue that is set on an empty pad.
! main_smartcue.s makes it the main cue once it is stored.
!
! Hook: 0x08435BE4, the end of the hot cue set 0x08435A34 that its three ways
! of storing the cue share and a refused press does not reach. r14 holds the
! slot there, 1..8 for pads A..H.
!
! r0-r7 are free; r8-r14 are kept.

	.text
smartcueset:
	mov.l	p_noted,r1
	rts
	mov.l	r14,@r1

	.p2align 2
p_noted:	.long 0x081FFFE4
