# SPDX-License-Identifier: GPL-2.0-or-later
"""The beat_jump MAIN mod of the CDJ-2000NXS: beatjump on the UI task's copy of
the key state takes the arrow keys away while QUANTIZE is held and asks for the
jump, and beatjumpsend on the DSP link task works the distance out from the
beat grid and leaves the DSP's relative jump in the link block. Both run here
on the interpreter of test_main_phrase; where the real 1.44 MAIN is extracted,
both sites and every address they import are found in it."""
import os
import struct

import pytest

import patch_image
import routines
import sigfind
from players.cdj2000nxs import firmware as nxs
from test_main_phrase import RET, STACK, Sh4
from helpers import mod_row

MAIN = patch_image.IMAGES['main']

MODEL = 'cdj2000nxs'
BEAT_JUMP = routines.mod_patch('beat_jump', MODEL)

CODE = 0x04200000
SAVED = STACK - 0x100
KEYS = 0x04E3504C
KEYS_BEFORE = 0x051E2204
WORK = 0x040FFFE0
LOOPING = 0x0491B845
GET_QUANTIZE, SET_QUANTIZE, CHANGED = 0x042A0A3E, 0x042A0A32, 0x04256DB2
SEND = 0x041C72C6
LINK, DECK, TRACK, GRID = 0x04A00000, 0x04A10000, 0x04A20000, 0x04A30000
NONE = 0xFFFFFFFF               # the erased word the hand-over starts from

ARROWS = {(0, 0x10): -4, (0, 0x08): 4, (1, 0x40): -8, (1, 0x20): 8,
          (2, 0x01): -16, (1, 0x80): 16, (2, 0x04): -32, (2, 0x02): 32}
OTHERS = bytes([0xE7, 0x1F, 0xF8, 0xFF])        # every other bit of the first four bytes

REAL_MAIN = os.path.join(os.path.dirname(__file__), '..', '..', '..', 'extract', MODEL, 'main_unpacked.bin')
needs_main = pytest.mark.skipif(not os.path.exists(REAL_MAIN), reason='extract/%s not present' % MODEL)


class Cpu(Sh4):
    """The interpreter with the instructions only these two routines use."""

    mach = 0

    def step_op(self, op, pc):
        r, n, m = self.r, op >> 8 & 15, op >> 4 & 15
        if op & 0xF000 == 0x9000:
            r[n] = self.s16(pc + 4 + (op & 0xFF) * 2)
        elif op & 0xF00F == 0x000E:
            r[n] = self.u32((r[0] + r[m]) & NONE)
        elif op & 0xF0FF == 0x0063:
            r[0] = self.u32(r[n])
        elif op & 0xF0FF == 0x0073:
            self.put32(r[n], r[0])
            self.t = 1
        elif op & 0xF0FF == 0x0029:
            r[n] = int(self.t)
        elif op & 0xF00F == 0x200E:
            self.macl = (r[n] & 0xFFFF) * (r[m] & 0xFFFF)
        elif op & 0xF00F == 0x3005:
            self.mach, self.macl = divmod(r[n] * r[m], 1 << 32)
        elif op & 0xF0FF == 0x000A:
            r[n] = self.mach
        elif op & 0xF00F == 0x6007:
            r[n] = ~r[m] & NONE
        elif op & 0xF00F == 0x600B:
            r[n] = -r[m] & NONE
        elif op & 0xFF00 == 0x8D00:
            taken = self.t
            self.delay(pc)
            return pc + 4 + ((op & 0xFF) - (0x100 if op & 0x80 else 0)) * 2 if taken else pc + 4
        else:
            return super().step_op(op, pc)
        return pc + 2


def hook(cpu, name, r0, link=0):
    """Run a routine the way the shared trampoline calls it; the T it leaves."""
    with open(routines.blob('main', name, MODEL), 'rb') as f:
        cpu.write(CODE, f.read())
    saved = [r0, 1, 2, 3, 4, 5, 6, 7]
    cpu.write(SAVED, struct.pack('<8I', *saved))
    cpu.r[4], cpu.r[5], cpu.r[15], cpu.pr = SAVED, SAVED + 32, STACK - 0x200, RET
    kept = [0x80000000 + k for k in range(8, 15)]
    kept[2] = link or kept[2]
    cpu.r[8:15] = kept
    cpu.run(CODE)
    assert cpu.r[8:16] == kept + [STACK - 0x200]
    assert list(struct.unpack('<8I', cpu.read(SAVED, 32))) == saved
    return cpu.t


# -- registry ---------------------------------------------------------------------

def test_the_registry_row_enables_all_three_parts_and_is_off_by_default():
    row = mod_row('beat_jump')
    assert row.env.split('+') == ['CDJ_MAIN_BEATJUMP', 'CDJ_MAIN_BEATJUMPSEND', 'CDJ_MAIN_BEATJUMPREACH']
    assert (row.on, row.off, row.default, row.models) == ('1', '0', 'off', MODEL)


def test_the_reach_is_two_constants_of_the_dsp_program():
    def mvk(raw):                       # the value of a C6x mvk .S
        return struct.unpack('<h', struct.pack('<H', struct.unpack('<I', raw)[0] >> 7 & 0xFFFF))[0]
    edits = BEAT_JUMP.MODS['beatjumpreach'].edits
    assert [(mvk(e.old), mvk(e.new)) for e in edits] == [(-600, -6600), (600, 6600)]
    for e in edits:
        old, new = (struct.unpack('<I', raw)[0] & ~(0xFFFF << 7) for raw in (e.old, e.new))
        assert old == new


# -- the keys ----------------------------------------------------------------------

class Panel:
    def __init__(self, quantize=1):
        self.cpu = cpu = Cpu()
        cpu.write(WORK, b'\xff' * 32)
        self.quantize, self.calls, self.held = quantize, [], False
        cpu.stubs[GET_QUANTIZE] = lambda c: c.r.__setitem__(0, self.quantize)
        cpu.stubs[SET_QUANTIZE] = self.set
        cpu.stubs[CHANGED] = lambda c: self.calls.append(('changed', c.r[4]))

    def set(self, cpu):
        self.quantize = cpu.r[4]
        self.calls.append(('set', cpu.r[4]))

    def pass_(self, *down, quantize=False, others=b'\0\0\0\0'):
        """One pass with these keys down; the first four bytes of key state the task gets."""
        if quantize and not self.held:
            self.quantize ^= 1          # what the key's own handler does
        self.held = quantize
        state = bytearray(others + bytes([0, 0, 0, 0x80 if quantize else 0]))
        for at, bit in down:
            state[at] |= bit
        for t in (1, 0):                # the task copies the state again before every pass
            self.cpu.write(KEYS, bytes(state))
            assert hook(self.cpu, 'beatjump', t) == t
        return self.cpu.read(KEYS, 4)

    def asked(self):
        beats = self.cpu.u32(WORK)
        self.cpu.put32(WORK, NONE)
        return None if beats == NONE else beats - (1 << 32 if beats >> 31 else 0)


@pytest.mark.parametrize('key', ARROWS)
def test_without_quantize_every_key_passes(key):
    panel = Panel()
    panel.pass_()
    assert panel.pass_(key, others=OTHERS)[key[0]] & key[1]
    assert panel.asked() is None and panel.calls == [] and panel.quantize == 1


@pytest.mark.parametrize('key, beats', ARROWS.items())
def test_with_quantize_held_an_arrow_asks_once_and_is_not_seen(key, beats):
    panel = Panel()
    panel.pass_()
    panel.pass_(quantize=True)
    assert panel.asked() is None
    assert panel.pass_(key, quantize=True, others=OTHERS) == OTHERS
    assert panel.asked() == beats
    assert panel.pass_(key, quantize=True) == bytes(4)
    assert panel.asked() is None
    panel.pass_(quantize=True)
    panel.pass_(key, quantize=True)
    assert panel.asked() == beats


@pytest.mark.parametrize('was', [0, 1])
def test_a_jump_puts_quantize_back_to_what_it_was(was):
    panel = Panel(quantize=was)
    panel.pass_()
    panel.pass_(quantize=True)
    assert panel.quantize == 1 - was
    panel.pass_((0, 8), quantize=True)
    assert panel.quantize == was and panel.calls == [('set', was), ('changed', 0x40)]
    panel.pass_(quantize=True)
    panel.pass_((0, 8), quantize=True)
    panel.pass_()
    assert panel.quantize == was and len(panel.calls) == 2


def test_quantize_and_an_arrow_in_one_pass_still_put_quantize_back():
    panel = Panel(quantize=1)
    panel.pass_()
    panel.held = True                   # the key's own handler comes after the copy
    assert panel.pass_((0, 8), quantize=True) == bytes(4) and panel.asked() == 4
    panel.quantize = 0
    panel.pass_()
    assert panel.quantize == 1 and panel.calls == [('set', 1), ('changed', 0x40)]
    panel.pass_(quantize=True)
    panel.pass_()
    assert panel.quantize == 0 and len(panel.calls) == 2


@pytest.mark.parametrize('quantize, looping, kept', [(True, 0, 0x8007E018), (False, 0, 0x80000000), (True, 1, 0x80000000)])
def test_the_receive_task_finds_the_arrows_already_down_while_quantize_is_held(quantize, looping, kept):
    panel = Panel()
    panel.cpu.write(LOOPING, bytes([looping]))
    panel.cpu.put32(KEYS_BEFORE, 0x80000000)
    panel.pass_(quantize=quantize)
    assert panel.cpu.u32(KEYS_BEFORE) == kept


def test_the_keys_are_the_players_own_while_a_loop_plays():
    panel = Panel()
    panel.pass_()
    panel.cpu.write(LOOPING, b'\x01')
    panel.pass_(quantize=True)
    assert panel.pass_((0, 8), quantize=True) == bytes([8, 0, 0, 0])
    assert panel.asked() is None and panel.calls == []


def test_quantize_alone_still_switches():
    panel = Panel(quantize=1)
    panel.pass_()
    panel.pass_(quantize=True)
    panel.pass_()
    assert panel.quantize == 0 and panel.calls == []


def test_an_arrow_held_past_quantize_stays_unseen_until_it_is_let_go():
    panel = Panel()
    panel.pass_()
    panel.pass_(quantize=True)
    panel.pass_((0, 8), quantize=True)
    assert panel.pass_((0, 8)) == bytes(4)
    panel.pass_()
    assert panel.pass_((0, 8)) == bytes([8, 0, 0, 0])


def test_an_arrow_already_down_is_left_to_the_player():
    panel = Panel()
    panel.pass_()
    panel.pass_((1, 0x20))
    assert panel.pass_((1, 0x20), quantize=True) == bytes([0, 0x20, 0, 0])
    assert panel.asked() is None


# -- the jump ----------------------------------------------------------------------

def jump(beats, at=100, grid=None, behind=1500, ahead=1500, asked=0, playing=2, command=0):
    """The link block's command words after a pass, and the beats still asked for."""
    grid = [500 + 469 * k for k in range(400)] if grid is None else grid
    cpu = Cpu()
    cpu.put32(WORK, beats)
    for a, v in ((LINK, asked), (LINK + 4, playing), (LINK + 0x24, command), (LINK + 0xA0, TRACK),
                 (TRACK + 0x120, GRID if grid else 0), (GRID + 4, len(grid)),
                 (DECK + 0x2F0, at), (DECK + 0x2B4, behind), (DECK + 0x2B8, ahead), (SAVED + 32 + 0xD4, DECK)):
        cpu.put32(a, v)
    for k, ms in enumerate(grid):
        cpu.put32(GRID + 0x14 + 16 * k + 4, ms)
    assert hook(cpu, 'beatjumpsend', 1, LINK) == 1
    return struct.unpack('<6I', cpu.read(LINK + 0x24, 24)), cpu.u32(WORK)


@pytest.mark.parametrize('beats', sorted(ARROWS.values()))
def test_the_distance_is_the_time_between_the_two_beats(beats):
    (command, back, samples, frames, *rest), left = jump(beats)
    assert (command, back, rest, left) == (8, int(beats < 0), [0, 0], NONE)
    assert samples < 294
    assert abs(frames * 294 + samples - abs(beats) * 469 * 44.1) <= 1


def test_a_grid_that_changes_tempo_is_followed():
    grid = [0, 500, 1000, 1500, 2000, 2300, 2600, 2900, 3200]
    (_, _, samples, frames, *_), _ = jump(4, at=2, grid=grid)
    assert abs(frames * 294 + samples - 1600 * 44.1) <= 1


@pytest.mark.parametrize('case', [
    dict(grid=[]), dict(at=NONE), dict(at=2, beats=-4), dict(at=398), dict(playing=0), dict(asked=1),
    dict(ahead=150), dict(behind=140, beats=-4)])
def test_no_jump_without_a_grid_off_its_ends_when_stopped_or_out_of_the_ring(case):
    case = dict(case)
    words, left = jump(case.pop('beats', 4), **case)
    assert words == (0,) * 6 and left == NONE


def test_a_jump_waits_for_the_command_under_way():
    words, left = jump(4, command=5)
    assert words == (5, 0, 0, 0, 0, 0) and left == 4


def test_a_jump_the_dsp_never_takes_is_withdrawn():
    cpu, sent = Cpu(), []
    cpu.stubs[SEND] = lambda c: sent.append((n, *c.r[4:8], c.u32(c.r[15]), c.u32(c.r[15] + 4)))
    cpu.put32(WORK, NONE)
    cpu.put32(LINK + 0x24, 8)
    for n in range(300):
        cpu.put32(LINK + 0x0C, int(n < 150 and cpu.u32(LINK + 0x24) == 8))
        hook(cpu, 'beatjumpsend', 1, LINK)
    assert sent == [(99, 8, 0, 0, 0, 0, 0), (104, 0, 0, 0, 0, 0, 0)]
    assert cpu.u32(LINK + 0x24) == cpu.u32(LINK + 0x0C) == 0


def test_a_pass_without_a_jump_touches_nothing():
    words, left = jump(NONE)
    assert words == (0,) * 6 and left == NONE


# -- the real image ----------------------------------------------------------------

@needs_main
def test_real_main_has_each_site_and_import_where_the_design_puts_it():
    with open(REAL_MAIN, 'rb') as f:
        data = f.read()
    img = sigfind.Image(nxs.MAIN_PROFILE, data)
    for name, at in (('beatjump', 0x042ED06C), ('beatjumpsend', 0x041C18B0)):
        mod = BEAT_JUMP.MODS[name]
        assert img.addr_of(sigfind.find_sig(img, mod) + 2 * mod.start) == at
        for stock, source in mod.imports:
            assert sigfind.import_value(img, source) == stock
    report = {}
    out = MAIN.patch(data, list(BEAT_JUMP.MODS), MODEL, report)
    assert {name: how for name, (how, _) in report.items()} == dict.fromkeys(BEAT_JUMP.MODS, 'applied')
    assert out[0xE770 + 0x324C:0xE770 + 0x3254] == bytes.fromhex('2b1c730228e48c01')
