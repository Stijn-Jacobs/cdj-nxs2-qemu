! SPDX-License-Identifier: GPL-2.0-or-later
!
! Key shift for the XDJ-700 MAIN firmware 1.15 (SH7724, SH-4, little-endian):
! every track load starts with no shift.
!
! Hook: the entry of the DSP mailbox send 0x08BF3618, which writes a command
! word (r4) and its four arguments to the DSP's words 0x11837C9C..0x11837CAC.
! Before every load MAIN sends the hot cue slots' init-clear commands 0x14,
! 0x24, 0x34, 0x44, then 0x15..0x45 (the DSP takes low nibble 4 and 5 as
! those, 0xC00476A4); 0x14, the first of them, marks the load. The other
! commands through here are the hot cue registers and recalls (low nibble 1
! and 2).
!
! The shift is 0x100 | (n & 0xFF); main_keyshift.s sends it.
!
! r4 = the saved r0-r7 (r4 at +16); r0-r7 are free; r8-r14 are kept.

	.text
keyshiftload:
	mov.l	@(16,r4),r0
	cmp/eq	#0x14,r0
	bf	1f
	mov.l	p_shift,r1
	mov	#1,r0
	shll8	r0
	mov.l	r0,@r1
1:	rts
	nop

	.p2align 2
p_shift:	.long 0x08B4BB08
