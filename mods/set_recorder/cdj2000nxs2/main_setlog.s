! SPDX-License-Identifier: GPL-2.0-or-later
!
! The set log for the CDJ-2000NXS2 MAIN firmware (SH7724, SH-4,
! little-endian): with TAG LIST and INFO held for a second the player writes
! down what it does until they are held again, to CDJ-SET/NNNN.SET on the USB
! stick, or on the SD card when there is no stick. recset.py reads the file.
!
! Players that are linked and have this mod too let one of them write all their
! logs: main_setlink.inc.
!
! Two halves. The hook, on the DJcont output task's loop (tcnet's site), reads
! the keys and the deck on every pass and puts records in a ring in RAM; it
! waits for nothing. A task of its own, made at the first start, sleeps, writes
! the ring and flushes the file every 5 s. All of it goes through the
! firmware's file layer, at the priority the play history is written with,
! behind the reads of the track. Until the first start no file is touched.
!
! A drive that goes away while recording ends the recording: from then on the
! file pointer is not used again, whatever is plugged in next, because it
! belongs to the file system that is gone.
!
! While the file is being written the DISC EJECT lamp blinks.
!
! Records are 32 bytes. Times are the 1 ms tick, positions are ms.
!
!     0 head   "CDJSET1" at @1, "CDJ-2000NXS2" @8, player @24, @25 how many
!              ms off a position is told at once (0: 20), tick @28
!     1 state  play state @1, flags @2 (1 MASTER TEMPO, 2 reverse, 0x40 the
!              hook did not run for a while before this, 0x80 records were
!              lost), link flags @3, tick @4, position @8, tempo @12
!              (0x100000 = 100 %, also of a deck that stands), BPM word @16, pitch @20, loop in @24 and
!              out @28
!     2 load   source player, slot, type @1..3, tick @4, track id @8 (0: the
!              track went out), length in s @12
!     3 text   kind @1 (0 path, 1 title, 2 artist), number of the piece @2,
!              UTF-16 characters in it @3, the text @4: the path in UTF-16,
!              the others in UTF-8 up to the first 0
!     4 end    why @1 (1 the keys, 6 thrown away), tick @4
!     5 heard  what another player sent on the link: player @1, 1 a beat or
!              2 a status @2, beat in the bar or play state @3, tick @4, and of
!              a status the beat number @8, source as in a load @12, track id @16
!
!     7 others  records of another player: main_setlink.inc
!
! State words live inside this file, which runs from RAM.

	.equ	RECORDS, 2048
	.equ	RECORDS2, 1024		! of the other players
	.equ	STACK, 0x1000
	.equ	OFF_MS, 5		! a position so far from where the last one leads is told, 10 ms after it

	.equ	PHASE, 0		! 0 idle, 1 recording, 2 stopping
	.equ	HELD, 4			! 0 keys up, 1 both down, 2 acted on
	.equ	SINCE, 8
	.equ	RING, 12
	.equ	HEAD, 16
	.equ	TAIL, 20
	.equ	LOST, 24
	.equ	TASK, 28
	.equ	DEAD, 32		! the drive went away
	.equ	DRIVE, 36		! its entry in the drive table
	.equ	LETTER, 40
	.equ	FILE, 44
	.equ	LAST_T, 48		! the last state record
	.equ	LAST_P, 52
	.equ	LAST_S, 56
	.equ	LAST_C, 60
	.equ	MORE, 64
	.equ	PASS, 0			! from MORE on
	.equ	SOURCE, 4
	.equ	TRACK, 8
	.equ	LOADED, 12
	.equ	LAST_IN, 16
	.equ	LAST_OUT, 20
	.equ	COUNT, 24
	.equ	HEARD, 28		! beat, beat number, play state of players 1-4
	.equ	ENDPOS, 76		! the ring's head when the log ended
	.equ	FOLLOW_T, 80		! when another player last asked for records
	.equ	RESTATE, 84		! 1: the ring is to get a head and all that holds
	.equ	HEADPOS, 88		! where the last head is, and since when
	.equ	HEAD_T, 92
	.equ	RING2, 96		! the other players' records
	.equ	HEAD2, 100
	.equ	TAIL2, 104
	.equ	REASON, 108		! why the log ended
	.equ	START_T, 112
	.equ	STOP_T, 116
	.equ	DRAINED, 120		! the others' records are all in
	.equ	LOST_N, 124

	! a call into the firmware, with the FPU mode its own calls use
	.macro	firmware reg
	sts	fpscr,r1
	mov.l	r1,@-r15
	mov.l	.Lmask\@,r2
	and	r2,r1
	jsr	@\reg
	lds	r1,fpscr
	mov.l	@r15+,r1
	lds	r1,fpscr
	bra	.Lafter\@
	nop
	.p2align 2
.Lmask\@:	.long	0xFFE7FFFF
.Lafter\@:
	.endm

	.text
	.global setlog
setlog:
	sts.l	pr,@-r15
	mov.l	r8,@-r15
	mov.l	r9,@-r15
	mov.l	r10,@-r15
	mov.l	r11,@-r15
	mov.l	r12,@-r15
	mov.l	r13,@-r15
	bsr	variables
	nop
	mov	r8,r12
	add	#MORE,r12
	mov.l	p_tick,r1
	bsr	keys
	mov.l	@r1,r10
	mov.l	@(PHASE,r8),r0
	tst	r0,r0
	bt	2f
	mov.l	@(DRIVE,r8),r1
	mov.l	@(4,r1),r1
	extu.w	r1,r1
	mov	#3,r2
	cmp/eq	r1,r2
	bt	2f
	mov	#1,r1
	mov.l	r1,@(DEAD,r8)
2:	bsr	discard
	nop
	bsr	looked
	nop
	tst	r0,r0
	bt	1f
	mov	#RESTATE,r0
	mov.l	@(r0,r12),r1
	tst	r1,r1
	bt	3f
	bsr	restate
	nop
3:	bsr	sample
	nop
	mov.l	@(PHASE,r8),r0
	cmp/eq	#1,r0
	bf	1f
	bsr	others
	nop
1:	bsr	link
	nop
	mov.l	@r15+,r13
	mov.l	@r15+,r12
	mov.l	@r15+,r11
	mov.l	@r15+,r10
	mov.l	@r15+,r9
	mov.l	@r15+,r8
	lds.l	@r15+,pr
	rts
	nop

! r8 = the state words. Clobbers r0.
variables:
	mova	1f,r0
	mov.l	1f,r8
	rts
	add	r0,r8
	.p2align 2
1:	.long	words - 1b

! Both keys down for a second start or stop; they have to come up in between.
keys:
	sts.l	pr,@-r15
	mov.l	p_keys,r1
	mov.l	@r1,r2
	mov.l	@(4,r1),r3
	tst	r2,r2
	bt	up
	tst	r3,r3
	bt	up
	mov.l	p_whats,r1		! nothing comes of either for the player: main_heldkeys.inc
	mov	#0,r0
	mov.l	r0,@r1
	mov.l	r0,@(16,r1)
	mov.l	@(HELD,r8),r0
	tst	r0,r0
	bf	1f
	mov	#1,r0
	mov.l	r0,@(HELD,r8)
	bra	9f
	mov.l	r10,@(SINCE,r8)
1:	cmp/eq	#1,r0
	bf	9f
	mov.l	@(SINCE,r8),r1
	mov	r10,r2
	sub	r1,r2
	mov.w	c_1000,r1
	cmp/hs	r1,r2
	bf	9f
	mov	#2,r0
	mov.l	r0,@(HELD,r8)
	mov.l	@(PHASE,r8),r0
	tst	r0,r0
	bf	2f
	bsr	start
	nop
	bra	9f
	nop
2:	cmp/eq	#1,r0
	bf	9f
	bsr	stop
	mov	#1,r4
	bra	9f
	nop
up:	mov	#0,r0
	mov.l	r0,@(HELD,r8)
9:	lds.l	@r15+,pr
	rts
	nop

c_1000:	.word	1000
	.p2align 2
p_tick:	.long	0x0B0C5258
p_keys:	.long	0x0B54C9B4		! TAG LIST, then INFO
p_whats:	.long	0x0B54634C		! what is to be done about TAG LIST; INFO's 16 bytes on

! Ends the log, r4 = why. r0 = 0 if the ring had no room for its end: only the
! keys end it then.
stop:
	sts.l	pr,@-r15
	bsr	slot
	nop
	tst	r0,r0
	bt	1f
	mov	r4,r1
	shll8	r1
	add	#4,r1
	mov.l	r1,@r0
	bsr	commit
	mov.l	r10,@(4,r0)
	bra	2f
	nop
1:	mov	r4,r0
	cmp/eq	#1,r0
	bf	3f
2:	mov.l	@(HEAD,r8),r1
	mov	#ENDPOS,r0
	mov.l	r1,@(r0,r12)
	mov	#REASON,r0
	mov.l	r4,@(r0,r12)
	mov	#STOP_T,r0
	mov.l	r10,@(r0,r12)
	mov	#2,r0
	mov.l	r0,@(PHASE,r8)
	lds.l	@r15+,pr
	rts
	nop
3:	lds.l	@r15+,pr
	rts
	mov	#0,r0

start:
	sts.l	pr,@-r15
	mov	#START_T,r0
	mov.l	r10,@(r0,r12)
	mov	#STOP_T,r0
	mov.l	r10,@(r0,r12)		! as long as it has not begun
	mov	#5,r1
	mov	#REASON,r0
	mov.l	r1,@(r0,r12)
	mov.l	p_drives,r4		! the USB stick, else the SD card
	bsr	usable
	mov	#0x43,r5
	tst	r0,r0
	bf	1f
	add	#-12,r4
	bsr	usable
	mov	#0x42,r5
	tst	r0,r0
	bt	9f
1:	mov.l	r4,@(DRIVE,r8)
	mov.l	r5,@(LETTER,r8)
	mov	#4,r1
	mov	#REASON,r0
	mov.l	r1,@(r0,r12)
	bsr	room
	nop
	tst	r0,r0
	bt	9f

	mov.l	@(HEAD,r8),r1		! what is in the ring already is another's
	mov.l	r1,@(TAIL,r8)
	mov	#0,r0
	mov.l	r0,@(LOST,r8)
	mov.l	r0,@(DEAD,r8)
	mov.l	r0,@(FILE,r8)
	mov.l	r0,@(COUNT,r12)
	mov	r12,r1
	add	#HEARD,r1
	mov	#12,r2
1:	mov.l	r0,@r1
	dt	r2
	bf/s	1b
	add	#4,r1
	mov	#-1,r0
	mov.l	r0,@(HEARD + 4,r12)
	mov.l	r0,@(HEARD + 16,r12)
	mov.l	r0,@(HEARD + 28,r12)
	mov	r12,r1
	add	#HEARD + 40,r1
	mov.l	r0,@r1
	mov	#0,r1
	mov	#LOST_N,r0
	mov.l	r1,@(r0,r12)
	mov	#DRAINED,r0
	mov.l	r1,@(r0,r12)
	bsr	restate
	nop

	mov.l	@(TASK,r8),r0
	cmp/pl	r0
	bt	4f
	mov.l	@(RING,r8),r2
	mov.l	c_ring,r1
	add	r1,r2
	mova	task,r0
	mov	r0,r5
	mov.l	r2,@(20,r5)
	mova	p_writer,r0
	mov.l	p_writer,r1
	add	r1,r0
	mov.l	r0,@(8,r5)
	mov	#0,r4
	mov.l	p_acre_tsk,r3
	firmware r3
	mov.l	r0,@(TASK,r8)
	cmp/pl	r0
	bf	9f
4:	mov	#0,r1
	mov	#REASON,r0
	mov.l	r1,@(r0,r12)
	mov	#STOP_T,r0
	mov.l	r1,@(r0,r12)
	mov	#1,r0
	mov.l	r0,@(PHASE,r8)
9:	lds.l	@r15+,pr
	rts
	nop

! Makes the rings, once. r0 = 0 without memory for them.
room:
	sts.l	pr,@-r15
	mov.l	@(RING,r8),r0
	tst	r0,r0
	bf	1f
	mov.l	c_room,r4
	mov.l	p_malloc,r3
	firmware r3
	tst	r0,r0
	bt	1f
	add	#31,r0
	mov	#-32,r1
	and	r0,r1
	mov.l	c_ring1,r2
	add	r1,r2
	mov	#RING2,r0
	mov.l	r2,@(r0,r12)
	mov.l	r1,@(RING,r8)
	mov	r1,r0
1:	lds.l	@r15+,pr
	rts
	nop

! Puts a head in the ring and has the track and the deck's state follow, for a
! reader that begins here.
restate:
	sts.l	pr,@-r15
	mov	#RESTATE,r0
	mov	#1,r1
	mov.l	r1,@(r0,r12)
	mov.l	@(HEAD,r8),r4
	bsr	slot
	nop
	tst	r0,r0
	bt	9f
	mov	r0,r7
	mova	head,r0
	mov	#7,r2
3:	mov.l	@r0+,r1
	mov.l	r1,@r7
	dt	r2
	bf/s	3b
	add	#4,r7
	mov.l	r10,@r7
	mov.l	p_device,r1
	mov.b	@r1,r0
	add	#-4,r7
	bsr	commit
	mov.b	r0,@r7
	mov	#HEADPOS,r0
	mov.l	r4,@(r0,r12)
	mov	#HEAD_T,r0
	mov.l	r10,@(r0,r12)
	mov	#0,r1
	mov	#RESTATE,r0
	mov.l	r1,@(r0,r12)
	mov.l	r1,@(LOADED,r12)
	mov.l	r10,@(PASS,r12)
	mov.l	r10,@(LAST_T,r8)
	mov	#-1,r0
	mov.l	r0,@(LAST_C,r8)
9:	lds.l	@r15+,pr
	rts
	nop

! Whether the hook is to look at the deck: for a log of its own, or for a player
! that asked in the last 10 s. r0 = 1 or 0.
	.p2align 2
looked:
	sts.l	pr,@-r15
	mov.l	@(PHASE,r8),r0
	cmp/eq	#1,r0
	bf	1f
	mov.l	@(DEAD,r8),r1
	tst	r1,r1
	bt	3f
1:	mov	#FOLLOW_T,r0
	mov.l	@(r0,r12),r1
	tst	r1,r1
	bt	2f
	mov	r10,r2
	sub	r1,r2
	mov.w	k_10000,r1
	cmp/hs	r1,r2
	bt	2f
	bsr	room
	nop
	tst	r0,r0
	bf	3f
	mov	#FOLLOW_T,r0		! no memory: until it asks again
	mov	#0,r1
	mov.l	r1,@(r0,r12)
2:	lds.l	@r15+,pr
	rts
	mov	#0,r0
3:	lds.l	@r15+,pr
	rts
	mov	#1,r0

! Ends the log if the display wants it thrown away. Keys that are down then
! have done their work: without that the same press would start the next log.
discard:
	sts.l	pr,@-r15
	mov.w	k_request,r0
	mov.l	@(r0,r8),r1
	tst	r1,r1
	bt	9f
	mov.l	@(PHASE,r8),r0
	cmp/eq	#1,r0
	bf	1f
	bsr	stop
	mov	#6,r4
	tst	r0,r0
	bt	9f			! the ring is full: the next time
1:	mov.w	k_request,r0
	mov	#0,r1
	mov.l	r1,@(r0,r8)
	mov	#2,r1
	mov.l	r1,@(HELD,r8)
9:	lds.l	@r15+,pr
	rts
	nop
k_10000:	.word	10000
k_request:	.word	REQUEST

! r0 = 1 if the drive at r4 takes files: a FAT one that is not protected.
usable:
	mov.l	@(4,r4),r0
	extu.w	r0,r0
	cmp/eq	#3,r0
	bf	1f
	mov.l	@r4,r0
	tst	#1,r0
	bf	1f
	rts
	mov	#1,r0
1:	rts
	mov	#0,r0

	.p2align 2
p_drives:	.long	0x0BF8E894
c_ring1:	.long	RECORDS * 32
c_ring:		.long	(RECORDS + RECORDS2) * 32
c_room:		.long	(RECORDS + RECORDS2) * 32 + STACK + 512 + 32
p_malloc:	.long	0x08344A9C
p_acre_tsk:	.long	0x085142D8
p_device:	.long	0x0AB84CFA
p_writer:	.long	writer - p_writer
task:
	.long	2			! runs from the start
	.long	0
	.long	0			! writer
	.long	7			! priority
	.long	STACK
	.long	0			! its stack, behind the ring
	.long	0
head:
	.byte	0
	.ascii	"CDJSET1"
	.ascii	"CDJ-2000NXS2"
	.long	0
	.byte	0, OFF_MS, 0, 0
	.p2align 2

! r0 = the next free record, cleared, or 0 with the ring full. Without a log of
! its own nothing is waiting in it. Clobbers r1-r3.
slot:
	mov.l	@(PHASE,r8),r0
	tst	r0,r0
	bf/s	3f
	mov.l	@(HEAD,r8),r1
	mov.l	r1,@(TAIL,r8)
3:	mov.l	@(TAIL,r8),r2
	mov	r1,r0
	sub	r2,r0
	mov.w	c_records,r3
	cmp/hs	r3,r0
	bt	2f
	add	#-1,r3
	and	r3,r1
	shll2	r1
	shll2	r1
	shll	r1
	mov.l	@(RING,r8),r0
	add	r1,r0
	mov	#0,r1
	mov	#8,r2
	mov	r0,r3
1:	mov.l	r1,@r3
	dt	r2
	bf/s	1b
	add	#4,r3
	rts
	nop
2:	mov	#1,r1
	mov.l	r1,@(LOST,r8)
	mov	#LOST_N,r0
	mov.l	@(r0,r12),r1
	add	#1,r1
	mov.l	r1,@(r0,r12)
	rts
	mov	#0,r0

! Hands the record of slot over. Clobbers r1.
commit:
	mov.l	@(HEAD,r8),r1
	add	#1,r1
	rts
	mov.l	r1,@(HEAD,r8)
c_records:	.word	RECORDS

! One look at the deck: a load or its end when the track changed, then a state
! record if something happened or 100 ms went by.
sample:
	sts.l	pr,@-r15
	mov.l	p_device2,r1
	mov.b	@r1,r0
	extu.b	r0,r0
	mov	#4,r1
	cmp/hi	r1,r0
	bt	1f
	tst	r0,r0
	bf	2f
1:	mov	#1,r0
2:	mov.w	c_record,r1
	mul.l	r0,r1
	sts	macl,r9
	mov.l	p_records,r1
	add	r1,r9
	mov.l	p_djcont,r11

	mov	#0x78,r0
	mov.b	@(r0,r9),r0
	extu.b	r0,r0
	mov.l	@(LOADED,r12),r1
	tst	r0,r0
	bt	3f
	cmp/eq	#2,r0			! loading
	bt	3f
	tst	r1,r1
	bt	4f
	mov.l	@(0x28,r9),r2
	mov.l	@(SOURCE,r12),r3
	cmp/eq	r2,r3
	bf	4f
	mov.l	@(0x2C,r9),r2
	mov.l	@(TRACK,r12),r3
	cmp/eq	r2,r3
	bt	5f
4:	bsr	load
	nop
	bra	5f
	nop
3:	tst	r1,r1
	bt	5f
	bsr	unload
	nop

5:	mov	#0x78,r0
	mov.b	@(r0,r9),r0
	extu.b	r0,r13			! play state, flags and link flags
	mov.w	o_mt,r0
	mov.b	@(r0,r11),r1
	add	#-1,r0
	mov.b	@(r0,r11),r2
	tst	r1,r1
	movt	r1
	mov	#1,r0
	xor	r0,r1
	tst	r2,r2
	movt	r2
	xor	r0,r2
	shll	r2
	or	r2,r1
	shll8	r1
	or	r1,r13
	mov.w	o_flags,r0
	mov.b	@(r0,r9),r1
	extu.b	r1,r1
	shll16	r1
	or	r1,r13
	mov.w	o_position,r0
	mov.l	@(r0,r11),r4
	mov.w	o_speed,r0
	mov.l	@(r0,r11),r5
	mov.w	o_loop_in,r0
	mov.l	@(r0,r11),r6
	mov.w	o_loop_out,r0
	mov.l	@(r0,r11),r7

	mov.l	@(PASS,r12),r1
	mov	r10,r2
	sub	r1,r2
	mov.l	r10,@(PASS,r12)
	mov	#100,r3
	cmp/hi	r3,r2
	bf	6f
	mov	#0x40,r1
	shll8	r1
	bra	state
	or	r1,r13
6:	mov.l	@(LAST_C,r8),r1
	cmp/eq	r1,r13
	bf	state
	mov.l	@(LAST_IN,r12),r1
	cmp/eq	r1,r6
	bf	state
	mov.l	@(LAST_OUT,r12),r1
	cmp/eq	r1,r7
	bf	state
	mov.l	@(LAST_T,r8),r1
	mov	r10,r2
	sub	r1,r2			! since the last record
	cmp/hs	r3,r2
	bt	state
	mov	#10,r1
	cmp/hs	r1,r2
	bf	9f
	mov.l	@(LAST_S,r8),r1
	cmp/eq	r1,r5
	bf	state
	mov	r13,r0			! the speed is the tempo, also of a deck that
	and	#0xFF,r0		! stands: it moves in play, loop and cue play
	cmp/eq	#3,r0
	bt	1f
	cmp/eq	#4,r0
	bt	1f
	cmp/eq	#7,r0
	bt	1f
	mov	#0,r1
1:	dmuls.l	r1,r2			! where that one and its speed lead to
	sts	mach,r1
	sts	macl,r2
	shll8	r1
	shll2	r1
	shll2	r1
	shlr16	r2
	shlr2	r2
	shlr2	r2
	or	r2,r1
	mov	r13,r0
	shlr8	r0
	tst	#2,r0
	bt	7f
	neg	r1,r1
7:	mov.l	@(LAST_P,r8),r2
	add	r1,r2
	mov	r4,r1
	sub	r2,r1
	cmp/pz	r1
	bt	8f
	neg	r1,r1
8:	mov	#OFF_MS,r2
	cmp/hi	r2,r1
	bt	state
9:	lds.l	@r15+,pr
	rts
	nop

state:
	mov.l	r10,@(LAST_T,r8)
	mov.l	r4,@(LAST_P,r8)
	mov.l	r5,@(LAST_S,r8)
	mov.l	r6,@(LAST_IN,r12)
	mov.l	r7,@(LAST_OUT,r12)
	mov.l	c_nogap,r1
	and	r13,r1
	mov.l	r1,@(LAST_C,r8)
	bsr	slot
	nop
	tst	r0,r0
	bt	9b
	mov	r0,r3
	mov.l	@(LOST,r8),r1
	tst	r1,r1
	bt	1f
	mov	#0,r1
	mov.l	r1,@(LOST,r8)
	mov	#-128,r1
	extu.b	r1,r1
	shll8	r1
	or	r1,r13
1:	mov	r13,r1
	shll8	r1
	add	#1,r1
	mov.l	r1,@r3
	mov.l	r10,@(4,r3)
	mov.l	r4,@(8,r3)
	mov.l	r5,@(12,r3)
	mov.w	o_bpm,r0
	mov.l	@(r0,r9),r1
	mov.l	r1,@(16,r3)
	add	#-4,r0
	mov.l	@(r0,r9),r1
	mov.l	r1,@(20,r3)
	mov.l	r6,@(24,r3)
	bsr	commit
	mov.l	r7,@(28,r3)
	bra	9b
	nop

c_record:	.word	0x124
o_flags:	.word	0x89
o_bpm:		.word	0x90
o_position:	.word	0x3BC		! in the DJcont record
o_mt:		.word	0x1621		! the reverse byte is before it
o_speed:	.word	0x1624
o_loop_in:	.word	0x568
o_loop_out:	.word	0xA30
	.p2align 2
p_device2:	.long	0x0AB84CFA
p_records:	.long	0x0A371D3C
p_djcont:	.long	0x099470CC
c_nogap:	.long	0x00FF3FFF

unload:
	sts.l	pr,@-r15
	mov	#0,r1
	mov.l	r1,@(LOADED,r12)
	bsr	slot
	nop
	tst	r0,r0
	bt	1f
	mov	#2,r1
	mov.l	r1,@r0
	bsr	commit
	mov.l	r10,@(4,r0)
1:	lds.l	@r15+,pr
	rts
	nop

load:
	sts.l	pr,@-r15
	mov	#1,r1
	mov.l	r1,@(LOADED,r12)
	mov.l	@(0x28,r9),r1
	mov.l	r1,@(SOURCE,r12)
	mov.l	@(0x2C,r9),r1
	mov.l	r1,@(TRACK,r12)
	bsr	slot
	nop
	tst	r0,r0
	bt	9f
	mov.l	@(SOURCE,r12),r1
	shll8	r1
	add	#2,r1
	mov.l	r1,@r0
	mov.l	r10,@(4,r0)
	mov.l	@(TRACK,r12),r1
	mov.l	r1,@(8,r0)
	mov.l	p_length,r1
	mov.l	@r1,r1
	bsr	commit
	mov.l	r1,@(12,r0)

	mov.l	p_path_keys,r4		! the path, by the track's id
	mov.l	p_paths,r5
	mov.l	@(TRACK,r12),r1
	mov.w	c_paths,r2
	mov.w	c_path,r3
1:	mov.l	@(4,r4),r0
	cmp/eq	r1,r0
	bf	2f
	mov.w	@r5,r0
	tst	r0,r0
	bf	3f
2:	add	#0x1C,r4
	dt	r2
	bf/s	1b
	add	r3,r5
	bra	4f
	nop
3:	mov	#0,r4
	mov.w	c_chars,r6
	bsr	text
	nop
4:	mov.l	p_title,r5
	mov	#1,r4
	bsr	text
	mov	#64,r6
	mov.l	p_title,r5
	mov.w	c_artist,r0
	add	r0,r5
	mov	#2,r4
	bsr	text
	mov	#64,r6
9:	lds.l	@r15+,pr
	rts
	nop

! What the other players let the link know: a beat, from the array the firmware
! keeps of everyone's beat in the bar as the packets come in, and the play
! state and beat number of their status.
others:
	sts.l	pr,@-r15
	mov	r12,r11
	add	#HEARD,r11
	mov.l	p_beats,r13
	mov.l	p_records3,r9
	mov	#1,r7			! the player
1:	mov.w	c_record3,r0
	add	r0,r9
	mov.l	p_device3,r1
	mov.b	@r1,r1
	cmp/eq	r1,r7
	bt	8f
	mov	r7,r0
	mov.b	@(r0,r13),r5
	extu.b	r5,r5
	mov.l	@r11,r0
	cmp/eq	r0,r5
	bt	2f
	mov.l	r5,@r11
	tst	r5,r5
	bt	2f
	bsr	heard
	mov	#1,r4
2:	mov	#0x78,r0
	mov.b	@(r0,r9),r5
	extu.b	r5,r5
	mov.w	o_beat,r0
	mov.l	@(r0,r9),r6
	mov.l	@(4,r11),r0
	mov.l	@(8,r11),r1
	cmp/eq	r0,r6
	bf	3f
	cmp/eq	r1,r5
	bt	8f
3:	mov.l	r6,@(4,r11)
	mov.l	r5,@(8,r11)
	bsr	heard
	mov	#2,r4
	tst	r0,r0
	bt	8f
	mov.l	r6,@(8,r0)
	mov.l	@(0x28,r9),r1
	mov.l	r1,@(12,r0)
	mov.l	@(0x2C,r9),r1
	mov.l	r1,@(16,r0)
8:	add	#1,r7
	mov	#5,r0
	cmp/eq	r0,r7
	bf/s	1b
	add	#12,r11
	lds.l	@r15+,pr
	rts
	nop

! r0 = the record of something heard: r4 what, r5 its byte, r7 the player.
heard:
	sts.l	pr,@-r15
	bsr	slot
	nop
	tst	r0,r0
	bt	1f
	mov	r5,r1
	shll8	r1
	or	r4,r1
	shll8	r1
	or	r7,r1
	shll8	r1
	add	#5,r1
	mov.l	r1,@r0
	bsr	commit			! nothing reads it before the hook is done
	mov.l	r10,@(4,r0)
1:	lds.l	@r15+,pr
	rts
	nop

c_record3:	.word	0x124
o_beat:		.word	0xA0
	.p2align 2
p_beats:	.long	0x0A35F7C0
p_records3:	.long	0x0A371D3C
p_device3:	.long	0x0AB84CFA

! The UTF-16 string at r5, r6 characters at most, as records of kind r4.
text:
	sts.l	pr,@-r15
	mov	#0,r7			! the piece
1:	mov.w	@r5,r0
	tst	r0,r0
	bt	9f
	bsr	slot
	nop
	tst	r0,r0
	bt	9f
	mov	r0,r3
	mov	#3,r0
	mov.b	r0,@r3
	mov	r4,r0
	mov.b	r0,@(1,r3)
	mov	r7,r0
	mov.b	r0,@(2,r3)
	mov	r3,r2
	add	#4,r2
	mov	#0,r1
2:	mov.w	@r5,r0
	tst	r0,r0
	bt	3f
	mov.w	r0,@r2
	add	#2,r2
	add	#2,r5
	add	#1,r1
	dt	r6
	bt	3f
	mov	r1,r0
	cmp/eq	#14,r0
	bf	2b
3:	mov	r1,r0
	mov.b	r0,@(3,r3)
	bsr	commit
	add	#1,r7
	tst	r6,r6
	bf	1b
9:	lds.l	@r15+,pr
	rts
	nop

c_paths:	.word	0x300
c_path:		.word	0x208
c_chars:	.word	260
c_artist:	.word	0x200
	.p2align 2
p_length:	.long	0x0B5125E8
p_path_keys:	.long	0x0BFB7BCC
p_paths:	.long	0x0BF8F1CC
p_title:	.long	0x0994DE40

! The task. Twice a second it looks whether there is something to do; a
! recording is written every 5 s and at its end.
	.p2align 2
writer:
	bsr	variables
	nop
	mov	r8,r12
	add	#MORE,r12
idle:	mov.w	c_500,r4
	mov.l	p_dly_tsk,r3
	firmware r3
	bsr	sign
	nop
	mov.l	@(PHASE,r8),r0
	tst	r0,r0
	bt	idle
	mov	#2,r11			! why, if it goes wrong: no room
	mov.l	@(DEAD,r8),r1
	tst	r1,r1
	bf	3f
	mov.l	@(FILE,r8),r1
	tst	r1,r1
	bf	1f
	bsr	space
	mov	#1,r5
	tst	r0,r0
	bt	3f
	bsr	open
	mov	#4,r11
	tst	r0,r0
	bt	3f
	bra	write			! the head is on the stick at once
	mov.l	r0,@(FILE,r8)
3:	bra	failed
	nop
1:	cmp/eq	#2,r0
	bt	write
	mov.l	@(COUNT,r12),r1
	add	#1,r1
	mov.l	r1,@(COUNT,r12)
	mov	#10,r2
	cmp/hs	r2,r1
	bf	idle

write:	mov	#0,r1
	mov.l	r1,@(COUNT,r12)
	mov.l	@(PHASE,r8),r14		! a stop from here on is for the next round
	mov	r14,r0
	cmp/eq	#2,r0
	mov.l	@(HEAD,r8),r6
	bf	1f
	mov	#ENDPOS,r0
	mov.l	@(r0,r12),r6
1:	mov	r8,r5
	add	#RING,r5
	mov.w	c_mask,r7
	bsr	pour
	mov	#2,r11
	tst	r0,r0
	bt	3b
	mov.w	c_peers,r3		! up to where the others' are on the stick then
	add	r8,r3
	mov	#4,r4
2:	mov.l	@(WANT,r3),r1
	mov.l	r1,@(SAVING,r3)
	dt	r4
	bf/s	2b
	add	#PEER,r3
	mov	r12,r5
	add	#RING2,r5
	mov	#HEAD2,r0
	mov.l	@(r0,r12),r6
	mov.w	c_mask2,r7
	bsr	pour
	nop
	tst	r0,r0
	bt	failed
	mov.l	@(FILE,r8),r4
	mov.l	p_fflush,r3
	firmware r3
	tst	r0,r0
	bf/s	failed
	mov	#4,r11
	mov.w	c_peers,r3
	add	r8,r3
	mov	#4,r4
2:	mov.l	@(SAVING,r3),r1
	mov.l	r1,@(SAVED,r3)
	dt	r4
	bf/s	2b
	add	#PEER,r3
	mov	r14,r0
	cmp/eq	#2,r0
	bt	5f
	bsr	space
	mov	#0,r5
	tst	r0,r0
	bf	idle_
	bra	failed
	mov	#2,r11
5:	mov.w	c_net_task,r0		! the others' last records, for 2.5 s at most
	mov.l	@(r0,r8),r1
	cmp/pl	r1
	bf	4f
	mov	#DRAINED,r0
	mov.l	@(r0,r12),r1
	tst	r1,r1
	bf	3f
	mov	#STOP_T,r0
	mov.l	@(r0,r12),r1
	mov.l	p_tick3,r2
	mov.l	@r2,r2
	sub	r1,r2
	mov.w	c_2500,r1
	cmp/hs	r1,r2
	bf	idle_
	bra	4f
	nop
3:	mov	#HEAD2,r0		! what came while it was written
	mov.l	@(r0,r12),r1
	mov	#TAIL2,r0
	mov.l	@(r0,r12),r2
	cmp/eq	r1,r2
	bf	idle_
4:	bsr	close
	nop
	bra	done
	nop

failed:	mov.l	@(FILE,r8),r0
	tst	r0,r0
	bt	1f
	mov.l	@(DEAD,r8),r0
	tst	r0,r0
	bf	2f
	mov.l	@(DRIVE,r8),r1
	mov.l	@(4,r1),r0
	extu.w	r0,r0
	cmp/eq	#3,r0
	bf	2f
	bsr	close
	nop
	bra	3f
	nop
1:	mov.l	@(DEAD,r8),r0
	tst	r0,r0
	bt	3f
2:	mov	#3,r11
3:	mov	#REASON,r0
	mov.l	r11,@(r0,r12)
	mov.l	p_tick3,r1
	mov.l	@r1,r1
	mov	#STOP_T,r0
	mov.l	r1,@(r0,r12)
done:	mov	#0,r0
	mov.l	r0,@(FILE,r8)
	mov.l	r0,@(PHASE,r8)
idle_:	bra	idle
	nop

c_500:	.word	500
c_mask:	.word	RECORDS - 1
c_mask2:	.word	RECORDS2 - 1
c_2500:	.word	2500
c_peers:	.word	NET + PEERS
c_net_task:	.word	NET + NET_TASK

! r0 = 1 if the drive has room to record on, else 0; r5 = 1 for a start, which
! takes twice the room that going on does.
!
! The player looks for a free cluster by reading the FAT on from the last one it
! took, with the drive locked to everyone: the track's own reads wait. On a full
! FAT32 stick that goes through all of a FAT of megabytes, and the screen and a
! jump in the track stand still for it. So a start takes one free cluster in 128,
! which is one for each sector of the FAT, and a recording ends at one in 256.
! A FAT12 or FAT16 is 128 KB at most, and the player keeps no count for them:
! there the recording goes on until a write fails.
!
! Only reads. The player's drives are a list: the next one @0, sectors in a FAT
! @12, the kind of FAT @16, the letter @17, free clusters @56 (from the stick
! itself when it goes in, then kept up), bytes in a sector @104. No such drive,
! or a count that is unknown or more than the FAT holds, is no room.
space:
	mov.l	p_volumes,r1
	mov.l	@(LETTER,r8),r2
1:	mov.l	@r1,r1
	tst	r1,r1
	bt	8f
	mov	#17,r0
	mov.b	@(r0,r1),r0
	cmp/eq	r2,r0
	bf	1b
	mov	#16,r0
	mov.b	@(r0,r1),r0
	cmp/eq	#32,r0
	bf	7f
	mov.l	@(12,r1),r2
	mov	#104,r0
	mov.l	@(r0,r1),r3
	mul.l	r2,r3
	sts	macl,r3
	shlr2	r3			! the clusters its FAT has room for
	mov.l	@(56,r1),r2
	cmp/hi	r3,r2
	bt	8f
	shlr8	r3
	shld	r5,r3
	cmp/hs	r3,r2
	bf	8f
	bra	ahead
	nop
7:	rts
	mov	#1,r0
8:	rts
	mov	#0,r0
	.p2align 2
p_volumes:	.long	0x099FDD34

! The count comes from the stick, and another computer can have left a wrong one
! there. So the FAT itself is looked at too, from the cluster the player tries
! next (@40): NEAR free ones have to be in the next LOOK sectors, or r0 = 0. A
! start always looks, going on only when the player has taken a cluster since.
!
! The sectors are read one at a time with the player's own call, which has the
! drive for that one read only, and a millisecond is left between two; after
! LOOK_MS it is no room. Nothing is written, and the player's own copies of
! the FAT are not used: one it has not written yet only shows a cluster or two
! free that are not.
!
! r1 = the drive: clusters begin @20 sectors less the reserved ones @6 and the
! FATs, @8 of them; sectors in a cluster @4.
	.equ	NEAR, 64
	.equ	LOOK, 256
	.equ	LOOK_MS, 3000
ahead:
	mov	#104,r0			! only the count for a stick with larger sectors:
	mov.l	@(r0,r1),r0		! there is room for 512 bytes here
	shlr8	r0
	cmp/eq	#2,r0
	bf	2f
	mov.l	@(40,r1),r2
	tst	r5,r5
	bf	1f
	mov.l	last_look,r0
	cmp/eq	r2,r0
	bf	1f
2:	rts
	mov	#1,r0
1:	sts.l	pr,@-r15
	mov.l	r9,@-r15
	mov.l	r10,@-r15
	mov.l	r11,@-r15
	mov.l	r12,@-r15
	mov.l	r13,@-r15
	mov.l	r14,@-r15
	mov.l	r2,@-r15		! @4 then: where it began
	mov	r1,r14
	mov	r2,r13			! the cluster looked at
	mov.w	@(8,r14),r0
	extu.w	r0,r3
	mov.l	@(12,r14),r0
	mul.l	r0,r3
	mov.w	@(6,r14),r0
	extu.w	r0,r3
	sts	macl,r0
	add	r0,r3
	mov.l	@(20,r14),r11
	sub	r3,r11
	mov.w	@(4,r14),r0
	extu.w	r0,r0
	tst	r0,r0
	bt	no
2:	cmp/eq	#1,r0
	bt	3f
	shlr	r0
	bra	2b
	shlr	r11
3:	add	#2,r11			! the first one that is not there any more
	mov	#NEAR,r10
	mov.w	c_look,r9
	mov.l	p_tick4,r1
	mov.l	@r1,r1
	mov.l	r1,@-r15		! @r15: when
	mov	#2,r0
	cmp/hs	r0,r13
	bf	4f
	cmp/hs	r11,r13
	bf	sector
4:	mov	#2,r13

sector:	mov.l	@(DEAD,r8),r0
	tst	r0,r0
	bf	late
	mov.l	p_tick4,r1
	mov.l	@r1,r1
	mov.l	@r15,r0
	sub	r0,r1
	mov.w	c_look_ms,r0
	cmp/hs	r0,r1
	bt	late
	mov.l	@(RING,r8),r12
	mov.l	c_buffer,r0
	add	r0,r12
	mov	r14,r4
	mov	r13,r5
	shlr2	r5
	shlr2	r5
	shlr2	r5
	shlr	r5
	mov.w	@(6,r14),r0
	extu.w	r0,r0
	add	r0,r5
	mov	r12,r6
	mov	#1,r7
	mov.l	p_read,r3
	firmware r3
	tst	r0,r0
	bf	late
	mov	r13,r0
	and	#127,r0
	shll2	r0
	add	r0,r12
5:	mov.l	@r12+,r0
	shll2	r0			! the top 4 bits are not the cluster's
	shll2	r0
	tst	r0,r0
	bf	6f
	dt	r10
	bt	near
6:	add	#1,r13
	cmp/hs	r11,r13
	bf	7f
	bra	8f
	mov	#2,r13			! on from the front, as the player does
7:	mov	r13,r0
	tst	#127,r0
	bf	5b
8:	dt	r9
	bt	late
	mov	#1,r4
	mov.l	p_dly_tsk4,r3
	firmware r3
	bra	sector
	nop

near:	add	#4,r15
	mov.l	@r15,r1
	mova	last_look,r0
	mov.l	r1,@r0
	bra	9f
	mov	#1,r0
late:	add	#4,r15
no:	mov	#0,r0
9:	add	#4,r15
	mov.l	@r15+,r14
	mov.l	@r15+,r13
	mov.l	@r15+,r12
	mov.l	@r15+,r11
	mov.l	@r15+,r10
	mov.l	@r15+,r9
	lds.l	@r15+,pr
	rts
	nop

c_look:		.word	LOOK
c_look_ms:	.word	LOOK_MS
	.p2align 2
last_look:		.long	0		! the cluster the last good look began at
c_buffer:	.long	(RECORDS + RECORDS2) * 32 + STACK
p_tick4:	.long	0x0B0C5258
p_dly_tsk4:	.long	0x08518FD4
p_read:		.long	0x083614DA

! Writes what the ring at r5 (its address, head and tail) holds up to record
! r6; r7 = the ring's records less 1. r0 = 0 if that failed.
pour:
	sts.l	pr,@-r15
	mov.l	r13,@-r15
	mov.l	r14,@-r15
	mov.l	r11,@-r15
	mov	r5,r13
	mov	r6,r11
	mov	r7,r14
1:	mov.l	@(DEAD,r8),r0
	tst	r0,r0
	bf	8f
	mov.l	@(8,r13),r2
	mov	r11,r3
	sub	r2,r3			! records waiting
	cmp/pl	r3
	bf	7f
	mov	r14,r1
	and	r1,r2
	add	#1,r1
	sub	r2,r1			! up to the ring's end
	cmp/hi	r1,r3
	bf	2f
	mov	r1,r3
2:	mov	#64,r1
	cmp/hi	r1,r3
	bf	2f
	mov	r1,r3
2:	mov	r3,r10
	mov	#5,r1
	shld	r1,r3
	shld	r1,r2
	mov	r3,r9			! bytes
	mov.l	@r13,r4
	add	r2,r4
	mov	#1,r5
	mov	r9,r6
	mov.l	@(FILE,r8),r7
	mova	context,r0
	mov	r0,r1
	add	#-4,r15
	mov.l	p_fwrite,r3
	bsr	call5
	mov.l	r1,@r15
	add	#4,r15
	cmp/eq	r0,r9
	bf	8f
	mov.l	@(8,r13),r1
	add	r10,r1
	bra	1b
	mov.l	r1,@(8,r13)
7:	bra	9f
	mov	#1,r0
8:	mov	#0,r0
9:	mov.l	@r15+,r11
	mov.l	@r15+,r14
	mov.l	@r15+,r13
	lds.l	@r15+,pr
	rts
	nop

! While a file is being written the DISC EJECT lamp blinks: the firmware has a
! word for it, 0 dark, 1 lit, 2 and 3 blinking, which every panel frame's lamp
! refresh follows. What the firmware wants meanwhile is put back at the end.
sign:
	mov.l	p_eject,r1
	mov.l	@r1,r2			! what the lamp does now
	mova	wanted,r0
	mov	r0,r3
	mov.l	@(PHASE,r8),r0
	cmp/eq	#1,r0
	bf	2f
	mov.l	@(FILE,r8),r0
	tst	r0,r0
	bt	2f
	mov	#2,r5
	cmp/hs	r5,r2
	bt	1f			! it blinks
	add	#1,r2
	mov.l	r2,@r3
	mov.l	r5,@r1
1:	rts
	nop
2:	mov.l	@r3,r0
	tst	r0,r0
	bt	1b
	mov	#2,r5
	cmp/hs	r5,r2
	bt	3f
	mov	#0,r0			! put back, or the firmware has set it since
	rts
	mov.l	r0,@r3
3:	add	#-1,r0
	rts
	mov.l	r0,@r1
	.p2align 2
p_eject:	.long	0x0B54C37C
wanted:	.long	0			! 1 more than the word was, 0 when it is not ours

! fwrite's fifth argument has to be at @r15 of the call, which the macro's own
! word would be in the way of.
call5:
	sts.l	pr,@-r15
	mov.l	r14,@-r15
	mov.l	@(8,r15),r0
	sts	fpscr,r14
	mov.l	c_fpscr,r1
	and	r14,r1
	mov.l	r0,@-r15
	jsr	@r3
	lds	r1,fpscr
	add	#4,r15
	lds	r14,fpscr
	mov.l	@r15+,r14
	lds.l	@r15+,pr
	rts
	nop

close:
	sts.l	pr,@-r15
	mov.l	@(FILE,r8),r4
	mova	context,r0
	mov	r0,r5
	mov.l	p_fclose,r3
	firmware r3
	lds.l	@r15+,pr
	rts
	nop

	.p2align 2
p_tick3:	.long	0x0B0C5258
p_dly_tsk:	.long	0x08518FD4
p_fwrite:	.long	0x08502862
p_fflush:	.long	0x085023CE
p_fclose:	.long	0x08502224
c_fpscr:	.long	0xFFE7FFFF
context:				! priority 9, a call gives up after 7 s
	.byte	9,0,0,0
	.long	7000
	.long	0,0,0

! r0 = the new file, CDJ-SET/NNNN.SET with the first number that is free, or 0.
open:
	sts.l	pr,@-r15
	mov.l	@(LETTER,r8),r1
	mova	folder,r0
	mov.w	r1,@r0
	mov	r0,r4
	mova	path,r0
	mov.w	r1,@r0
	mov	r0,r9
	mov	#0x30,r0
	mov	#4,r2
	mov	r9,r1
	add	#22,r1			! the digits
1:	mov.w	r0,@r1
	dt	r2
	bf/s	1b
	add	#2,r1
	mov	#0,r5
	mova	context2,r0
	mov	r0,r13
	mov	r0,r6
	mov.l	p_mkdir,r3
	firmware r3			! also fails when it is there

next:	mov.l	@(DEAD,r8),r0
	tst	r0,r0
	bf	none
	mov	r9,r1			! the next number
	add	#28,r1
	mov	#4,r2
1:	mov.w	@r1,r0
	add	#1,r0
	cmp/eq	#0x3A,r0
	bf/s	2f
	mov.w	r0,@r1
	mov	#0x30,r0
	mov.w	r0,@r1
	dt	r2
	bf/s	1b
	add	#-2,r1
	bra	none			! all of them taken
	nop
2:	mov	r9,r4
	mova	read,r0
	mov	r0,r5
	mov	r13,r6
	mov.l	p_fopen,r3
	firmware r3
	tst	r0,r0
	bt	3f
	mov	r0,r4
	mov	r13,r5
	mov.l	p_fclose2,r3
	firmware r3
	bra	next
	nop
3:	mov	r9,r4
	mova	append,r0
	mov	r0,r5
	mov	r13,r6
	mov.l	p_fopen,r3
	firmware r3
	bra	9f
	nop
none:	mov	#0,r0
9:	lds.l	@r15+,pr
	rts
	nop

	.p2align 2
p_mkdir:	.long	0x08503FDE
p_fopen:	.long	0x08501CB0
p_fclose2:	.long	0x08502224
context2:
	.byte	9,0,0,0
	.long	7000
	.long	0,0,0
read:	.asciz	"r"
	.p2align 2
append:	.asciz	"a"
	.p2align 2
folder:	.short	'B',':','/','C','D','J','-','S','E','T',0
	.p2align 2
path:	.short	'B',':','/','C','D','J','-','S','E','T','/'
	.short	'0','0','0','0','.','S','E','T',0

	.p2align 2
	.include "main_setlink.inc"

	.p2align 2
words:
	.space	STATUS
	.global status
status:
	.ascii	"RECS"
	.long	0
	.byte	0,0,0,3
	.space	244
