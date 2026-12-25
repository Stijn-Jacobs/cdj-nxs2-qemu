! SPDX-License-Identifier: GPL-2.0-or-later
!
! Writes a mod into the MAIN firmware of a running player (SH-4A,
! little-endian, NORTi), or takes it out again. livemem.py uploads it into
! erased room with the block below filled in, borrows the entry of a shell
! command that only answers "R", and runs it once by sending that command.
!
! The shell can store one word at a time, and a call site is three or four
! words that the player may be running, so the sites are written here, with
! interrupts off, all of them or none:
!
!   1. No task may be stopped inside a site. Every task that is not running
!      has its registers on its own stack below the pointer in its control
!      block (word 0; word 5 is the stack's lowest address, word 6 the task's
!      creation record with the size in word 4), so an address in a site that
!      a task would come back to is a word on one of those stacks. One such
!      word ends the run with BUSY; the caller tries again. A task that was
!      never started or has ended (byte 5 is 0) comes back to nothing.
!   2. Every word to write must still hold its old value, or nothing is
!      written and the run ends with CHANGED.
!   3. The range of the routines is dropped from both caches (they are
!      uploaded past them), the words are stored, and their lines are written
!      back and dropped from the instruction cache.
!
! The block is read and written uncached, so the caller sees the result
! whether this runs from the cached or the uncached address. At the end it
! jumps to the borrowed command's own handler, which answers the shell.

	.set	OK, 1
	.set	BUSY, 2
	.set	CHANGED, 3
	.set	STACK, 4

	.set	RESULT, 4
	.set	THEN, 8
	.set	TASKS, 12
	.set	NTASKS, 16
	.set	LOWEST, 20
	.set	EXTENT, 24
	.set	NSPANS, 28
	.set	NWRITES, 32
	.set	FRESH, 36
	.set	FRESHEND, 40
	.set	LISTS, 44

	.text
livepatch:
	mov.l	r8,@-r15
	mov.l	r9,@-r15
	mov.l	r10,@-r15
	mov.l	r11,@-r15
	mov.l	r12,@-r15
	mov.l	r13,@-r15
	mov.l	r14,@-r15
	mova	block,r0
	mov.l	p_uncached,r14
	or	r0,r14
	stc	sr,r13
	mov	r13,r0
	or	#0xF0,r0
	ldc	r0,sr

	mov.l	@(NSPANS,r14),r0
	tst	r0,r0
	bt	compare
	mov.l	@(TASKS,r14),r12
	mov.l	@(NTASKS,r14),r11
	mov.l	@(LOWEST,r14),r10
	mov.l	@(EXTENT,r14),r9
	mov.l	p_physical,r8
task:
	mov.l	@r12+,r1
	tst	r1,r1
	bt	next
	mov.b	@(5,r1),r0
	tst	r0,r0
	bt	next
	mov.l	@r1,r2			! where its registers are
	mov.l	@(20,r1),r3
	mov.l	@(24,r1),r4
	mov.l	@(16,r4),r4
	add	r3,r4			! r3..r4 is its stack
	cmp/hs	r3,r15
	bf	1f
	cmp/hs	r4,r15
	bf	next			! the shell's own task, running this
1:	cmp/hs	r3,r2
	bf	badstack
	cmp/hi	r4,r2
	bt	badstack
word:
	cmp/hs	r4,r2
	bt	next
	mov.l	@r2+,r5
	and	r8,r5
	sub	r10,r5
	cmp/hs	r9,r5
	bt	word
	add	r10,r5
	mov	r14,r6
	add	#LISTS,r6
	mov.l	@(NSPANS,r14),r7
span:
	mov.l	@r6+,r0
	mov.l	@r6+,r1
	cmp/hs	r0,r5
	bf	2f
	cmp/hs	r1,r5
	bf	busy
2:	dt	r7
	bf	span
	bra	word
	nop
next:
	dt	r11
	bf	task

compare:
	mov.l	@(NSPANS,r14),r12
	shll2	r12
	shll	r12
	add	r14,r12
	add	#LISTS,r12		! the writes: address, old, new
	mov.l	@(NWRITES,r14),r11
	mov	r12,r1
	mov	r11,r2
	tst	r2,r2
	bt	purge
3:	mov.l	@r1+,r3
	mov.l	@r1+,r4
	add	#4,r1
	mov.l	@r3,r5
	cmp/eq	r4,r5
	bf	changed
	dt	r2
	bf	3b

purge:
	mov.l	@(FRESH,r14),r3
	mov.l	@(FRESHEND,r14),r4
4:	cmp/hs	r4,r3
	bt	5f
	ocbp	@r3
	.word	0x03E3			! icbi @r3
	bra	4b
	add	#32,r3

5:	mov	r12,r1
	mov	r11,r2
	tst	r2,r2
	bt	written
6:	mov.l	@r1+,r3
	add	#4,r1
	mov.l	@r1+,r4
	mov.l	r4,@r3
	ocbp	@r3
	.word	0x03E3			! icbi @r3
	dt	r2
	bf	6b
written:
	.word	0x00AB			! synco
	bra	finish
	mov	#OK,r0
busy:
	bra	finish
	mov	#BUSY,r0
changed:
	bra	finish
	mov	#CHANGED,r0
badstack:
	mov	#STACK,r0
finish:
	mov.l	r0,@(RESULT,r14)
	mov.l	@(THEN,r14),r0
	ldc	r13,sr
	mov.l	@r15+,r14
	mov.l	@r15+,r13
	mov.l	@r15+,r12
	mov.l	@r15+,r11
	mov.l	@r15+,r10
	mov.l	@r15+,r9
	jmp	@r0
	mov.l	@r15+,r8

	.p2align 2
p_uncached:	.long	0xA0000000
p_physical:	.long	0x1FFFFFFF

! Appended by livemem.py: 0 a mark, 4 the result (0 until it has run),
! 8 the handler to end in, 12 the table of control blocks, 16 its length,
! 20 the lowest span and 24 the length from there to the end of the highest,
! 28 and 32 the numbers of spans and writes, 36 and 40 the uploaded range,
! 44 the spans (low, high; high is not in it) and after them the writes.
block:
