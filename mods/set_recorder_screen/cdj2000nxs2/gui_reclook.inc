! SPDX-License-Identifier: GPL-2.0-or-later
!
! How the recorder looks on the screen: every place, colour and text of
! gui_recshow.s. The screen is 800 x 480. Places are in pixels inside the row
! or the box, whose own places on the screen are ROW_ and BOX_.

	.equ	ROW_X, 16		! under everything the play screen draws
	.equ	ROW_Y, 457
	.equ	ROW_W, 768
	.equ	ROW_H, 23
	.equ	ROW_ORDER, 13		! in front of the play screen's windows
	.equ	ROW_TEXT_Y, 6
	.equ	ROW_TIME, 72		! room for H:MM:SS
	.equ	ROW_LEFT, 4
	.equ	ROW_GAP, 12		! between the text and the time

	.equ	CELL_X, 584		! player 1's box, the others to its right
	.equ	CELL_Y, 2
	.equ	CELL_W, 22
	.equ	CELL_H, 18
	.equ	CELL_STEP, 26
	.equ	CELL_MIXER, 744

	.equ	MARK_Y, 4		! the dot or ring, 14 high

	.equ	BOX_X, 120
	.equ	BOX_Y, 84
	.equ	BOX_W, 560
	.equ	BOX_H, 156
	.equ	BOX_ORDER, 11		! the player's own messages, 7, stay in front.
					! Two windows cannot have one number: the
					! firmware uses 4-10, 50, 52-54, 56-68 and
					! 70-78
	.equ	BOX_TEXT, 16
	.equ	BOX_TEXT_Y, 7
	.equ	BOX_LINE, 29

	.equ	BLACK, 0x000000FF	! red, green, blue, 0xFF
	.equ	WHITE, 0xEBEBEBFF
	.equ	GREY, 0xA0A0A0FF
	.equ	RED, 0xFF2020FF
	.equ	AMBER, 0xFF9600FF
	.equ	BOX_FILL, 0x08497BFF	! as the player's own messages
	.equ	BOX_EDGE, 0xFFFFFFFF
	.equ	BOX_INK, 0x000000FF	! the player's text calls look the upper half
					! up in a table of theirs: 0 is white

! In a text: 1 the time, 2 the players the row is about, 3 the reason,
! 4 players without the recorder, 5 those with another version.

	.macro	row text, ink, ground, mark, cells
	.long	\text-look, \ink, \ground
	.byte	\mark			! 0 none, 1 dot, 2 ring, 3 the text in the middle
	.byte	\cells			! 0 none, 1 all, 2 this deck's own
	.short	0
	.endm

	.p2align 2
look:	row	t_none, GREY, BLACK, 0, 0
	row	t_ready, GREY, BLACK, 0, 1
	row	t_rec, RED, BLACK, 1, 1
	row	t_on, RED, BLACK, 2, 2
	row	t_stopped, WHITE, BLACK, 0, 0
	row	t_discarded, WHITE, BLACK, 0, 0
	row	t_failed, WHITE, RED, 3, 0
	row	t_nostick, BLACK, AMBER, 3, 0
	row	t_vanished, BLACK, AMBER, 3, 0
	row	t_theirs, BLACK, AMBER, 3, 0
	row	t_ended, WHITE, BLACK, 0, 0
	.equ	LOOKS, 11

! Beside the row's own text, in white: the time, for the modes that count.
timed:	.byte	0,0,1,1,0,0,0,0,0,0,0
	.p2align 2

t_none:	.asciz	""
t_ready:	.asciz	"SET RECORDER READY"
t_rec:	.asciz	"REC"
t_on:	.asciz	"REC ON PLAYER \002"
t_stopped:	.asciz	"RECORDING STOPPED  -  \001"
t_discarded:	.asciz	"RECORDING STOPPED  -  DISCARDED"
t_failed:	.asciz	"RECORDING STOPPED  -  \003  -  \001"
t_nostick:	.asciz	"NOT RECORDING  -  NO USB OR SD TO WRITE TO"
t_vanished:	.asciz	"NOT RECORDED  -  PLAYER \002 LOST  -  LAST \001"
t_theirs:	.asciz	"PLAYER \002 STOPPED RECORDING  -  \003  -  \001"
t_ended:	.asciz	"PLAYER \002 STOPPED RECORDING  -  \001"
t_time:	.asciz	"\001"

	.p2align 2
reasons:	.long	t_none-look, t_none-look, t_full-look, t_gone-look
	.long	t_write-look, t_none-look, t_none-look, t_none-look
t_full:	.asciz	"USB/SD FULL"
t_gone:	.asciz	"USB/SD REMOVED"
t_write:	.asciz	"WRITE ERROR"

! The box. A line about players is left out when there are none.
b_rough:	.asciz	"Recorded only roughly:"
b_without:	.asciz	"Player \004 has no set recorder."
b_other:	.asciz	"Player \005 has another version of it."
b_runs:	.asciz	"Recording has started."
b_no:	.asciz	"To stop it, hold TAG LIST and INFO."
	.p2align 2
