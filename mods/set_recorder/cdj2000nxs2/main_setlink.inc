! SPDX-License-Identifier: GPL-2.0-or-later
!
! The other players' part of the set log, included by main_setlog.s: one player
! writes the logs of all that have this mod.
!
! A task of its own reads UDP port 50077, which nothing else on the link has.
! Every player says every 2 s that it is there, and four times a second while
! it writes a log: a call, broadcast, with the number of the record it wants
! next of each player. Who is asked keeps its records in its ring too, stick or
! not, and answers with them. A packet that got lost is asked for again by the
! next call. Little-endian, ticks in ms:
!
!     call, 160 bytes, every player:
!       0 "CDJSETL",0   8 version 1   9 kind 1   10 player
!      11 0 no log yet, 1 writing one, 2 ending it, 3 ended   12 why it ended
!      14 length        16 tick       20 tick of the start, the log's number
!      24 how long it is, ms          28 number of the call
!      32 for each of the players 1-6: the number of its log, the record wanted
!         next (-1: from here on), the one not on the stick yet, how many
!         were lost
!     answer, 48 bytes and up to 40 records, to where the call came from:
!       0-19 as in the call, kind 2    20 the call's tick   24 its number
!      28 number of this log   32 number of the first record   36 of the oldest
!      there is   40 of the next   44 how many
!
! A packet counts only with the right length and from the address the firmware
! has for the player it names. Nothing in it is used as an address.
!
! In the file:
!
!     7 others  player @1, how many of its records follow @2, 1 with some lost
!               before them @3, tick of their arrival @4, that player's own tick
!               when it sent them @8, ms from the call to the answer @12, the
!               number of the first @16, of its log @20, how many were lost @24
!
! The block at `status` is for a display: nothing here reads it but `request`.
! Another mod finds it by the word at 0x081FB4FC, its address from the hook's
! first pass on.
!
!     0 "RECS"   4 counter, odd while it is written
!     8 0 no log yet, 1 writing, 2 ending, 3 ended   9 why: 1 the keys, 2 the
!       stick is full, 3 it is gone, 4 it cannot be written, 5 none that can
!       be, 6 thrown away   10 own player   11 version 3 of this block
!    12 tick of the start   16 of the end   20 records lost
!    24 players 1-6, 12 bytes: 0 not there, 1 there, 2 with the mod, 3 its mod
!       is silent, 4 this one, 5 the mod in another version; @1 1 while its
!       records come in; tick it was heard last @4, its mod @8
!    96 the mixer, 12 bytes
!   108 the next record of this player's own log
!   128 players 1-6 as writers of this player's log, 20 bytes: 0 no, 1 yes, 2
!       ending it, 3 it ended, 4 it is silent; why @1; the start on this
!       player's clock @4, last call @8, record wanted @12, not yet on its
!       stick @16
!   248 `request`: 1 from outside ends the log and marks it as thrown away

	.equ	PORT, 50077
	.equ	CALL, 160
	.equ	ANSWER, 48
	.equ	MANY, 40		! records in an answer
	.equ	PACKET, ANSWER + 32 * MANY
	.equ	NET_STACK, 0x1000

	.equ	NET, MORE + 128		! from r9 on
	.equ	CEP, 0
	.equ	CALL_T, 4
	.equ	CALL_N, 8
	.equ	NET_TASK, 12		! below 0: it could not be made
	.equ	TRY, 16
	.equ	STOP_N, 20		! the first call after the end
	.equ	SHOW_T, 24
	.equ	SENT_S, 28
	.equ	BUFFER, 32
	.equ	FROM, 36		! address, port
	.equ	OWN_LOG, 44
	.equ	SEEN_T, 48		! the start the peers were made ready for
	.equ	PEERS, 64
	.equ	LOG, 0			! of a peer: its log's number
	.equ	WANT, 4
	.equ	SAVED, 8
	.equ	MISSED, 12
	.equ	ANSWER_T, 16
	.equ	HERE_T, 20
	.equ	MOVED_T, 24
	.equ	OTHER, 28		! another version
	.equ	SAVING, 32
	.equ	DONE, 36
	.equ	PEER, 40
	.equ	ASKERS, PEERS + 4 * PEER
	.equ	ASKER, 20
	.equ	STATUS, NET + ASKERS + 4 * ASKER
	.equ	REQUEST, STATUS + 248

! r9 = the words of this part. Clobbers nothing else.
	.macro	net_words
	mov.w	.Lnet\@,r9
	bra	.Lon\@
	add	r8,r9
.Lnet\@:	.word	NET
.Lon\@:
	.endm

! From the hook, on every pass: makes the task once there is a link, and keeps
! the block for the display.
	.p2align 2
link:
	sts.l	pr,@-r15
	net_words
	mov.l	@(NET_TASK,r9),r0
	tst	r0,r0
	bf	1f
	mov.l	l_addresses,r1
	mov.l	@r1,r1
	tst	r1,r1
	bt	1f			! not on a link
	mov	#-1,r0
	mov.l	r0,@(NET_TASK,r9)
	mov.w	l_room,r4
	mov.l	l_malloc,r3
	firmware r3
	tst	r0,r0
	bt	1f
	add	#31,r0
	mov	#-32,r1
	and	r1,r0
	mov.l	r0,@(BUFFER,r9)
	mov.w	l_stack,r2
	add	r0,r2
	mova	net_task,r0
	mov	r0,r5
	mov.l	r2,@(20,r5)
	mova	net,r0
	mov.l	r0,@(8,r5)
	mov	#0,r4
	mov.l	l_acre_tsk,r3
	firmware r3
	cmp/pl	r0
	bf	1f
	mov.l	r0,@(NET_TASK,r9)
1:	mov.l	@(SHOW_T,r9),r1
	mov	r10,r2
	sub	r1,r2
	mov	#100,r1
	cmp/hs	r1,r2
	bf	2f
	mov.l	r10,@(SHOW_T,r9)
	bsr	show
	nop
2:	lds.l	@r15+,pr
	rts
	nop

l_room:		.word	2 * PACKET + NET_STACK + 32
l_stack:	.word	2 * PACKET
	.p2align 2
l_addresses:	.long	0x0A35F80C
l_malloc:	.long	0x08344A9C
l_acre_tsk:	.long	0x085142D8
net_task:
	.long	2,0,0,7,NET_STACK,0,0

! The task.
	.p2align 2
net:
	bsr	variables
	nop
	mov	r8,r12
	add	#MORE,r12
	net_words
	mov.l	n_tick,r1
	mov.l	@r1,r1
	mov.l	r1,@(OWN_LOG,r9)
net_loop:
	mov.l	n_tick,r1
	mov.l	@r1,r10
	mov.l	@(CEP,r9),r4
	cmp/pl	r4
	bt	2f
	mov.l	@(TRY,r9),r1
	mov	r10,r2
	sub	r1,r2
	mov.w	n_1000,r1
	cmp/hs	r1,r2
	bf	1f
	mov.l	r10,@(TRY,r9)
	mova	ccep,r0
	mov	r0,r4
	mov.l	n_vcre_cep,r3
	firmware r3
	mov.l	r0,@(CEP,r9)
1:	bra	4f
	mov	#100,r4

2:	mov	#50,r1
	mov.l	r1,@-r15
	mov	r9,r5
	add	#FROM,r5
	mov.l	@(BUFFER,r9),r6
	mov.w	n_packet,r7
	mov.l	n_rcv_dat,r3
	bsr	call5
	nop
	add	#4,r15
	mov.l	n_tick,r1
	mov.l	@r1,r2
	cmp/pl	r0
	bt	3f
	cmp/eq	r2,r10			! it did not wait: something is wrong with it
	bf/s	5f
	mov	r2,r10
	mov	#20,r4
4:	mov.l	n_dly_tsk,r3
	firmware r3
	bra	5f
	nop
3:	mov	r2,r10
	bsr	incoming
	nop
5:	bsr	calling
	nop
	bra	net_loop
	nop

n_1000:		.word	1000
n_packet:	.word	PACKET
	.p2align 2
n_tick:		.long	0x0B0C5258
n_vcre_cep:	.long	0x08233A22
n_rcv_dat:	.long	0x0823415E
n_dly_tsk:	.long	0x08518FD4
ccep:	.long	0,0
	.long	PORT
	.long	0

! A packet of r0 bytes in the buffer. r14 = it, r13 = its length, r11 = the
! peer, r7 = its number less 1.
incoming:
	sts.l	pr,@-r15
	mov	r0,r13
	mov.l	@(BUFFER,r9),r14
	mov	#ANSWER,r1
	cmp/ge	r1,r13
	bf	9f
	mov.l	@r14,r1
	mov.l	i_magic,r2
	cmp/eq	r1,r2
	bf	9f
	mov.l	@(4,r14),r1
	mov.l	i_magic2,r2
	cmp/eq	r1,r2
	bf	9f
	mov.w	@(14,r14),r0
	extu.w	r0,r0
	cmp/eq	r0,r13
	bf	9f
	mov.b	@(10,r14),r0
	extu.b	r0,r7
	mov.l	i_device,r1
	mov.b	@r1,r1
	extu.b	r1,r1
	cmp/eq	r1,r7
	bt	9f
	mov.w	i_entry,r2
	mul.l	r7,r2
	add	#-1,r7
	mov	#3,r1
	cmp/hi	r1,r7
	bt	9f
	sts	macl,r0
	mov.l	i_addresses,r1
	mov.l	@(r0,r1),r1
	tst	r1,r1
	bt	9f
	mov.l	@(FROM,r9),r2
	cmp/eq	r1,r2
	bf	9f
	mov	#PEER,r1
	mul.l	r1,r7
	sts	macl,r11
	add	#PEERS,r11
	add	r9,r11
	mov.l	r10,@(HERE_T,r11)
	mov.b	@(8,r14),r0
	mov	#0,r1
	cmp/eq	#1,r0
	bt	1f
	mov	#1,r1
	bra	9f
	mov.l	r1,@(OTHER,r11)
1:	mov.l	r1,@(OTHER,r11)
	mov.b	@(9,r14),r0
	cmp/eq	#1,r0
	bf	2f
	mov.w	i_call,r1
	cmp/eq	r1,r13
	bf	9f
	bsr	asked
	nop
	bra	9f
	nop
2:	cmp/eq	#2,r0
	bf	9f
	bsr	answered
	nop
9:	lds.l	@r15+,pr
	rts
	nop

i_entry:	.word	0x414
i_call:		.word	CALL
	.p2align 2
i_magic:	.ascii	"CDJS"
i_magic2:	.ascii	"ETL\0"
i_device:	.long	0x0AB84CFA
i_addresses:	.long	0x0A35F80C

! A call. While that player writes a log it gets the records it wants.
asked:
	sts.l	pr,@-r15
	mov	#ASKER,r1
	mul.l	r1,r7
	sts	macl,r5
	mov.w	a_askers,r1
	add	r1,r5
	add	r9,r5			! for the display only
	mov.b	@(11,r14),r0
	extu.b	r0,r0
	cmp/eq	#1,r0
	bt	1f
	cmp/eq	#2,r0
	bt	1f
	mov.l	r10,@(8,r5)
	mov.b	@r5,r1
	tst	r1,r1
	bt	8f
	cmp/eq	#3,r0
	bf	7f
	mov.b	r0,@r5
	mov.b	@(12,r14),r0
	bra	8f
	mov.b	r0,@(1,r5)
7:	mov	#0,r1
	mov.l	r1,@r5
8:	lds.l	@r15+,pr
	rts
	nop

1:	mov.l	r10,@(8,r5)
	mov.l	r0,@r5
	mov.l	@(24,r14),r2
	mov	r10,r1
	sub	r2,r1
	mov.l	r1,@(4,r5)
	mov.l	a_device,r1
	mov.b	@r1,r1
	extu.b	r1,r1
	add	#-1,r1
	mov	#3,r2
	cmp/hi	r2,r1
	bt	8b
	shll2	r1
	shll2	r1
	add	#32,r1
	mov	r14,r6
	add	r1,r6			! what it wants of this one
	mov.l	@(4,r6),r3
	mov.l	r3,@(12,r5)
	mov.l	@(8,r6),r1
	mov.l	r1,@(16,r5)
	mov	#FOLLOW_T,r0
	mov.l	r10,@(r0,r12)
	mov.l	@(RING,r8),r1
	tst	r1,r1
	bt	8b			! the hook gets one

	mov.l	@r6,r1
	mov.l	@(OWN_LOG,r9),r2
	cmp/eq	r1,r2
	bf	3f
	mov	r3,r0
	cmp/eq	#-1,r0
	bf	4f
3:	mov	#RESTATE,r0		! it needs a head: one just made will do
	mov.l	@(r0,r12),r1
	tst	r1,r1
	bf	8b
	mov	#HEAD_T,r0
	mov.l	@(r0,r12),r1
	tst	r1,r1
	bt	5f
	mov	r10,r2
	sub	r1,r2
	mov.w	a_1000,r1
	cmp/hs	r1,r2
	bt	5f
	mov	#HEADPOS,r0
	bra	6f
	mov.l	@(r0,r12),r3
5:	mov	#RESTATE,r0
	mov	#1,r1
	bra	8b
	mov.l	r1,@(r0,r12)

4:	mov.l	@(HEAD,r8),r1
	mov	r1,r2
	sub	r3,r2
	mov.w	a_held,r0
	cmp/hi	r0,r2
	bf	6f
	bsr	oldest
	nop
	mov	r0,r3
6:	mov	#4,r4			! packets
1:	mov.l	r4,@-r15
	bsr	answer
	nop
	mov.l	@r15+,r4
	tst	r0,r0
	bt	2f
	dt	r4
	bf	1b
2:	lds.l	@r15+,pr
	rts
	nop

! r0 = the oldest record the ring is sure to have. Clobbers r1.
oldest:
	mov.l	@(HEAD,r8),r0
	mov.w	a_held,r1
	cmp/hs	r1,r0
	bf	1f
	rts
	sub	r1,r0
1:	rts
	mov	#0,r0

a_askers:	.word	ASKERS
a_1000:		.word	1000
a_held:		.word	RECORDS - 64
	.p2align 2
a_device:	.long	0x0AB84CFA

! The records from number r3 on, as many as go in a packet. r3 = the next
! one, r0 = 0 when that was all or it failed. r14 = the call.
answer:
	sts.l	pr,@-r15
	mov.l	r11,@-r15
	mov.l	r13,@-r15
	mov.l	@(BUFFER,r9),r11
	mov.w	w_packet,r1
	add	r1,r11
	mov.l	@(HEAD,r8),r13
	mov.l	r13,@(40,r11)
	sub	r3,r13
	mov	#MANY,r1
	cmp/hi	r1,r13
	bf	1f
	mov	r1,r13			! how many
1:	mov	#2,r5
	bsr	header
	mov	#0,r6
	mov.l	@(16,r14),r1
	mov.l	r1,@(20,r11)
	mov.l	@(28,r14),r1
	mov.l	r1,@(24,r11)
	mov.l	@(OWN_LOG,r9),r1
	mov.l	r1,@(28,r11)
	mov.l	r3,@(32,r11)
	bsr	oldest
	nop
	mov.l	r0,@(36,r11)
	mov.l	r13,@(44,r11)
	mov	r13,r0
	shll2	r0
	shll2	r0
	shll	r0
	add	#ANSWER,r0
	mov.w	r0,@(14,r11)
	mov	r0,r7			! its length

	mov	r11,r5
	add	#ANSWER,r5
	mov	r3,r6
	tst	r13,r13
	bt	4f
	mov	r13,r4
2:	mov.w	w_mask,r1
	and	r6,r1
	shll2	r1
	shll2	r1
	shll	r1
	mov.l	@(RING,r8),r0
	add	r0,r1
	mov	#8,r2
3:	mov.l	@r1+,r0
	mov.l	r0,@r5
	dt	r2
	bf/s	3b
	add	#4,r5
	dt	r4
	bf/s	2b
	add	#1,r6
4:	mov.l	@(HEAD,r8),r1		! were they still there?
	sub	r3,r1
	mov.w	w_mask,r2
	cmp/hi	r2,r1
	bt	7f
	mov.l	r6,@-r15

	mov	#100,r1
	mov.l	r1,@-r15
	mova	back,r0
	mov	r0,r5
	mov.l	@(FROM,r9),r1
	mov.l	r1,@r5
	mov.l	@(CEP,r9),r4
	mov	r11,r6
	mov.l	w_snd_dat,r3
	bsr	call5
	nop
	add	#4,r15
	mov.l	@r15+,r3
	cmp/pl	r0
	bf	7f
	mov	r13,r0
	cmp/eq	#MANY,r0
	bf	7f
	bra	8f
	mov	#1,r0
7:	mov	#0,r0
8:	mov.l	@r15+,r13
	mov.l	@r15+,r11
	lds.l	@r15+,pr
	rts
	nop

! The start of the packet at r11: kind r5, bytes 11 and 12 in r6. Clobbers
! r0-r2.
header:
	mov.l	w_magic,r1
	mov.l	r1,@r11
	mov.l	w_magic2,r1
	mov.l	r1,@(4,r11)
	mov.l	w_device,r1
	mov.b	@r1,r0
	mov.b	r0,@(10,r11)
	mov	#1,r0
	mov.b	r0,@(8,r11)
	mov	r5,r0
	mov.b	r0,@(9,r11)
	mov	r6,r0
	mov.b	r0,@(11,r11)
	shlr8	r0
	mov.b	r0,@(12,r11)
	mov	#0,r0
	mov.b	r0,@(13,r11)
	rts
	mov.l	r10,@(16,r11)

w_packet:	.word	PACKET
w_mask:		.word	RECORDS - 1
	.p2align 2
w_magic:	.ascii	"CDJS"
w_magic2:	.ascii	"ETL\0"
w_device:	.long	0x0AB84CFA
w_snd_dat:	.long	0x08233CF6
back:	.long	0,PORT

! An answer: its records go to the second ring if they follow on the last.
answered:
	sts.l	pr,@-r15
	mov.l	@(PHASE,r8),r0
	tst	r0,r0
	bt	9f
	mov	#START_T,r0
	mov.l	@(r0,r12),r1
	mov.l	@(SEEN_T,r9),r2
	cmp/eq	r1,r2
	bf	9f
	mov.l	@(44,r14),r3
	extu.w	r3,r3			! how many
	mov	#MANY,r1
	cmp/hi	r1,r3
	bt	9f
	mov	r3,r1
	shll2	r1
	shll2	r1
	shll	r1
	add	#ANSWER,r1
	cmp/eq	r1,r13
	bf	9f
	mov.l	@(CALL_N,r9),r1
	mov.l	@(24,r14),r2
	sub	r2,r1
	mov	#1,r2
	cmp/hi	r2,r1
	bt	9f			! to an older call
	mov.l	r10,@(ANSWER_T,r11)
	mov.l	@(32,r14),r4		! the first
	mov.l	@(28,r14),r1
	mov.l	@(LOG,r11),r2
	cmp/eq	r1,r2
	bf	1f
	mov.l	@(WANT,r11),r0
	cmp/eq	#-1,r0
	bf	2f
1:	mov.l	r1,@(LOG,r11)
	mov.l	r4,@(WANT,r11)
	mov	r4,r0
2:	mov	r4,r5
	sub	r0,r5			! lost
	tst	r5,r5
	bt	3f
	cmp/pl	r5
	bf	9f			! it is here already
	mov.l	@(36,r14),r1
	cmp/eq	r1,r4
	bf	9f			! asked for again
3:	tst	r3,r3
	bt	7f
	bsr	room2
	nop
	cmp/gt	r3,r0
	bf	9f			! no room: asked for again

	mov	#HEAD2,r0
	mov.l	@(r0,r12),r6
	bsr	place
	nop
	mov	r3,r1
	shll8	r1
	tst	r5,r5
	bt	4f
	mov	#1,r0			! r2 is where it goes
	shll16	r0
	or	r0,r1
4:	or	r7,r1
	add	#1,r1
	shll8	r1
	add	#7,r1
	mov.l	r1,@r2
	mov.l	r10,@(4,r2)
	mov.l	@(16,r14),r1
	mov.l	r1,@(8,r2)
	mov.l	@(20,r14),r1
	mov	r10,r0
	sub	r1,r0
	mov.l	r0,@(12,r2)
	mov.l	r4,@(16,r2)
	mov.l	@(28,r14),r1
	mov.l	r1,@(20,r2)
	mov.l	r5,@(24,r2)
	mov	#0,r1
	mov.l	r1,@(28,r2)
	mov.l	@(MISSED,r11),r1
	add	r5,r1
	mov.l	r1,@(MISSED,r11)
	mov	r14,r5
	add	#ANSWER,r5
	mov	r3,r13
5:	bsr	place
	add	#1,r6
	mov	#8,r1
6:	mov.l	@r5+,r0
	mov.l	r0,@r2
	dt	r1
	bf/s	6b
	add	#4,r2
	dt	r13
	bf	5b
	add	#1,r6
	mov	#HEAD2,r0
	mov.l	r6,@(r0,r12)
	mov.l	r10,@(MOVED_T,r11)
	add	r3,r4
	mov.l	r4,@(WANT,r11)
	bra	8f
	nop
7:	mov.l	@(WANT,r11),r4
8:	mov.l	@(PHASE,r8),r0		! has it all of before the end?
	cmp/eq	#2,r0
	bf	9f
	mov.l	@(STOP_N,r9),r1
	tst	r1,r1
	bt	9f
	mov.l	@(24,r14),r2
	cmp/ge	r1,r2
	bf	9f
	mov.l	@(40,r14),r1
	cmp/eq	r1,r4
	bf	9f
	mov	#1,r1
	mov.l	r1,@(DONE,r11)
9:	lds.l	@r15+,pr
	rts
	nop

! r2 = where record r6 of the second ring is. Clobbers r0. The delay slot of
! its call may count r6 up first.
place:
	mov	r6,r2
	mov.w	m_mask2,r0
	and	r0,r2
	shll2	r2
	shll2	r2
	shll	r2
	mov	#RING2,r0
	mov.l	@(r0,r12),r0
	rts
	add	r0,r2

! r0 = the free records of the second ring. Clobbers r1, r2.
room2:
	mov	#HEAD2,r0
	mov.l	@(r0,r12),r1
	mov	#TAIL2,r0
	mov.l	@(r0,r12),r2
	sub	r2,r1
	mov.w	m_records2,r0
	rts
	sub	r1,r0

m_mask2:	.word	RECORDS2 - 1
m_records2:	.word	RECORDS2

! Sends a call when it is time for one.
	.p2align 2
calling:
	sts.l	pr,@-r15
	mov	#START_T,r0
	mov.l	@(r0,r12),r1
	mov.l	@(SEEN_T,r9),r2
	cmp/eq	r1,r2
	bt	2f
	mov.l	r1,@(SEEN_T,r9)		! a new log: from here on
	mov	#HEAD2,r0
	mov.l	@(r0,r12),r2
	mov	#TAIL2,r0
	mov.l	r2,@(r0,r12)
	mov	r9,r3
	add	#PEERS,r3
	mov	#4,r4
	mov	#0,r1
	mov	#-1,r2
1:	mov.l	r2,@(WANT,r3)
	mov.l	r1,@(SAVED,r3)
	mov.l	r1,@(MISSED,r3)
	mov.l	r1,@(ANSWER_T,r3)
	mov.l	r1,@(MOVED_T,r3)
	dt	r4
	bf/s	1b
	add	#PEER,r3

2:	mov.l	@(PHASE,r8),r0
	cmp/eq	#2,r0
	bf	6f
	mov.l	@(STOP_N,r9),r1
	mov	r9,r3
	add	#PEERS,r3
	mov	#4,r4
	tst	r1,r1
	bf	4f
	mov.l	@(CALL_N,r9),r1
	add	#1,r1
	mov.l	r1,@(STOP_N,r9)
	mov	#0,r1
3:	mov.l	r1,@(DONE,r3)
	dt	r4
	bf/s	3b
	add	#PEER,r3
	bra	7f
	nop
4:	mov.l	@(ANSWER_T,r3),r1	! who answers, answered to the end
	tst	r1,r1
	bt	5f
	mov	r10,r2
	sub	r1,r2
	mov.w	c_3000,r1
	cmp/hs	r1,r2
	bt	5f
	mov.l	@(DONE,r3),r1
	tst	r1,r1
	bt	7f
5:	dt	r4
	bf/s	4b
	add	#PEER,r3
	mov	#DRAINED,r0
	mov	#1,r1
	bra	7f
	mov.l	r1,@(r0,r12)
6:	mov	#0,r1
	mov.l	r1,@(STOP_N,r9)
	mov	#DRAINED,r0
	mov.l	r1,@(r0,r12)

7:	bsr	stage
	nop
	mov	r0,r7			! what it says
	mov.w	c_250,r5
	cmp/eq	#0,r0
	bt	1f
	cmp/eq	#3,r0
	bf	2f
	mov	#STOP_T,r0
	mov.l	@(r0,r12),r1
	mov	r10,r2
	sub	r1,r2
	mov.w	c_1000n,r1
	cmp/hs	r1,r2
	bf	2f
1:	mov.w	c_2000,r5
2:	mov.l	@(SENT_S,r9),r1
	cmp/eq	r1,r7
	bf	3f
	mov.l	@(CALL_T,r9),r1
	mov	r10,r2
	sub	r1,r2
	cmp/hs	r5,r2
	bf	9f
3:	mov.l	c_device,r1
	mov.b	@r1,r0
	extu.b	r0,r0
	add	#-1,r0
	mov	#3,r1
	cmp/hi	r1,r0
	bt	9f			! no number yet
	mov.l	r7,@(SENT_S,r9)
	mov.l	r10,@(CALL_T,r9)
	mov.l	@(CALL_N,r9),r1
	add	#1,r1
	mov.l	r1,@(CALL_N,r9)

	mov.l	@(BUFFER,r9),r11
	mov.w	c_packet,r1
	add	r1,r11
	mov	r11,r3
	mov	#CALL / 4,r2
	mov	#0,r1
4:	mov.l	r1,@r3
	dt	r2
	bf/s	4b
	add	#4,r3
	mov	#REASON,r0
	mov.l	@(r0,r12),r6
	shll8	r6
	or	r7,r6
	bsr	header
	mov	#1,r5
	mov.w	c_call,r0
	mov.w	r0,@(14,r11)
	mov	#START_T,r0
	mov.l	@(r0,r12),r2
	mov.l	r2,@(20,r11)
	mov	r7,r0
	tst	r0,r0
	bt	6f
	mov	r10,r1
	cmp/eq	#3,r0
	bf	5f
	mov	#STOP_T,r0
	mov.l	@(r0,r12),r1
5:	sub	r2,r1
	mov.l	r1,@(24,r11)
6:	mov.l	@(CALL_N,r9),r1
	mov.l	r1,@(28,r11)
	mov	r9,r3
	add	#PEERS,r3
	mov	r11,r5
	add	#32,r5
	mov	#4,r4
7:	mov.l	@(LOG,r3),r1
	mov.l	r1,@r5
	mov.l	@(WANT,r3),r1
	mov.l	r1,@(4,r5)
	mov.l	@(SAVED,r3),r1
	mov.l	r1,@(8,r5)
	mov.l	@(MISSED,r3),r1
	mov.l	r1,@(12,r5)
	add	#16,r5
	dt	r4
	bf/s	7b
	add	#PEER,r3
	mov	r11,r4
	mova	everyone,r0
	mov	r0,r5
	mov.l	c_udp_wrap,r3
	firmware r3			! one that got lost is made up for by the next
9:	lds.l	@r15+,pr
	rts
	nop

! r0 = 0 no log yet, 1 writing one, 2 ending it, 3 ended. Clobbers r1.
stage:
	mov.l	@(PHASE,r8),r0
	tst	r0,r0
	bf	1f
	mov	#STOP_T,r0
	mov.l	@(r0,r12),r1
	tst	r1,r1
	bt/s	1f
	mov	#0,r0
	mov	#3,r0
1:	rts
	nop

c_250:		.word	250
c_1000n:	.word	1000
c_2000:		.word	2000
c_3000:		.word	3000
c_packet:	.word	PACKET
c_call:		.word	CALL
	.p2align 2
c_device:	.long	0x0AB84CFA
c_udp_wrap:	.long	0x085113EC
everyone:	.long	CALL,1,0,0x60,PORT

! The block for the display. r8, r9, r10 and r12 as ever, clobbers r11, r13.
show:
	sts.l	pr,@-r15
	mov.w	s_status,r11
	add	r8,r11
	mov.l	s_shared,r1
	mov.l	r11,@r1
	mov.l	@(4,r11),r1
	add	#1,r1
	mov.l	r1,@(4,r11)
	bsr	stage
	nop
	mov.b	r0,@(8,r11)
	mov	#REASON,r0
	mov.l	@(r0,r12),r0
	mov.b	r0,@(9,r11)
	mov.l	s_device,r1
	mov.b	@r1,r0
	mov.b	r0,@(10,r11)
	extu.b	r0,r7
	mov	#START_T,r0
	mov.l	@(r0,r12),r1
	mov.l	r1,@(12,r11)
	mov	#STOP_T,r0
	mov.l	@(r0,r12),r1
	mov.l	r1,@(16,r11)
	mov	#LOST_N,r0
	mov.l	@(r0,r12),r13

	mov	r9,r3			! the players
	add	#PEERS,r3
	mov	r11,r4
	add	#24,r4
	mov.l	s_addresses,r5
	mov	#1,r6
1:	mov.w	s_entry,r1
	add	r1,r5
	mov.l	@(MISSED,r3),r1
	add	r1,r13
	mov.l	@(HERE_T,r3),r2
	mov.l	r2,@(8,r4)
	cmp/eq	r6,r7
	bt/s	6f
	mov	#4,r0
	mov.l	@r5,r1
	tst	r1,r1
	bf	3f
	tst	r2,r2
	bt/s	6f
	mov	#0,r0
	bra	6f
	mov	#3,r0
3:	mov.l	r10,@(4,r4)
	tst	r2,r2
	bt/s	6f
	mov	#1,r0
	mov.l	@(OTHER,r3),r1
	tst	r1,r1
	bf/s	6f
	mov	#5,r0
	mov	r10,r1
	sub	r2,r1
	mov.w	s_5000,r2
	cmp/hs	r2,r1
	bt/s	6f
	mov	#3,r0
	mov	#2,r0
6:	mov.b	r0,@r4
	mov	#0,r0			! do its records come in?
	mov.l	@(PHASE,r8),r1
	tst	r1,r1
	bt	7f
	mov.l	@(MOVED_T,r3),r1
	tst	r1,r1
	bt	7f
	mov	r10,r2
	sub	r1,r2
	mov.w	s_2000,r1
	cmp/hs	r1,r2
	bt	7f
	mov	#1,r0
7:	mov.b	r0,@(1,r4)
	add	#12,r4
	add	#PEER,r3
	add	#1,r6
	mov	#5,r0
	cmp/eq	r0,r6
	bf	1b
	mov.l	r13,@(20,r11)

	mov.w	s_askers,r3		! who writes this one's log
	add	r9,r3
	mov	r11,r4
	mov	r4,r1
	add	#108,r1
	mov.l	@(HEAD,r8),r2
	mov.l	r2,@r1
	mov.w	s_writers,r1
	add	r1,r4
	mov	#4,r6
1:	mov	r3,r1
	mov	r4,r2
	mov	#ASKER / 4,r5
2:	mov.l	@r1+,r0
	mov.l	r0,@r2
	dt	r5
	bf/s	2b
	add	#4,r2
	mov.b	@r4,r0
	add	#-1,r0
	mov	#1,r1
	cmp/hi	r1,r0
	bt	4f
	mov.l	@(8,r4),r1
	mov	r10,r2
	sub	r1,r2
	mov.w	s_10000,r1
	cmp/hs	r1,r2
	bf	4f
	mov	#4,r0
	mov.b	r0,@r4
4:	add	#ASKER,r3
	dt	r6
	bf/s	1b
	add	#ASKER,r4

	mov.l	@(4,r11),r1
	add	#1,r1
	lds.l	@r15+,pr
	rts
	mov.l	r1,@(4,r11)

s_status:	.word	STATUS
s_entry:	.word	0x414
s_askers:	.word	ASKERS
s_2000:		.word	2000
s_5000:		.word	5000
s_10000:	.word	10000
s_writers:	.word	128
	.p2align 2
s_shared:	.long	0x081FB4FC
s_device:	.long	0x0AB84CFA
s_addresses:	.long	0x0A35F80C
