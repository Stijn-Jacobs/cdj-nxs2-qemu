! SPDX-License-Identifier: GPL-2.0-or-later
!
! What set_recorder is doing, for the display of the CDJ-2000NXS2: the MAIN
! half (1.87, SH7724, SH-4A, little-endian). It reads the recorder's status
! block and nothing else of it. Where the block is stands in one word at the
! end of the free space, which the recorder fills; without a block of the
! right mark and version there this does nothing.
!
! The way to the display is the top half of the screen's brightness, a word
! every deck state carries and of which the display uses the lower half alone.
! main_bpm100.s sends its hundredths in the same half, so the two take turns:
! a word of ours stands for 40 ms, then the half is free for 20.
!
!     bit 15      ours (the BPM x 100 stays below it)
!     bits 14-12  which of the seven words
!     bits 11-0   0 mode (11-8), reason (7-5), own number (4-2), layout 1
!                 1 the time's minutes
!                 2 their low 6 bits again (11-6), its seconds (5-0)
!                 3 players 1 to 4, 3 bits each, player 1 lowest
!                 4 players 5 and 6, mixer (7-6)
!                 5 the recorders the text is about, a bit a player
!                 6 the question: players without the recorder (5-0) and with
!                   another version of it (11-6), 0 for no question
! The display keeps the last of each, so one that is missed is no matter.
!
! A player: 0 absent, 1 no recorder, 2 recorded exactly, 3 lost, 4 another
! version, 5 has the recorder but nothing comes in. Modes: the M_ list below.
!
! The question goes up when a recording starts with a player on the link that
! is recorded only roughly. The recording runs from the key press on, whatever
! happens to the question: no answer keeps it, and TAG LIST + INFO held again
! while it is up stops it, marked as discarded. It takes no other key.
!
! Hook: the DJcont output task's loop, as main_setlog.s. r0-r7 are free; mach
! and macl are kept.

	.equ	ST_COUNT, 4
	.equ	ST_PHASE, 8
	.equ	ST_WHY, 9
	.equ	ST_OWN, 10
	.equ	ST_VERSION, 11
	.equ	ST_START, 12
	.equ	ST_STOP, 16
	.equ	ST_PLAYERS, 24
	.equ	ST_MIXER, 96
	.equ	ST_RECORDERS, 128
	.equ	ST_NO, 248

	.equ	SHOWN_VERSION, 3
	.equ	QUESTION_MS, 8000

	.equ	V_TURN, 0		! the word that stands, or stood last
	.equ	V_AT, 4			! since when
	.equ	V_FREE, 8		! 1 the half is free
	.equ	V_START, 12		! the recording the question was decided for
	.equ	V_ASKED, 16		! players no question is needed for any more
	.equ	V_ASKING, 20		! players the question is about, 0 none
	.equ	V_SINCE, 24		! since when it is up
	.equ	V_LAST, 28		! phase and reason as last seen
	.equ	V_CHANGED, 32		! when they changed
	.equ	V_MASK, 36		! players without the mod now, as in word 6
	.equ	V_KEYS, 40		! 0 not let go yet, 1 up, 2 both down
	.equ	V_ARRIVES, 44		! 1 a recorder has this deck's latest
	.equ	V_DOWN, 48		! since when they are down
	.equ	V_WORDS, 52

	.equ	M_READY, 1
	.equ	M_REC, 2		! this deck records
	.equ	M_ON, 3			! others record this deck
	.equ	M_STOPPED, 4		! by the keys
	.equ	M_DISCARDED, 5
	.equ	M_FAILED, 6		! stopped by itself
	.equ	M_NOSTICK, 7
	.equ	M_VANISHED, 8		! the recorder of this deck is gone
	.equ	M_THEIRS, 9		! it stopped by itself and said why
	.equ	M_ENDED, 10		! it stopped by its keys

	.text
	.global recsend
recsend:
	mov.l	p_block,r1
	mov.l	@r1,r2
	mov	r2,r0
	tst	#3,r0
	bf	1f
	mov	#-20,r3
	shld	r3,r0
	mov.w	c_where,r3		! it lies in the free space, as this does
	cmp/eq	r3,r0
	bf	1f
	mov.l	p_mark,r3
	mov.l	@r2,r0
	cmp/eq	r3,r0
	bt	2f
1:	rts
	nop
c_where:	.word	0x081
	.p2align 2
p_block:	.long	0x081FB4FC
p_mark:	.ascii	"RECS"

2:	sts.l	pr,@-r15
	sts.l	mach,@-r15
	sts.l	macl,@-r15
	mov.l	r9,@-r15
	mov.l	r10,@-r15
	mov.l	r11,@-r15
	mov.l	r12,@-r15
	mov.l	r13,@-r15
	mov.l	r14,@-r15
	mov	r2,r11			! r11 = the block
	mov.l	p_tick,r1
	mov.l	@r1,r10			! r10 = the tick
	mova	1f,r0
	mov.l	1f,r9
	bra	3f
	add	r0,r9			! r9 = the words of this file
	.p2align 2
1:	.long	vars-1b
p_tick:	.long	0x0B0C5258
3:	mov	#ST_VERSION,r0
	mov.b	@(r0,r11),r0
	cmp/eq	#SHOWN_VERSION,r0
	bf	9f
	bsr	answer
	nop
	bsr	changes
	nop
	bsr	question
	nop
	bsr	send
	nop
9:	mov.l	@r15+,r14
	mov.l	@r15+,r13
	mov.l	@r15+,r12
	mov.l	@r15+,r11
	mov.l	@r15+,r10
	mov.l	@r15+,r9
	lds.l	@r15+,macl
	lds.l	@r15+,mach
	lds.l	@r15+,pr
	rts
	nop

! The keys held while the question is up: NO. They must have been let go since
! they started the recording. It is written a quarter of a second before
! the recorder itself would act on them, which it then leaves.
answer:
	mov.l	@(V_ASKING,r9),r0
	tst	r0,r0
	bt	9f
	mov.l	p_keys,r1
	mov.l	@r1,r2
	mov.l	@(4,r1),r3
	mov	#1,r0
	tst	r2,r2
	bt	8f
	tst	r3,r3
	bt	8f
	mov.l	@(V_KEYS,r9),r0
	tst	r0,r0
	bt	9f
	cmp/eq	#1,r0
	bf	1f
	mov	#2,r0
	mov.l	r10,@(V_DOWN,r9)
8:	rts
	mov.l	r0,@(V_KEYS,r9)
1:	mov.l	@(V_DOWN,r9),r1
	mov	r10,r2
	sub	r1,r2
	mov.w	c_held,r1
	cmp/hs	r1,r2
	bf	9f
	mov	#1,r1
	mov.w	c_no,r0
	mov.l	r1,@(r0,r11)
	mov	#0,r0
	mov.l	r0,@(V_ASKING,r9)
9:	rts
	nop
c_held:	.word	750
c_no:	.word	ST_NO
	.p2align 2
p_keys:	.long	0x0B54C9B4		! TAG LIST, then INFO

! When the recorder's phase and reason last changed, for the texts that stay
! only a while.
changes:
	mov.w	@(ST_PHASE,r11),r0
	extu.w	r0,r0
	mov.l	@(V_LAST,r9),r1
	cmp/eq	r0,r1
	bt	9f
	mov.l	r0,@(V_LAST,r9)
	mov	r9,r2
	add	#V_CHANGED,r2
	mov.l	r10,@r2
9:	rts
	nop

! Decides once a recording whether to ask, and takes the question away.
question:
	mov.b	@(ST_PHASE,r11),r0
	cmp/eq	#1,r0
	bf	7f
	mov.l	@(ST_START,r11),r1
	mov.l	@(V_START,r9),r2
	cmp/eq	r1,r2
	bt	2f
	mov	r9,r4
	add	#V_MASK,r4
	mov.l	@r4,r3
	mov.l	r1,@(V_START,r9)
	mov.l	@(V_ASKED,r9),r2
	not	r2,r2
	and	r2,r3
	mov.l	r3,@(V_ASKING,r9)
	mov	#0,r0
	mov.l	r0,@(V_KEYS,r9)
	rts
	mov.l	r10,@(V_SINCE,r9)
2:	mov.l	@(V_ASKING,r9),r3
	tst	r3,r3
	bt	9f
	mov.l	@(V_SINCE,r9),r1
	mov	r10,r2
	sub	r1,r2
	mov.w	3f,r1
	cmp/hs	r1,r2
	bf	9f
	mov.l	@(V_ASKED,r9),r2	! no answer: kept, and not asked again
	or	r3,r2
	mov.l	r2,@(V_ASKED,r9)
7:	mov	#0,r3
	mov.l	r3,@(V_ASKING,r9)
9:	rts
	nop
3:	.word	QUESTION_MS

! Puts the words into the brightness, one after the other. The word is changed
! with movli/movco, for a level or a BPM another task sets meanwhile to stay. A
! level of 5, the dimmed screen, is left alone: the firmware compares with it.
send:
	sts.l	pr,@-r15
	mov.l	p_bright,r13
	mov.l	@(V_AT,r9),r1
	mov	r10,r2
	sub	r1,r2
	mov.l	@(V_FREE,r9),r0
	tst	r0,r0
	bf	3f
	mov	#40,r1
	cmp/hs	r1,r2
	bt	2f
	mov.l	@(V_TURN,r9),r0		! it stands, unless the level was set
	shll	r0
	add	#V_WORDS,r0
	mov.w	@(r0,r9),r3
	extu.w	r3,r3
	mov	r3,r5
	shll16	r5
1:	movli.l	@r13,r0
	mov	r0,r4
	shlr16	r4
	cmp/eq	r3,r4
	bt	9f
	extu.w	r0,r0
	cmp/eq	#5,r0
	bt	9f
	or	r5,r0
	movco.l	r0,@r13
	bf	1b
	bra	9f
	nop
2:	movli.l	@r13,r0			! free the half, if it is still ours
	cmp/pz	r0
	bt	4f
	extu.w	r0,r0
	movco.l	r0,@r13
	bf	2b
4:	mov	#1,r0
	mov.l	r0,@(V_FREE,r9)
	bra	9f
	mov.l	r10,@(V_AT,r9)
3:	mov	#20,r1
	cmp/hs	r1,r2
	bf	9f
	mov.l	@(V_TURN,r9),r0
	add	#1,r0
	cmp/eq	#7,r0
	bf	5f
	mov	#0,r0
	bsr	words
	nop
	tst	r0,r0			! it was being written: next pass
	bf	9f
	mov	#0,r0
5:	mov.l	r0,@(V_TURN,r9)
	mov	#0,r0
	mov.l	r0,@(V_FREE,r9)
	mov.l	r10,@(V_AT,r9)
9:	lds.l	@r15+,pr
	rts
	nop
	.p2align 2
p_bright:	.long	0x10DC1540	! the screen's brightness

! Makes the seven words. r0 = 0, or 1 when the block was being written.
words:
	sts.l	pr,@-r15
	mov.l	@(ST_COUNT,r11),r12
	mov	r12,r0
	tst	#1,r0
	bt	1f
	bra	9f
	nop
1:	bsr	players
	nop
	bsr	mode			! r5 = mode, r6 = ms, r7 = recorders
	nop
	mov.l	@(ST_COUNT,r11),r1
	cmp/eq	r1,r12
	bt	1f
	bra	9f
	nop
1:	mov.l	c_thou,r1
	dmulu.l	r1,r6
	sts	mach,r2
	mov	#-6,r1
	shld	r1,r2			! seconds
	mov.w	c_fff,r4
	mov	r9,r13
	add	#V_WORDS,r13

	mov	r5,r3			! 0
	shll8	r3
	mov.b	@(ST_WHY,r11),r0
	mov	#M_THEIRS,r1
	cmp/eq	r1,r5
	bf	1f
	mov	r14,r0			! its reason, not ours
1:	and	#7,r0
	shll2	r0
	shll2	r0
	shll	r0
	or	r0,r3
	mov.b	@(ST_OWN,r11),r0
	and	#7,r0
	shll2	r0
	add	#1,r0
	or	r0,r3
	mov.w	r3,@r13
	mov.l	c_sixty,r1		! 1 and 2
	dmulu.l	r1,r2
	sts	mach,r3
	mov	#-5,r1
	shld	r1,r3			! minutes
	mov	r3,r0
	and	r4,r0
	mov.w	r0,@(2,r13)
	mov	#60,r1
	mul.l	r1,r3
	sts	macl,r1
	sub	r1,r2
	mov	r3,r0
	and	#63,r0
	shll2	r0
	shll2	r0
	shll2	r0
	or	r2,r0
	mov.w	r0,@(4,r13)
	mov.w	@(8,r13),r0		! 4: `players` left its half there
	mov	r0,r3
	mov	#ST_MIXER,r0
	mov.b	@(r0,r11),r0
	and	#3,r0
	shll2	r0
	shll2	r0
	shll2	r0
	or	r3,r0
	mov.w	r0,@(8,r13)
	mov	r7,r0			! 5
	mov.w	r0,@(10,r13)
	mov.l	@(V_ASKING,r9),r0	! 6
	mov.w	r0,@(12,r13)

	mov	#M_ON,r1		! this deck counts as recorded once its
	cmp/eq	r1,r5			! records arrive: 2 becomes 5
	bf	1f
	mov.l	@(V_ARRIVES,r9),r0
	tst	r0,r0
	bf	1f
	mov.b	@(ST_OWN,r11),r0
	add	#-1,r0
	mov	r0,r1
	shll	r1
	add	r0,r1
	mov	#7,r2
	shld	r1,r2
	mov.w	@(6,r13),r0
	xor	r2,r0
	mov.w	r0,@(6,r13)
1:	mov	#0,r5			! the marks
	mov	#7,r6
	mov	r13,r2
2:	mov.w	@r2,r0
	and	r4,r0
	bsr	3f
	nop
	dt	r6
	bf	2b
	bra	8f
	mov	#0,r0
3:	mov	r5,r1			! mark r0 as word r5
	add	#8,r1
	shll8	r1
	shll2	r1
	shll2	r1
	or	r1,r0
	mov.w	r0,@r2
	add	#2,r2
	rts
	add	#1,r5
9:	mov	#1,r0
8:	lds.l	@r15+,pr
	rts
	nop
c_fff:	.word	0xFFF
	.p2align 2
c_thou:	.long	0x10624DD3		! / 1000 with the shift by 38
c_sixty:	.long	0x88888889		! / 60 with the shift by 37

! Words 3 and 4, and who is recorded only roughly.
players:
	mov	#0,r5			! 3 bits a player
	mov	#0,r6			! as in word 6
	mov	#0,r7			! those gone
	mov	#0,r3			! the player - 1
	mov	r11,r4
	add	#ST_PLAYERS,r4
1:	mov.b	@r4,r0
	and	#7,r0
	mov	r0,r1
	mov	#1,r2
	shld	r3,r2			! its bit
	tst	r1,r1
	bf	2f
	or	r2,r7
	mov	#6,r0
	shld	r0,r2
	or	r2,r7
	bra	5f
	nop
2:	cmp/eq	#1,r0
	bf	3f
	or	r2,r6
3:	cmp/eq	#5,r0
	bf	4f
	mov	#6,r0
	shld	r0,r2
	or	r2,r6
4:	mova	codes,r0
	mov.b	@(r0,r1),r1
	mov	r1,r0
	cmp/eq	#5,r0			! has the mod: exact only as it comes in
	bf	6f
	mov.b	@(ST_PHASE,r11),r0
	add	#-1,r0
	mov	#2,r2
	cmp/hs	r2,r0			! nothing to come in outside a recording
	bt/s	7f
	mov	#2,r2
	mov.b	@(1,r4),r0
	tst	r0,r0
	bt	6f
7:	mov	r2,r1
6:	mov	r3,r0
	add	r3,r0
	add	r3,r0
	shld	r0,r1
	or	r1,r5
5:	add	#12,r4
	add	#1,r3
	mov	r3,r0
	cmp/eq	#6,r0
	bf	1b

	mov	r9,r1
	add	#V_MASK,r1
	mov.l	r6,@r1
	mov.l	@(V_ASKED,r9),r1	! another player may come under its number
	not	r7,r7
	and	r7,r1
	mov.l	r1,@(V_ASKED,r9)
	mov	r9,r2
	add	#V_WORDS,r2
	mov.w	2f,r1
	mov	r5,r0
	and	r1,r0
	mov.w	r0,@(6,r2)
	mov	#-12,r1
	shld	r1,r5
	mov	r5,r0
	rts
	mov.w	r0,@(8,r2)
2:	.word	0xFFF
	.p2align 2
codes:	.byte	0,1,5,3,2,4,0,0		! by the block's state, 5 as told above

! What the row says: r5 = the mode, r6 = its time in ms, r7 = the players it
! is about, r14 = why the recorder of this deck stopped. A recording of this
! deck's own comes first, then who records it, then how the last one ended.
mode:
	mov	#0,r7
	mov	#0,r14
	mov.l	r7,@(V_ARRIVES,r9)
	mov.b	@(ST_PHASE,r11),r0
	add	#-1,r0
	mov	#2,r1
	cmp/hs	r1,r0
	bt	1f
	mov.l	@(ST_START,r11),r1
	mov	r10,r6
	sub	r1,r6
	rts
	mov	#M_REC,r5

1:	sts.l	pr,@-r15
	mov	#M_READY,r5		! the most telling recorder, M_READY for none
	mov	#0,r6
	mov	#0,r3
	mov	r11,r4
	add	#64,r4
	add	#ST_RECORDERS - 64,r4
2:	mov.l	@(8,r4),r1
	mov	r10,r2
	sub	r1,r2			! r2 = since its last call
	mov.b	@r4,r0
	tst	r0,r0
	bt	6f
	cmp/eq	#4,r0
	bt	3f
	cmp/eq	#3,r0
	bt	4f
	mov.w	c_5000,r0
	cmp/hs	r0,r2
	bt	3f
	mov.w	c_108,r0		! what it has against what there is
	mov.l	@(r0,r11),r1
	mov.l	@(12,r4),r0
	sub	r0,r1
	mov	#64,r0
	cmp/hi	r0,r1
	bt	8f
	mov	#1,r0			! our records arrive there
	mov.l	r0,@(V_ARRIVES,r9)
8:	mov	#M_ON,r1		! it records and asks
	mov.l	@(4,r4),r0
	bsr	7f
	mov	r10,r2
	bra	6f
	nop
3:	mov.l	c_60000,r0		! it asks no more
	cmp/hs	r0,r2
	bt	6f
	bra	5f
	mov	#M_VANISHED,r1
4:	mov.b	@(1,r4),r0		! it said it stopped
	add	#-2,r0
	mov	#4,r1
	cmp/hs	r1,r0
	bt/s	8f
	mov	#M_ENDED,r1
	mov.l	c_60000,r0
	cmp/hs	r0,r2
	bt	6f
	bra	5f
	mov	#M_THEIRS,r1
8:	mov.w	c_10000,r0
	cmp/hs	r0,r2
	bt	6f
5:	mov.l	@(8,r4),r2
	mov.l	@(4,r4),r0
	bsr	7f
	nop
6:	add	#20,r4
	add	#1,r3
	mov	r3,r0
	cmp/eq	#6,r0
	bf	2b
	lds.l	@r15+,pr
	mov	r5,r0
	cmp/eq	#M_READY,r0
	bf	9f
	bra	own
	nop

! Take player r3 with mode r1 and the time from r0 to r2, if that says more
! than what is there; the same mode adds its number and keeps the longer time.
7:	sub	r0,r2
	mova	weight,r0
	mov.l	r12,@-r15
	mov.l	r13,@-r15
	mov	r0,r13
	mov	r1,r0
	mov.b	@(r0,r13),r12
	mov	r5,r0
	mov.b	@(r0,r13),r0
	mov.l	@r15+,r13
	cmp/gt	r0,r12
	bt/s	1f
	cmp/eq	r0,r12
	bf/s	9f
	mov.l	@r15+,r12
	cmp/hi	r6,r2
	bf	2f
	bra	2f
	mov	r2,r6
1:	mov.l	@r15+,r12
	mov	#0,r7
	mov	r1,r5
	mov	r2,r6
	mov.b	@(1,r4),r0
	mov	r0,r14
2:	mov	#1,r0
	shld	r3,r0
	or	r0,r7
9:	rts
	nop

! Nobody else: how this deck's last recording ended.
own:	mov.l	@(ST_STOP,r11),r6
	mov.l	@(ST_START,r11),r1
	sub	r1,r6
	mov.b	@(ST_PHASE,r11),r0
	mov	r0,r1
	mov.b	@(ST_WHY,r11),r0
	cmp/eq	#5,r0
	bt/s	2f
	mov	#M_NOSTICK,r5
	mov	r0,r2
	mov	r1,r0
	cmp/eq	#3,r0
	bf	3f
	mov	r2,r0
	cmp/eq	#1,r0
	bt/s	2f
	mov	#M_STOPPED,r5
	cmp/eq	#6,r0
	bt/s	2f
	mov	#M_DISCARDED,r5
	tst	r0,r0
	bt	3f
	rts				! by itself: until the next start
	mov	#M_FAILED,r5
2:	mov	r9,r1
	add	#V_CHANGED,r1
	mov.l	@r1,r1
	mov	r10,r2
	sub	r1,r2
	mov.w	c_10000,r1
	cmp/hs	r1,r2
	bf	9b
3:	mov	#0,r6
	rts
	mov	#M_READY,r5
c_108:	.word	108
c_5000:	.word	5000
c_10000:	.word	10000
	.p2align 2
c_60000:	.long	60000
weight:	.byte	0,0,0,4,0,0,0,0,3,2,1	! by mode: what goes before what
	.p2align 2

vars:
	.long	6			! the first pass makes the words
	.long	0
	.long	1
	.space	V_WORDS - 12
	.space	16
