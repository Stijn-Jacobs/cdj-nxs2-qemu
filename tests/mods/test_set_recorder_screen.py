# SPDX-License-Identifier: GPL-2.0-or-later
"""set_recorder_screen: MAIN's status words, their way through the deck state
beside bpm_decimals, and the row and question the display draws from them."""
import functools
import importlib.util
import random
import re
import struct

import pytest

import patch_gui
import patch_main
import routines
import sigpatch
from helpers import path
from sh2a import Memory, Sh2a
from test_bpm_decimals import Cpu as MainCpu

PLAYER = 'cdj2000nxs2'
PATCH = routines.mod_patch('set_recorder_screen', PLAYER)
BPM = routines.mod_patch('bpm_decimals', PLAYER)

# MAIN: where things are in the machine, and where the test puts the rest.
CODE, BLOCK, SP_MAIN, SAVED = 0x08120000, 0x08110000, 0x0C010000, 0x0C010100
STATUS, TICK, KEYS, LIGHT = 0x081FB4FC, 0x0B0C5258, 0x0B54C9B4, 0x10DC1540
READY, REC, ON, STOPPED, DISCARDED, FAILED, NOSTICK, VANISHED, THEIRS, ENDED = range(1, 11)


def blob(tool, name):
    with open(tool.blob_path(name, PLAYER), 'rb') as f:
        return f.read()


class Block:
    """The recorder's status block."""

    def __init__(self, own=1, **fields):
        self.raw = bytearray(256)
        self.raw[:4] = b'RECS'
        self.set(**{'own': own, 'version': 3, 'count': 2, **fields})
        self.player(own, 4)

    AT = {'count': (4, 'I'), 'phase': (8, 'B'), 'why': (9, 'B'), 'own': (10, 'B'), 'version': (11, 'B'),
          'start': (12, 'I'), 'stop': (16, 'I'), 'mixer': (96, 'B'), 'next': (108, 'I')}

    def set(self, **fields):
        for name, value in fields.items():
            at, kind = self.AT[name]
            struct.pack_into('<' + kind, self.raw, at, value & (0xFFFFFFFF if kind == 'I' else 0xFF))
        return self

    def player(self, n, state, arrives=0):
        self.raw[24 + 12 * (n - 1):26 + 12 * (n - 1)] = bytes([state, arrives])
        return self

    def recorder(self, n, state, why=0, since=0, last=0, wanted=0):
        struct.pack_into('<BB2xIIII', self.raw, 128 + 20 * (n - 1), state, why, since, last, wanted, wanted)
        return self


class Main(MainCpu):
    """MAIN with the routine on its loop, 5 ms a pass."""

    def __init__(self, block=None):
        super().__init__()
        self.meanwhile = None
        self.write(CODE, blob(patch_main, 'recsend'))
        self.now, self.sent, self.written = 100000, [], None
        self.put32(LIGHT, 80)
        self.keys()
        self.put32(STATUS, 0xFFFFFFFF)
        self.block = block
        if block:
            self.put32(STATUS, BLOCK)

    def keys(self, tag=0, info=0):
        self.put32(KEYS, tag)
        self.put32(KEYS + 4, info)

    def turn(self, ms=5):
        self.now += ms
        self.put32(TICK, self.now)
        if self.block:
            no = self.block.raw[248:252]
            if self.block.raw != self.written:
                self.write(BLOCK, bytes(self.block.raw))
        self.r[4], self.r[5], self.r[15] = SAVED, SP_MAIN, SP_MAIN
        self.r[8:15] = kept = list(range(8, 15))
        self.mach, self.macl, self.pr = 11, 22, 0xFFFF0000
        self.run(CODE)
        assert self.r[8:16] == kept + [SP_MAIN] and (self.mach, self.macl) == (11, 22)
        if self.block:
            self.block.raw[248:252] = struct.pack('<I', self.u32(BLOCK + 248))
            assert self.block.raw[248:252] == no or self.block.raw[248:252] == b'\1\0\0\0'
            self.written = bytes(self.block.raw)
        word = self.u32(LIGHT)
        assert word & 0xFFFF == self.level
        if word >> 31 and (not self.sent or self.sent[-1] != word >> 16):
            self.sent.append(word >> 16)

    level = 80

    def step_op(self, op, pc):
        r, n, m, d = self.r, op >> 8 & 15, op >> 4 & 15, op & 15
        if op & 0xFF00 in (0x8D00, 0x8F00):                     # bt/s, bf/s
            taken = self.t == (op & 0xFF00 == 0x8D00)           # as it is before the slot
            self.delay(pc)
            return pc + 4 + ((op & 0xFF ^ 0x80) - 0x80) * 2 if taken else pc + 4
        if op & 0xFF00 == 0xC800:                               # tst #imm,r0
            self.t = int(r[0] & op & 0xFF == 0)
        elif op & 0xFF00 == 0x8500:                             # mov.w @(disp,Rm),r0
            r[0] = self.s16(r[m] + 2 * d)
        elif op & 0xFF00 == 0x8100:                             # mov.w r0,@(disp,Rn)
            self.write(r[m] + 2 * d, struct.pack('<H', r[0] & 0xFFFF))
        elif op & 0xF00F == 0x000D:                             # mov.w @(r0,Rm),Rn
            r[n] = self.s16(r[0] + r[m] & 0xFFFFFFFF)
        elif op & 0xF00F == 0x0006:                             # mov.l Rm,@(r0,Rn)
            self.put32(r[0] + r[n] & 0xFFFFFFFF, r[m])
        elif op & 0xF00F == 0x000E:                             # mov.l @(r0,Rm),Rn
            r[n] = self.u32(r[0] + r[m] & 0xFFFFFFFF)
        elif op & 0xF00F == 0x6001:                             # mov.w @Rm,Rn
            r[n] = self.s16(r[m])
        elif op & 0xF00F == 0x2001:                             # mov.w Rm,@Rn
            self.write(r[n], struct.pack('<H', r[m] & 0xFFFF))
        elif op & 0xF00F == 0x6007:                             # not
            r[n] = ~r[m] & 0xFFFFFFFF
        elif op & 0xF00F == 0x3007:                             # cmp/gt
            self.t = int((r[n] ^ 1 << 31) > (r[m] ^ 1 << 31))
        elif op & 0xF0FF == 0x4010:                             # dt
            r[n] = r[n] - 1 & 0xFFFFFFFF
            self.t = int(r[n] == 0)
        elif op & 0xF0FF == 0x4018:                             # shll8
            r[n] = r[n] << 8 & 0xFFFFFFFF
        elif op & 0xF0FF == 0x4029:                             # shlr16
            r[n] >>= 16
        elif op & 0xF0FF in (0x4002, 0x4012):                   # sts.l mach/macl,@-Rn
            r[n] -= 4
            self.put32(r[n], self.mach if op & 0xF0 == 0 else self.macl)
        elif op & 0xF0FF == 0x4006:                             # lds.l @Rn+,mach
            self.mach, r[n] = self.u32(r[n]), r[n] + 4
        elif op & 0xF0FF == 0x4016:                             # lds.l @Rn+,macl
            self.macl, r[n] = self.u32(r[n]), r[n] + 4
        else:
            return super().step_op(op, pc)
        return pc + 2

    def runs(self, ms):
        if ms > 2000:                                           # the middle of a long time in one step
            self.runs(200)
            self.turn(ms - 400)
            ms = 200
        for _ in range(ms // 5):
            self.turn()

    def words(self):
        """The last whole round."""
        self.sent = []
        self.runs(1000)
        tags = [w >> 12 & 7 for w in self.sent]
        first = max(i for i, tag in enumerate(tags[:-6]) if tag == 0)
        assert tags[first:first + 7] == list(range(7)) and 7 not in tags
        return [w & 0xFFF for w in self.sent[first:first + 7]]


class Said:
    """What a set says, in words."""

    def __init__(self, words):
        w = words
        self.mode, self.why, self.own, self.layout = w[0] >> 8, w[0] >> 5 & 7, w[0] >> 2 & 7, w[0] & 3
        assert w[1] & 63 == w[2] >> 6 and w[2] & 63 < 60
        self.seconds = 60 * w[1] + (w[2] & 63)
        self.players = [(w[3] | (w[4] & 63) << 12) >> 3 * i & 7 for i in range(6)]
        self.mixer, self.about = w[4] >> 6, [i + 1 for i in range(6) if w[5] >> i & 1]
        self.without = [i + 1 for i in range(6) if w[6] >> i & 1]
        self.other = [i + 1 for i in range(6) if w[6] >> 6 + i & 1]


def said(block, main=None):
    return Said((main or Main(block)).words())


# --- MAIN -------------------------------------------------------------------

@pytest.mark.parametrize('spoil', ['nothing', 'mark', 'version', 'elsewhere', 'odd', 'zero'])
def test_without_a_recorder_nothing_is_sent(spoil):
    main = Main(Block(phase=1) if spoil != 'nothing' else None)
    if spoil == 'mark':
        main.block.raw[0] = 0
    elif spoil == 'version':
        main.block.set(version=2)
    elif spoil != 'nothing':
        main.put32(STATUS, {'elsewhere': 0x0B000000, 'odd': BLOCK + 2, 'zero': 0}[spoil])
    main.runs(1000)
    assert main.u32(LIGHT) == 80 and not main.sent


def test_ready_names_who_has_the_recorder():
    s = said(Block(own=1, mixer=1).player(2, 2).player(3, 1).player(4, 5))
    assert (s.mode, s.own, s.layout, s.players, s.mixer) == (READY, 1, 1, [2, 2, 1, 4, 0, 0], 1)
    assert not s.without and not s.other


def test_a_recording_tells_who_comes_in():
    main = Main(Block(phase=1, start=100000 - 2537000, mixer=2).player(2, 2, arrives=1).player(3, 2).player(4, 3))
    s = said(None, main)
    assert (s.mode, s.players[:4], s.mixer) == (REC, [2, 2, 5, 3], 2)
    assert 2537 <= s.seconds <= 2539


def test_a_long_recording_keeps_its_time():
    main = Main(Block(phase=1, start=(100000 - 40000000) & 0xFFFFFFFF))
    assert 40000 <= said(None, main).seconds <= 40002


@pytest.mark.parametrize('why, mode', [(1, STOPPED), (6, DISCARDED), (2, FAILED), (3, FAILED), (4, FAILED)])
def test_the_end_says_why(why, mode):
    main = Main(Block(phase=3, why=why, start=1000, stop=61000))
    s = said(None, main)
    assert (s.mode, s.why, s.seconds) == (mode, why, 60)
    main.runs(10000)
    assert said(None, main).mode == (FAILED if mode == FAILED else READY)      # a failure stays


def test_a_start_without_a_stick_says_so_for_a_while():
    main = Main(Block(phase=0, why=5))
    assert said(None, main).mode == NOSTICK
    main.runs(10000)
    assert said(None, main).mode == READY


def test_a_recorded_deck_shows_by_whom_and_whether_it_arrives():
    main = Main(Block(own=2, next=5000).player(1, 2).recorder(1, 1, since=40000, last=100000, wanted=4990))
    s = said(None, main)
    assert (s.mode, s.about, s.players[1]) == (ON, [1], 2)
    assert 60 <= s.seconds <= 62
    main.block.set(next=6000)                       # nothing of the last 1000 has arrived there
    main.block.recorder(1, 1, since=40000, last=main.now, wanted=4990)
    assert said(None, main).players[1] == 5


def test_two_recorders_are_both_named():
    block = Block(own=2).recorder(1, 1, since=90000, last=100000).recorder(4, 1, since=40000, last=100000)
    s = said(block)
    assert (s.mode, s.about) == (ON, [1, 4]) and 60 <= s.seconds <= 62


def test_a_recorder_that_asks_no_more_is_a_warning_after_five_seconds():
    main = Main(Block(own=2).recorder(1, 1, since=40000, last=100000))
    assert said(None, main).mode == ON
    main.runs(5000)
    s = said(None, main)
    assert (s.mode, s.about, s.seconds) == (VANISHED, [1], 60)
    main.block.recorder(1, 4, since=40000, last=100000)
    assert said(None, main).mode == VANISHED
    main.runs(60000)
    assert said(None, main).mode == READY


@pytest.mark.parametrize('why, mode', [(1, ENDED), (6, ENDED), (2, THEIRS), (3, THEIRS), (4, THEIRS)])
def test_a_recorder_that_ends_says_why(why, mode):
    s = said(Block(own=2).recorder(1, 3, why=why, since=40000, last=100000))
    assert (s.mode, s.about, s.seconds) == (mode, [1], 60)
    assert mode != THEIRS or s.why == why


def test_one_that_still_records_goes_before_one_that_is_gone():
    s = said(Block(own=2).recorder(1, 4, since=1000, last=90000).recorder(3, 1, since=70000, last=100000))
    assert (s.mode, s.about) == (ON, [3])


def test_its_own_recording_goes_before_being_recorded():
    s = said(Block(own=2, phase=1, start=90000).recorder(1, 1, since=70000, last=100000))
    assert s.mode == REC


def test_a_block_being_written_is_waited_for():
    main = Main(Block(count=3))
    main.runs(1000)
    assert not main.sent
    main.block.set(count=4)
    assert said(None, main).mode == READY


def recording(*states):
    main = Main(Block(own=1))
    for n, state in enumerate(states, 2):
        main.block.player(n, state)
    main.keys(1, 1)
    main.runs(700)
    main.block.set(phase=1, start=main.now)
    main.runs(700)
    return main


def test_a_start_with_a_player_without_the_recorder_asks_once():
    main = recording(1, 5, 2)
    s = said(None, main)
    assert (s.without, s.other) == ([2], [3])
    main.keys()
    main.runs(9000)
    s = said(None, main)
    assert (s.mode, s.without, s.other) == (REC, [], [])        # no answer: it goes on
    assert main.block.raw[248] == 0
    main.block.set(phase=3, why=1, stop=main.now)
    main.runs(1000)
    main.block.set(phase=1, start=main.now)
    assert not said(None, main).without                         # not twice for the same players
    main.block.set(phase=3, stop=main.now).player(2, 0)
    main.runs(1000)
    main.block.set(phase=1, start=main.now).player(2, 1)
    main.runs(1000)
    main.block.set(phase=3, stop=main.now)
    main.runs(1000)
    main.block.set(phase=1, start=main.now)
    assert said(None, main).without == [2]                      # but for the next one under that number


def test_nothing_is_asked_when_all_have_it_or_nobody_is_there():
    for states in ((), (2, 2), (0, 3)):
        s = said(None, recording(*states))
        assert not s.without and not s.other


def test_a_player_that_comes_later_is_no_question():
    main = recording(2)
    main.block.player(3, 1)
    s = said(None, main)
    assert s.players[2] == 1 and not s.without


def test_the_keys_held_again_are_no_and_the_press_that_started_it_is_not():
    main = recording(1)
    main.runs(3000)
    assert main.block.raw[248] == 0                             # still down since the start
    main.keys()
    main.runs(50)
    main.keys(1, 1)
    main.runs(700)
    assert main.block.raw[248] == 0
    main.keys(1, 0)
    main.runs(50)
    main.keys(1, 1)
    main.runs(700)
    assert main.block.raw[248] == 0                             # a second in one go
    main.runs(100)
    assert main.block.raw[248] == 1
    main.block.raw[248] = 0
    main.runs(3000)
    assert main.block.raw[248] == 0                             # once


def test_without_a_question_the_keys_are_the_recorders_alone():
    main = recording(2)
    main.keys()
    main.runs(50)
    main.keys(1, 1)
    main.runs(3000)
    assert main.block.raw[248] == 0


def test_the_half_is_free_a_third_of_the_time_and_a_dimmed_screen_is_left_alone():
    main = Main(Block())
    free = 0
    for _ in range(1200):
        main.turn(1)
        free += main.u32(LIGHT) >> 31 == 0
    assert 0.3 < free / 1200 < 0.4
    main.level = 5
    main.put32(LIGHT, 5)
    main.runs(1000)
    assert main.u32(LIGHT) == 5


def test_a_brightness_or_a_bpm_set_meanwhile_stays():
    main = Main(Block())
    main.turn()
    main.level = 47
    main.put32(LIGHT, 47)
    main.runs(30)
    assert main.u32(LIGHT) >> 31
    while main.u32(LIGHT) >> 31:
        main.turn(1)
    main.put32(LIGHT, 12605 << 16 | 47)
    main.turn(1)
    assert main.u32(LIGHT) == 12605 << 16 | 47


# --- the display -------------------------------------------------------------

SITES = {'rectake': 0x0E5015F8, 'recshow': 0x1C008A14, 'recclose': 0x1C008E30}
DRAWN = {'recshow': 0x1C020000, 'recclose': 0x1C022000, 'rectake': 0x1C023000, 'bpmtake': 0x1C024000}
TRAMPOLINES = {'rectake': 0x1C030000, 'recshow': 0x1C030200, 'recclose': 0x1C030400}
STATE, STACK, FONT, LAYER, CLOCK = 0x20001000, 0x20008000, 0x20003000, 0x0E598F8C, 0x0F6D3EAC
WIDTH = 9                                       # of a letter, in this test's font at size 11


def small_letters():
    """The letters of gui_recletters.py, and that the routine has those."""
    folder = path('mods', 'set_recorder_screen', PLAYER)
    spec = importlib.util.spec_from_file_location('gui_recletters', folder + '/gui_recletters.py')
    made = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(made)
    return {line[0]: line[2:].split('|') for line in made.ART.strip().splitlines()}


LETTERS = small_letters()


def text_table():
    """The texts of gui_reclook.inc by label."""
    with open(path('mods', 'set_recorder_screen', PLAYER, 'gui_reclook.inc'), encoding='utf-8') as f:
        return dict(re.findall(r'^(\w+):\s+\.asciz\s+"(.*)"$', f.read(), re.M))


# The numbers of the firmware's own windows: a number can be used once.
FIRMWARE_ORDERS = {*range(4, 11), 50, *range(52, 55), *range(56, 69), *range(70, 79)}


class Screen:
    """The display with the three hooks in, its window and text calls kept as
    what they draw."""

    def __init__(self, bpm=False, room=99):
        self.mem = mem = Memory()
        self.windows, self.log, self.room, self.pen, self.size = {}, [], room, None, None
        self.now = 0x7FFFFFFF
        for name, at in DRAWN.items():
            mem.add(at, blob(patch_gui, name))
        mem.add(STATE, bytes(0x1FC))
        mem.add(STACK - 0x1000, bytes(0x2000))
        mem.add(FONT, struct.pack('>7Bx2I', 27, 27, 0, 0, 0, 4, 1, 0x11111111, 5))
        mem.add(LAYER, struct.pack('>I', 0x7777))
        mem.add(CLOCK, bytes(4))
        for name, site in SITES.items():
            mod = PATCH.MODS[name]
            hooks = [DRAWN[name]] + ([DRAWN['bpmtake']] if bpm and name == 'rectake' else [])
            end = site + 2 * (mod.end - mod.start)
            loads = [0] * sum(op >> 12 == 0xD for op in mod.sig[mod.start:mod.end])
            mem.add(site, sigpatch.call_site(mod, site, end, TRAMPOLINES[name], jump=True))
            mem.add(TRAMPOLINES[name], sigpatch.trampoline(mod.sig[mod.start:mod.end], loads, hooks, end,
                                                           TRAMPOLINES[name]))
        mem.add(0x0E51869C, bytes(16))                          # bpmdraw is not in
        self.calls = {PATCH.WINDOW_OPEN[0]: self.open, PATCH.WINDOW_CLOSE[0]: self.close,
                      PATCH.WINDOW_SHOW[0]: self.show, PATCH.SET_PEN[0]: self.set_pen,
                      PATCH.FILL_RECT[0]: self.fill, PATCH.LANGUAGE[0]: lambda r: 0,
                      PATCH.FONTS[0]: lambda r: FONT, PATCH.FONT[0]: lambda r: 0xF0F0 + r[4],
                      PATCH.LETTER_SIZE[0]: self.letter_size, PATCH.TEXT_WIDTH[0]: self.text_width,
                      PATCH.TEXT[0]: self.text}

    def hook(self, name, r5=0):
        """The routine as its trampoline calls it."""
        cpu = Sh2a(self.mem)
        self.mem.put32(CLOCK, self.now)
        saved = STACK - 0x40
        self.mem.write(saved, struct.pack('>8I', *[r5 if k == 5 else 0xBAD0000 + k for k in range(8)]))
        cpu.r[:] = [0] * 4 + [saved, STACK - 0x20] + [0] * 2 + [0xBAD0008 + k for k in range(7)] + [saved]
        kept, pc = cpu.r[8:16], DRAWN[name]
        while pc != cpu.RET:
            cpu.steps += 1
            assert cpu.steps < 200000
            if pc in self.calls:
                result = self.calls[pc](cpu.r)
                cpu.r[0:8] = [0xDEAD0000 + k for k in range(8)]
                cpu.r[0] = result
                pc = cpu.pr
            else:
                pc = cpu.step(pc)
        assert cpu.r[8:16] == kept
        return cpu.steps

    def u32(self, at):
        return self.mem.u32(at)

    def words_shown(self):
        return struct.unpack('>8H', self.mem.read(DRAWN['recshow'] + 8 + 20, 16))

    # the firmware's calls
    def open(self, r):
        words = struct.unpack('>II4I3I', self.mem.read(r[5], 36))
        flags, _, size, kind, pool, order, zero, x, y = words
        assert (flags, kind, pool, zero) == (0, 9, 0, 0)
        w, h = size >> 16, size & 0xFFFF
        assert 0 <= x and x + w <= 800 and 0 <= y and y + h <= 480
        assert order not in [o.order for o in self.windows.values()] and order not in FIRMWARE_ORDERS
        if len(self.windows) >= self.room:
            return 3
        at = 0x5000 + 0x40 * len(self.log)
        self.log.append(('open', order))
        self.windows[at] = Window(x, y, w, h, order)
        self.mem.put32(r[4], at)
        return 0

    def close(self, r):
        del self.windows[r[4]]
        self.log.append(('close',))
        return 0

    def show(self, r):
        assert r[5] == 1 and r[6] == 9
        self.windows[r[4]].shown = True
        return 0

    def set_pen(self, r):
        assert r[4] in self.windows and r[5] == 1
        self.pen = self.u32(r[15])
        assert self.pen & 0xFF == 0xFF
        return 0

    def fill(self, r):
        x, y, w, h = struct.unpack('>IIHH', self.mem.read(r[15], 12))
        window = self.windows[r[4]]
        assert w and h and x + w <= window.w and y + h <= window.h
        window.items.append(('fill', x, y, w, h, self.pen))
        return 0

    def letter_size(self, r):
        given, w, h = struct.unpack('>IBB', self.mem.read(r[15], 6))
        assert given == 3 and w == h
        self.size = w
        return 0

    def string(self, at):
        start, length, first, zero, none, second, last = struct.unpack('>IHBB3I', self.mem.read(at, 20))
        assert (first, zero, none, second, last) == (1, 0, 0, 0x11111111, 0)
        return self.mem.read(start, 2 * length).decode('utf-16-be')

    def text_width(self, r):
        assert r[5] == 0x7777
        self.mem.put32(r[6], len(self.string(r[15])) * WIDTH * self.size // 11)
        return 0

    def text(self, r):
        said, (x, y) = self.string(r[15]), struct.unpack('>II', self.mem.read(r[15] + 20, 8))
        window = self.windows[r[4]]
        assert r[6] == 0x11 and r[7] == 0x7777
        assert x + len(said) * WIDTH * self.size // 11 <= window.w, said
        assert self.pen >> 16 == 0                              # the player's text table: 0 is white
        window.items.append(('text', x, y, said, self.pen, self.size))
        return 0

    # what the two processors do
    def arrive(self, word, bpm=0xFFFFFFFF):
        self.mem.put32(STATE + 0x1D0, word)
        self.mem.put32(STATE + 104, bpm)
        self.hook('rectake', STATE)

    def takes(self, words):
        for i, word in enumerate(words):
            self.arrive((0x8000 | i << 12 | word) << 16 | 80)
            assert self.u32(STATE + 0x1D0) == 80
            self.arrive(80)

    def shows(self, words, passes=1):
        self.takes(words)
        for _ in range(passes):
            self.hook('recshow')
        return self

    def window(self, order):
        return next((w for w in self.windows.values() if w.order == order), None)

    row = property(lambda self: self.window(13))
    box = property(lambda self: self.window(11))


class Window:
    def __init__(self, x, y, w, h, order):
        self.x, self.y, self.w, self.h, self.order = x, y, w, h, order
        self.items, self.shown = [], False

    def texts(self):
        """What is written since the last time the whole window was filled."""
        whole = max(i for i, item in enumerate(self.items) if item[:5] == ('fill', 0, 0, self.w, self.h))
        return [item[3] for item in self.items[whole:] if item[0] == 'text'] or self.small_texts()

    def pixels(self):
        rows = [[None] * self.w for _ in range(self.h)]
        for item in self.items:
            if item[0] == 'fill':
                for y in range(item[2], item[2] + item[4]):
                    rows[y][item[1]:item[1] + item[3]] = [item[5]] * item[3]
        return rows

    def small_texts(self):
        """The small letters as the pixels have them, a text for each colour."""
        rows, x, texts, before = self.pixels()[5:16], 1, [], None
        while x < self.w - 1:
            for letter, art in sorted(LETTERS.items(), key=lambda pair: -len(pair[1][0])):
                wide = len(art[0])
                if x + wide >= self.w:
                    continue
                box = [row[x - 1:x + wide + 1] for row in rows]     # with the ground around it
                i = next(k for k in range(9 * wide) if art[k // wide][k % wide] == '#')
                ink, ground = box[1 + i // wide][1 + i % wide], box[0][0]
                if ink == ground:
                    continue
                half = sum(((ink >> s & 255) // 2 + (ground >> s & 255) // 2) << s for s in (8, 16, 24)) | 255
                if box == [[{'#': ink, '+': half, '.': ground}[c] for c in '.' + line + '.']
                           for line in ['.' * wide, *art, '.' * wide]]:
                    gap = x - before[0] if before else 0
                    if before and before[1:] == (ink, ground) and gap <= 14:
                        texts[-1] += ' ' * ((gap - 2) // 6) + letter
                    else:
                        texts.append(letter)
                    x += wide
                    before = x, ink, ground
                    break
            else:
                x += 1
        return texts

    def ground(self):
        return [item[5] for item in self.items if item[:5] == ('fill', 0, 0, self.w, self.h)][-1]


def words(mode, why=0, own=1, seconds=0, players=(), mixer=0, about=(), without=(), other=()):
    def bits(numbers):
        return sum(1 << n - 1 for n in numbers)
    codes = sum(code << 3 * i for i, code in enumerate(players))
    return [mode << 8 | why << 5 | own << 2 | 1, seconds // 60, (seconds // 60 & 63) << 6 | seconds % 60, codes & 0xFFF,
            codes >> 12 | mixer << 6, bits(about), bits(without) | bits(other) << 6]


TIME = 2537                                     # 0:42:17
ROWS = {
    'ready': (words(READY, players=(2, 2, 1, 2), mixer=1), ['SET RECORDER READY', *'1234M']),
    'alone': (words(READY, players=(2,)), ['SET RECORDER READY', '1']),
    'recording': (words(REC, seconds=TIME, players=(2, 2, 1, 5), mixer=2), ['REC', '0:42:17', *'1234M']),
    'lost': (words(REC, seconds=TIME, players=(2, 3, 1, 4), mixer=2), ['REC', '0:42:17', *'134M']),  # 2 is struck out
    'recorded': (words(ON, own=2, seconds=TIME, players=(2, 2, 2), about=(1,)), ['REC ON PLAYER 1', '0:42:17', '2']),
    'two': (words(ON, own=2, seconds=TIME, players=(2, 5, 2), about=(1, 4)), ['REC ON PLAYER 1+4', '0:42:17', '2']),
    'stopped': (words(STOPPED, 1, seconds=4360), ['RECORDING STOPPED  -  1:12:40']),
    'discarded': (words(DISCARDED, 6), ['RECORDING STOPPED  -  DISCARDED']),
    'full': (words(FAILED, 2, seconds=4360), ['RECORDING STOPPED  -  USB/SD FULL  -  1:12:40']),
    'gone': (words(FAILED, 3, seconds=36000), ['RECORDING STOPPED  -  USB/SD REMOVED  -  10:00:00']),
    'write': (words(FAILED, 4, seconds=59), ['RECORDING STOPPED  -  WRITE ERROR  -  0:00:59']),
    'nostick': (words(NOSTICK, 5), ['NOT RECORDING  -  NO USB OR SD TO WRITE TO']),
    'vanished': (words(VANISHED, own=2, seconds=TIME, about=(1,)), ['NOT RECORDED  -  PLAYER 1 LOST  -  LAST 0:42:17']),
    'theirs': (words(THEIRS, 2, own=2, seconds=4360, about=(1,)),
               ['PLAYER 1 STOPPED RECORDING  -  USB/SD FULL  -  1:12:40']),
    'ended': (words(ENDED, 1, own=2, seconds=4360, about=(1,)), ['PLAYER 1 STOPPED RECORDING  -  1:12:40']),
}


@pytest.mark.parametrize('name', ROWS)
def test_the_row_says(name):
    given, texts = ROWS[name]
    screen = Screen().shows(given)
    assert screen.row.texts() == texts and screen.row.shown and not screen.box


def test_a_warning_fills_the_row():
    for name in ROWS:
        ground = Screen().shows(ROWS[name][0]).row.ground()
        assert ground == {'full': 0xFF2020FF, 'gone': 0xFF2020FF, 'write': 0xFF2020FF, 'nostick': 0xFF9600FF,
                          'vanished': 0xFF9600FF, 'theirs': 0xFF9600FF}.get(name, 0xFF)


def test_mains_words_come_out_as_the_row():
    """The whole way: a status block in MAIN, the deck states, the display."""
    main = Main(Block(own=1, phase=1, start=100000 - 1000 * TIME, mixer=2).player(2, 2, arrives=1).player(3, 1))
    screen = Screen()
    for _ in range(400):
        main.turn()
        screen.arrive(main.u32(LIGHT))
        assert screen.u32(STATE + 0x1D0) == 80
        screen.hook('recshow')
    assert screen.row.texts()[::2] == ['REC', '1', '3']
    assert re.fullmatch('0:42:1[789]', screen.row.texts()[1])


def test_the_question_names_the_players_and_goes_away():
    screen = Screen().shows(words(REC, seconds=1, players=(2, 1, 4, 1), without=(2, 4), other=(3,)))
    assert screen.box.texts() == ['Recorded only roughly:', 'Player 2+4 has no set recorder.',
                                  'Player 3 has another version of it.', 'Recording has started.',
                                  'To stop it, hold TAG LIST and INFO.']
    assert screen.box.shown and screen.row
    screen.shows(words(REC, seconds=2, players=(2, 1, 4, 1)))
    assert screen.row and not screen.box
    screen.shows(words(REC, seconds=3, players=(2, 1), without=(2,)))
    assert len(screen.box.texts()) == 4


def test_the_question_promises_no_deletion():
    assert not [t for t in text_table().values() if re.search('delet|erase|remove[^d]', t, re.I)]


def test_nothing_is_shown_before_every_word_has_come():
    screen = Screen()
    for i, word in list(enumerate(words(REC, seconds=TIME, players=(2,))))[1:]:
        screen.arrive((0x8000 | i << 12 | word) << 16 | 80)
        screen.hook('recshow')
    assert not screen.windows
    assert screen.shows(words(REC, seconds=TIME, players=(2,))).row


def test_a_missed_word_is_only_older():
    """Two of three words lost, for six minutes: the row never goes and its time
    is never more than a second behind."""
    screen, lost = Screen(), random.Random(7)
    screen.shows(words(REC, seconds=0, players=(2, 2)))
    start = screen.now
    for turn in range(0, 7 * 1400):
        word = words(REC, seconds=(screen.now - start) // 1000, players=(2, 2))[turn % 7]
        if lost.random() < 0.33:
            screen.arrive((0x8000 | turn % 7 << 12 | word) << 16 | 80)
        screen.now += 40
        screen.hook('recshow')
        said = screen.words_shown()
        assert screen.row and 0 <= (screen.now - start) // 1000 - (said[1] << 12 | said[2]) <= 1


def test_minutes_and_seconds_of_different_rounds_are_not_put_together():
    screen = Screen().shows(words(REC, seconds=119, players=(2,)))
    old, new = words(REC, seconds=119, players=(2,)), words(REC, seconds=120, players=(2,))
    screen.now += 1000
    screen.takes([old[0], new[1], old[2]])
    screen.hook('recshow')
    assert screen.row.texts()[1] == '0:02:00'


def test_the_time_runs_on_while_no_word_comes():
    screen = Screen().shows(words(REC, seconds=TIME, players=(2,)))
    for _ in range(9):
        screen.now += 500
        screen.hook('recshow')
    assert screen.row.texts()[1] == '0:42:21'
    screen.shows(words(REC, seconds=TIME + 4, players=(2,)))
    assert screen.row.texts()[1] == '0:42:21'
    screen.shows(words(STOPPED, 1, seconds=TIME + 4))
    screen.now += 3000
    screen.hook('recshow')
    assert screen.row.texts() == ['RECORDING STOPPED  -  0:42:21']


def test_only_a_change_is_drawn():
    screen = Screen().shows(ROWS['recording'][0])
    drawn = len(screen.row.items)
    screen.shows(ROWS['recording'][0], passes=5)
    assert len(screen.row.items) == drawn
    screen.shows(words(REC, seconds=TIME + 1, players=(2, 2, 1, 5), mixer=2))
    added = screen.row.items[drawn:]
    assert screen.row.texts() == ['REC', '0:42:18', *'1234M']
    assert added[0][:5] == ('fill', *added[0][1:3], 72, 9)      # the time alone: the rest never goes away
    assert all(item[1] >= added[0][1] and item[1] + item[3] <= added[0][1] + 72 for item in added)
    assert len([1 for entry in screen.log if entry[0] == 'open']) == 1


def test_a_pass_with_nothing_new_costs_little():
    screen = Screen().shows(ROWS['recording'][0])
    assert screen.hook('recshow') < 200
    assert Screen().hook('recshow') < 220


def test_without_words_it_goes_away_after_5_s_but_not_on_a_dimmed_screen():
    screen = Screen().shows(ROWS['recording'][0])
    for level, away in ((5, 0), (80, 1)):
        for _ in range(51):
            assert screen.row
            screen.now += 98 if away else 1000
            screen.arrive(level)
            screen.hook('recshow')
        screen.now += 5
        screen.hook('recshow')
        assert not screen.windows if away else screen.row
    screen.takes(ROWS['ready'][0][:6])
    screen.hook('recshow')
    assert not screen.windows
    assert screen.shows(ROWS['ready'][0]).row.texts()[0] == 'SET RECORDER READY'


def test_the_firmware_closing_its_windows_closes_these_and_they_come_back():
    screen = Screen().shows(words(REC, players=(2, 1), without=(2,)))
    assert len(screen.windows) == 2
    screen.hook('recclose')
    assert not screen.windows
    screen.hook('recclose')
    screen.hook('recshow')
    assert len(screen.windows) == 2 and screen.row.texts()


def test_no_room_for_a_window_is_tried_again_later():
    screen = Screen(room=0)
    screen.shows(ROWS['ready'][0])
    assert not screen.windows
    screen.room = 1
    screen.shows(words(REC, players=(2, 1), without=(2,)), passes=130)
    assert screen.row and not screen.box
    screen.room = 2
    screen.shows(words(REC, players=(2, 1), without=(2,)), passes=130)
    assert screen.box


def test_before_the_first_set_no_firmware_call_is_made():
    # The player's first screens run the painter too, before MAIN has sent a thing.
    screen = Screen()
    for _ in range(300):
        screen.hook('recshow')
        screen.hook('recclose')
    screen.takes(words(READY)[:6])
    screen.hook('recshow')
    assert not screen.log


def test_a_stock_main_shows_nothing():
    screen = Screen()
    for _ in range(300):
        screen.arrive(80)
        screen.hook('recshow')
    assert not screen.log


def test_the_bpm_and_the_recorder_share_the_word():
    """rectake first, then bpmtake: each finds its own."""
    routines_in = patch_gui.PATCH_SETS[PLAYER].mods
    key = sigpatch.site_key(PATCH.MODS['rectake'])
    assert sigpatch.hook_sites(routines_in)[key] == ['rectake', 'bpmtake']
    screen = Screen()
    screen.arrive(12605 << 16 | 80)
    assert screen.u32(STATE + 0x1D0) == 12605 << 16 | 80
    screen.arrive(0x8123 << 16 | 80)
    assert screen.u32(STATE + 0x1D0) == 80


# --- the images ---------------------------------------------------------------

def test_the_mod_needs_the_recorder_and_says_so():
    with open(path('mods', 'set_recorder_screen', 'mod.conf'), encoding='utf-8') as f:
        assert 'MOD_NEEDS=set_recorder\n' in f.read()
