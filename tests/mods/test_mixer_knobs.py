# SPDX-License-Identifier: GPL-2.0-or-later
"""The XDJ-XZ mixer MCU's knobs routine (mixer_knobs.s), executed: it runs on
an SH-2A interpreter against made-up tables of knob values, and what a player
would make of the four words of each frame is held against the table. With the
player's own MIXER.bin the whole frame builder is run, as it is and patched."""
import os
import random
import struct

import pytest

import patch_image
import patch_update
import routines
import sigfind
import sigpatch
from helpers import path
from players.xdjxz import firmware as xz
from sh2a import Memory, Sh2a

REAL = path('extract', 'xdjxz', 'MIXER.bin')
MODEL = 'xdjxz'
KNOBS = 47
COLOR_FX = KNOBS         # its type goes as one knob more
COLOR_FX_AT = 0xA9       # and is there from the table on
WORDS = (2, 22, 42, 50)
FRAME, CODE, STACK, TABLE, VERSIONS, LAST = 0x3C200200, 0x1C13B000, 0x1C1F0000, 0xFFF86770, 0xFFF868C8, 0x1C096EDA
MIXER = patch_image.IMAGES['mixer']


def blob():
    with open(routines.blob('mixer', 'knobs', MODEL), 'rb') as f:
        return f.read()


class Mixer:
    """The routine as the frame builder calls it, and a player that keeps the
    last value it was sent of every knob."""

    def __init__(self, code=None):
        self.mem = Memory()
        self.mem.add(FRAME, b'\0' * 0x40)
        self.mem.add(CODE, code or blob()[:-4] + struct.pack('>I', LAST))
        self.mem.add(STACK - 0x100, b'\0' * 0x100)
        self.mem.add(TABLE, b'\0' * (COLOR_FX_AT + 1))
        self.mem.add(VERSIONS, bytes(range(12)))
        self.mem.add(LAST, b'\x12\x34')
        self.known = {}

    def set(self, values):
        for knob, value in values.items():
            self.mem.write(TABLE + 2 * knob, struct.pack('>H', value))

    def frame(self):
        """Runs the routine once; [(knob, value)] of the frame's words."""
        cpu = Sh2a(self.mem)
        kept = list(range(0x100, 0x107)) + [STACK]
        cpu.r = [0] * 3 + [FRAME + 24, VERSIONS] + [0] * 3 + kept
        cpu.r[15] -= 4
        self.mem.put32(cpu.r[15], Sh2a.RET)     # the call pushed the builder's pr
        cpu.pr = 0xDEAD0000
        cpu.run(CODE, Sh2a.RET, limit=3000)
        assert cpu.r[8:] == kept
        words = [self.mem.u16(FRAME + at) for at in WORDS]
        sent = [((w >> 10) - 1, w & 0x3FF) for w in words]
        self.known.update(sent)
        return sent


def test_every_knob_arrives_and_keeps_its_place():
    mixer = Mixer()
    values = {knob: 1023 - 20 * knob for knob in range(KNOBS)}
    mixer.set(values)
    for _ in range(24):
        mixer.frame()
    assert mixer.known == {**values, COLOR_FX: 0}


def test_a_player_that_starts_later_gets_every_knob_in_twelve_frames():
    mixer = Mixer()
    mixer.set({knob: 7 * knob for knob in range(KNOBS)})
    for _ in range(50):
        mixer.frame()
    mixer.known = {}
    for _ in range(12):
        mixer.frame()
    assert mixer.known == {**{knob: 7 * knob for knob in range(KNOBS)}, COLOR_FX: 0}


def test_up_to_four_moving_knobs_are_in_every_frame():
    mixer = Mixer()
    for _ in range(30):
        mixer.frame()
    for step in range(1, 100):
        moved = {3: 5 * step, 22: 1000 - 5 * step, 24: 9 * step, 46: 3 * step}
        mixer.set(moved)
        assert dict(mixer.frame()) == moved


def test_more_than_four_moving_knobs_take_turns():
    mixer = Mixer()
    for _ in range(30):
        mixer.frame()
    moving, count = range(5, 15), dict.fromkeys(range(5, 15), 0)
    for step in range(1, 101):
        mixer.set({knob: 10 * step for knob in moving})
        for knob, _ in mixer.frame():
            count[knob] += 1
    assert set(count.values()) == {40}          # four words of a hundred frames, shared by ten


def test_a_knob_that_flickers_does_not_hold_up_one_that_moves():
    mixer = Mixer()
    mixer.set({knob: 500 for knob in range(KNOBS)})
    for _ in range(30):
        mixer.frame()
    rng = random.Random(1)
    for step in range(1, 60):
        mixer.set({knob: 500 + rng.choice((0, 1)) for knob in range(KNOBS)})
        mixer.set({30: 500 + 8 * step})
        assert (30, 500 + 8 * step) in mixer.frame()


def test_a_change_of_one_arrives_with_the_round():
    mixer = Mixer()
    mixer.set({knob: 512 for knob in range(KNOBS)})
    for _ in range(30):
        mixer.frame()
    mixer.set({17: 513})
    for _ in range(12):
        mixer.frame()
    assert mixer.known[17] == 513


def test_the_type_of_the_colour_effect_arrives_with_the_round():
    mixer = Mixer()
    for color in (6, 0, 1):
        mixer.mem.write(TABLE + COLOR_FX_AT, bytes([color]))
        for _ in range(12):
            mixer.frame()
        assert mixer.known[COLOR_FX] == color


def test_what_the_builder_had_left_to_do_is_done_and_nothing_else_written():
    mixer = Mixer()
    before = mixer.mem.read(FRAME, 0x40)
    mixer.frame()
    after = mixer.mem.read(FRAME, 0x40)
    assert after[44:48] == bytes(range(8, 12)) and after[48:50] == b'\x12\x34'
    ours = {at + k for at in WORDS + (44, 46, 48) for k in (0, 1)}
    assert all(after[k] == before[k] for k in range(0x40) if k not in ours)


def image():
    """A mixer flash with the builder's end in it, whose first free room after
    the RAM segments' source is another segment's."""
    p, mod = xz.MIXER_PROFILE, MIXER.mods_for(MODEL)['knobs']
    d = bytearray(b'\xff' * 0x30000)
    table = [(0, 0, 0)] * p.loadtab_n
    table[4] = (0x1C000000, 0x200D0, 0x400)
    table[7] = (0x1C000400, 0x100, 0)
    table[8] = (0x3C180000, 0x204D0, 0x40)
    for k, rec in enumerate(table):
        struct.pack_into('>III', d, p.loadtab_off + 12 * k, *rec)
    d[0x200D0:0x20510] = b'\x00\x09' * 0x220
    anchor = mod.imports[0][1]
    struct.pack_into('>10H', d, 0x200D0, *anchor.sig)
    struct.pack_into('>H', d, 0x200D0 + 16, 0xD503)
    struct.pack_into('>I', d, 0x200D0 + 32, TABLE + 0x6A)
    struct.pack_into('>15H', d, 0x20162, *mod.sig)
    struct.pack_into('>I', d, 0x20214, LAST)
    return bytes(d)


def test_the_routine_goes_behind_the_last_segment_and_is_loaded_by_a_new_record(capsys):
    stock, report = image(), {}
    out = MIXER.patch(stock, ['knobs'], MODEL, report)
    assert report['knobs'][0] == 'applied', report
    assert struct.unpack_from('>III', out, 0x20010) == (0x1C001000, 0x20510, (len(blob()) + 15) & ~15)
    placed = out[0x20510:0x20510 + len(blob())]
    assert placed == blob()[:-4] + struct.pack('>I', LAST)
    assert sum(a != b for a, b in zip(stock[:0x20510], out[:0x20510])) <= 12 + 16
    again = {}
    assert MIXER.patch(out, ['knobs'], MODEL, again) == out
    assert again['knobs'][0] == 'present'


def test_the_routine_stays_clear_of_a_pool_that_outgrows_its_room(capsys):
    """The firmware's own USB MIDI pool runs past the zero-filled area, and
    writes its list of free blocks there."""
    d = bytearray(image())
    struct.pack_into('>III', d, 0x100, 0x80, 0x20C, 0x1C0004F0)         # blocks, bytes a block, address
    struct.pack_into('>III', d, 0x10C, 0x80, 0x8000, 0x1C0004F0)        # no pool: it ends outside the RAM
    out = MIXER.patch(bytes(d), ['knobs'], MODEL)
    assert struct.unpack_from('>I', out, 0x20010)[0] == 0x1C011000


def test_the_routine_can_be_taken_out_again(capsys):
    stock = image()
    out = MIXER.patch(stock, ['knobs'], MODEL)
    assert out != stock and MIXER.unpatched(out, MODEL) == stock
    assert MIXER.unpatched(stock, MODEL) == stock
    for at in (0x20520, 0x2017C, 0x20018):      # in the routine, at its call, in its record
        changed = bytearray(out)
        changed[at] ^= 1
        assert MIXER.unpatched(bytes(changed), MODEL) != stock


def test_no_update_with_it_is_made_before_it_is_proven(monkeypatch):
    import modelfw
    monkeypatch.delenv('CDJ_PATCH_WITHHELD', raising=False)
    assert modelfw.no_update(MODEL) == modelfw.NO_UPDATE['unproven']
    monkeypatch.setenv('CDJ_PATCH_WITHHELD', '1')
    assert modelfw.no_update(MODEL) is None


def test_neither_the_page_nor_the_command_offers_the_players_update(monkeypatch, tmp_path):
    import modelfw
    import patch_linux
    from launcher import model
    from scripts.web import export_mods
    monkeypatch.delenv('CDJ_PATCH_WITHHELD', raising=False)
    # what keeps it shut: the profile, and the option's own line should that go
    assert model.load(MODEL).update_closed == 'unproven' and model.load(MODEL).update_room is None
    assert patch_linux.withheld('mixer_knobs') and not patch_linux.mods_for(MODEL)
    page = export_mods.manifest()
    assert MODEL not in page['players'] and not [
        row for player in page['players'].values() for row in player['mods'] if row['id'] == 'mixer_knobs']
    assert ['XDJ-XZ'] in [group['titles'] for group in page['elsewhere']]
    shown = export_mods.page_with_players('<div class="player-list"></div><p class="quiet" id="elsewhere"></p>', page)
    assert 'value="xdjrx3"' in shown and 'value="xdjxz"' not in shown
    for asked in (['set_recorder'], ['set_recorder', 'mixer_knobs'], ['mixer_knobs'], ['set_recorder', '--without', 'mixer_knobs']):
        (tmp_path / 'in.UPD').write_bytes(b'whatever is in it')
        monkeypatch.setattr(patch_update.sys, 'argv', ['patch_update.py', '--model', MODEL, str(tmp_path / 'in.UPD'),
                                                       str(tmp_path / 'out.UPD'), *asked])
        with pytest.raises(SystemExit) as refused:
            patch_update.main()
        assert modelfw.NO_UPDATE['unproven'] % 'XDJ-XZ' in str(refused.value)
        assert not (tmp_path / 'out.UPD').exists()


@pytest.mark.skipif(not os.path.exists(REAL), reason='the XDJ-XZ\'s MIXER.bin is not set up')
def test_the_real_frame_builder_makes_the_same_frame_but_for_the_four_words(capsys):
    with open(REAL, 'rb') as f:
        stock = f.read()
    report = {}
    patched = MIXER.patch(stock, ['knobs'], MODEL, report)
    assert report['knobs'][0] == 'applied', report
    rng, ram, frames = random.Random(2), bytes(random.Random(3).randrange(256) for _ in range(0x1800)), []
    values = [rng.randrange(1024) for _ in range(KNOBS)]
    for data in (stock, patched):
        img = sigfind.Image(xz.MIXER_PROFILE, data)
        mem = Memory()
        for _, dest, src, size in img.copies():
            if dest < 0xFFF80000:
                mem.add(dest, data[src:src + size])
        mem.add(0x1C123C00, ram[:0x200])
        mem.add(0xFFFE3800, ram[:0x100])         # the chip's ports
        mem.add(0xFFF86000, ram)
        mem.add(FRAME, b'\0' * 0x40)
        mem.add(STACK - 0x100, b'\0' * 0x100)
        for k, value in enumerate(values):
            mem.write(TABLE + 2 * k, struct.pack('>H', value))
        site = img.addr_of(sigfind.sig_hits(sigfind.Image(xz.MIXER_PROFILE, stock),
                                            MIXER.mods_for(MODEL)['knobs'].sig)[0])
        cpu = Sh2a(mem)
        cpu.r[4], cpu.r[15] = FRAME, STACK
        cpu.run(site - (0x1C013A62 - 0x1C013804), Sh2a.RET, limit=3000)
        assert cpu.r[15] == STACK
        frames.append(mem.read(FRAME, 0x40))
    ours = {at + k for at in WORDS for k in (0, 1)}
    assert [k for k in range(0x40) if frames[0][k] != frames[1][k]] == sorted(
        k for k in ours if frames[1][k])
    assert not any(frames[0][k] for k in ours)
    for n, at in enumerate(WORDS):
        assert struct.unpack_from('>H', frames[1], at)[0] == (n + 1) << 10 | values[n]
