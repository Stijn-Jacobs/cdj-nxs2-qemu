! SPDX-License-Identifier: GPL-2.0-or-later
!
! example for the CDJ-2000NXS2 MAIN firmware 1.87 (SH7724, SH-4,
! little-endian): a hook that returns at once. A template: replace this
! comment with what the routine does and the firmware evidence it relies on
! (addresses, what each one holds, the code that shows it).
!
! Hook: after the Sentinel task's call to the status serialiser
! (STATUS_SEND in players/cdj2000nxs2/firmware.py). r4 points at the saved
! r0-r7 (@(4*n,r4) is rn; a store there changes what the firmware sees on
! return), r5 is the stack pointer as the span left it, r11 the deck's own
! status record.
!
! r0-r7 are free; r8-r14 are kept. After an edit, rebuild the .bin beside it
! with python3 mods/patch_main.py --assemble.

	.text
example:
	rts
	nop
