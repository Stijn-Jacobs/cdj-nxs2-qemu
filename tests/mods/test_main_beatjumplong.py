# SPDX-License-Identifier: GPL-2.0-or-later
"""beatjumplong: where the Player's beat jump pass posts a jump of 2 or 4
beats, the hook makes it 32 or 64 when the firmware would take one that long,
and leaves it alone in every case where it would not. It runs here on the
interpreter of test_main_phrase against a model of the words and calls it
uses; where the real 1.87 MAIN is extracted, the site and every address are
found in it."""
import os
import struct

import pytest

import patch_image
import routines
from helpers import path
from test_main_phrase import RET, STACK, Sh4

MAIN = patch_image.IMAGES['main']

REAL_MAIN = path('..', 'extract', 'main_unpacked.bin')
needs_main = pytest.mark.skipif(not os.path.exists(REAL_MAIN), reason='extract/main_unpacked.bin not present')

BASE = 0x08000000
SITE = 0x08441980
CODE, SAVED, PASS = 0x08140000, STACK - 0x100, STACK + 0x40
CONTEXT, MEDIA, TEMPO, ROOM = 0x099470CC, 0x084474A8, 0x08429366, 0x08429BB0
LOADED, GRID = 0x0A000000, 0x0A001000
FP_BITS = 0x00180000            # fpscr size and precision, cleared after every call
KEPT = [0x80000000 + k for k in range(8, 15)]


class Cpu(Sh4):
    """The interpreter with the instructions only this routine uses."""

    def step_op(self, op, pc):
        r, n, m = self.r, op >> 8 & 15, op >> 4 & 15
        if op & 0xF00F == 0x000E:
            r[n] = self.u32(r[0] + r[m])
        elif op & 0xF0FF == 0x0029:
            r[n] = self.t
        elif op & 0xFF00 == 0xCA00:
            r[0] ^= op & 0xFF
        elif op & 0xF00F == 0x3003:
            self.t = int((r[n] ^ 0x80000000) >= (r[m] ^ 0x80000000))
        else:
            return super().step_op(op, pc)
        return pc + 2


def posted(beats, back=0, loop=0, media=3, tempo=12800, room=100, quantize=0, track=GRID, grid=1, count=1):
    """The beats the pass posts for a key of `beats`."""
    cpu = Cpu()
    with open(routines.blob('main', 'beatjumplong'), 'rb') as f:
        cpu.write(CODE, f.read())
    cpu.put32(CONTEXT + 32, LOADED)
    cpu.put32(LOADED + 0x1B4, track)
    cpu.put32(GRID + 0x108, grid)
    cpu.put32(0x108, 1)                                 # what a missing track would be read as
    cpu.put32(CONTEXT + 0x3F0, count)
    cpu.put32(PASS + 12, quantize)

    def answers(value, args=None):
        def call(cpu):
            assert cpu.fpscr & FP_BITS == 0
            assert args is None or (cpu.r[4], cpu.r[5]) == args
            for k in range(1, 8):
                cpu.r[k] = 0xDEAD0000 + k
            cpu.r[0], cpu.fpscr = value & 0xFFFFFFFF, 0xFFFFFFFF
        return call
    cpu.stubs.update({MEDIA: answers(media), TEMPO: answers(tempo), ROOM: answers(room, (back, int(bool(quantize))))})
    saved = [0, 1, 2, 3, loop, beats, back, 7]
    cpu.write(SAVED, struct.pack('<8I', *saved))
    cpu.r[4], cpu.r[5], cpu.r[15], cpu.pr = SAVED, PASS, STACK, RET
    cpu.r[8:15] = KEPT
    cpu.run(CODE)
    assert list(cpu.r[8:16]) == KEPT + [STACK]
    after = list(struct.unpack('<8I', cpu.read(SAVED, 32)))
    assert after[:5] + after[6:] == saved[:5] + saved[6:]
    return after[5]


@pytest.mark.parametrize('back', [0, 1])
@pytest.mark.parametrize('quantize', [0, 1])
def test_2_and_4_beats_become_32_and_64(back, quantize):
    assert [posted(b, back, quantize=quantize) for b in (2, 4)] == [32, 64]


def test_the_other_keys_stay():
    assert [posted(b) for b in (1, 8, 16)] == [1, 8, 16]


@pytest.mark.parametrize('case', [
    dict(track=0), dict(grid=0), dict(count=0),         # no beat grid
    dict(tempo=7999), dict(media=1),                    # 8 beats at most
    dict(loop=1), dict(loop=3), dict(loop=5),           # a loop
    dict(room=0), dict(room=31),                        # too near the start, or too little loaded
], ids=str)
def test_where_the_player_refuses_a_long_jump_the_key_keeps_its_own(case):
    assert [posted(b, back, **case) for b in (2, 4) for back in (0, 1)] == [2, 2, 4, 4]


def test_the_limits_themselves_are_long_jumps():
    assert posted(2, tempo=8000) == 32
    assert [posted(b, room=32) for b in (2, 4)] == [32, 4]
    assert [posted(b, room=63) for b in (2, 4)] == [32, 4]
    assert posted(4, room=64) == 64


@pytest.fixture(scope='module')
def stock():
    with open(REAL_MAIN, 'rb') as f:
        return f.read()


@needs_main
def test_the_real_main_takes_it_at_the_post_and_keeps_its_table(stock):
    report = {}
    out = MAIN.patch(stock, ['beatjumplong'], report=report)
    assert report['beatjumplong'] == ('applied', '')
    changed = [BASE + k for k in range(len(stock)) if stock[k] != out[k]]
    below = [a for a in changed if a < 0x08110000]
    assert not below                                    # the beat counts at 0x080EA3D4 among them
    code = [a for a in changed if a >= 0x08200000]
    assert code and SITE <= min(code) and max(code) < SITE + 14


@needs_main
def test_a_patched_image_is_recognised(stock):
    once = MAIN.patch(stock, ['beatjumplong'])
    report = {}
    assert MAIN.patch(once, ['beatjumplong'], report=report) == once
    assert report['beatjumplong'] == ('present', '')
