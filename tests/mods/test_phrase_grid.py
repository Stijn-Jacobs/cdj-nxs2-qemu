# SPDX-License-Identifier: GPL-2.0-or-later
"""The phrase_grid display routines, executed on the SH-2A interpreter with a
model of the display's grid block, hot cues and drawing calls."""
import struct

import pytest

import patch_gui
from sh2a import Memory, Sh2a

CODE, STACK, CANVAS = 0x1C300000, 0x1C3F0800, 0x1C200000
GRID, CUES, LENGTH, CONTEXT = 0x0E5BC26C, 0x0E604F10, 0xFFF88074, 0x1C041C18
SET_PEN, FILL_RECT, LETTER = 0x0E505A2E, 0x0E507AB8, 0x1C002B4C
REDRAW = 0x0E592D8C
WHITE, BLUES = 0xFFFFFFFF, [0x003CFFFF, 0x002DBFFF, 0x001E80FF, 0x000F40FF]
GREEN, RED = 0x07E0, 0xF800
ROW = 768 * 2


def blob(name):
    with open(patch_gui.blob_path(name), 'rb') as f:
        return f.read()


def grid(count, offset=0, first_bar=1, ms=500):
    beats = b''.join(struct.pack('>II', i * ms, (i + first_bar - 1) % 4 + 1) for i in range(count))
    return struct.pack('>IhhII', 0, offset, 0, 0, count) + beats


def display(name, beats=b'', cue_a=None, length=0, data=()):
    mem = Memory()
    code = blob(name)
    if name == 'gridtick':
        code = code[:-4] + struct.pack('>I', CANVAS)
    mem.add(CODE, code)
    mem.add(STACK - 0x800, bytes(0x1000))
    mem.add(GRID, beats or grid(0))
    mem.add(CUES, bytes(20) + struct.pack('>II', cue_a is not None, cue_a or 0) + bytes(4))
    mem.add(LENGTH, struct.pack('>I', length))
    mem.add(CONTEXT, struct.pack('>I', 0xC0C0))
    for base, content in data:
        mem.add(base, content)
    cpu = Sh2a(mem)
    cpu.r[15] = STACK
    return mem, cpu


def drawn(mem, cpu):
    """Runs the routine; its rectangles as (x, y, w, h, colour), and letters."""
    kept = cpu.r[8:16]
    shapes, pen, pc = [], None, CODE
    while pc != Sh2a.RET:
        if pc == SET_PEN:
            assert cpu.r[4:6] == [0xC0C0, 1]
            pen = mem.u32(cpu.r[15])
        elif pc == FILL_RECT:
            assert cpu.r[4] == 0xC0C0
            shapes.append(struct.unpack('>IIHH', mem.read(cpu.r[5], 12)) + (pen,))
        elif pc == LETTER:
            shapes.append(('letter',) + tuple(cpu.r[5:8]))
        else:
            pc = cpu.step(pc)
            continue
        cpu.r[0:8] = [0xDEAD0000 + k for k in range(8)]
        pc = cpu.pr
    assert cpu.r[8:16] == kept
    return shapes


def tick(position, beats, cue_a=None, zoom=1, column=5):
    """The colour of the tick drawn at a column of the zoomed waveform."""
    mem, cpu = display('gridtick', beats, cue_a, data=[(CANVAS, bytes(ROW * 12))])
    cpu.r[4:7] = [column, position, zoom]
    # the call site pushes the renderer's own return address
    cpu.r[15] -= 4
    mem.put32(cpu.r[15], 0x5000)
    kept = cpu.r[8:15]
    assert cpu.run(CODE, Sh2a.RET) == Sh2a.RET
    assert cpu.pr == 0x5000 and cpu.r[15] == STACK and cpu.r[8:15] == kept
    words = struct.unpack('>%dH' % (ROW // 2 * 12), mem.read(CANVAS, ROW * 12))
    colour = words[column]
    assert words == tuple(colour if i % (ROW // 2) == column else 0 for i in range(len(words)))
    return colour


def at(beat, ms=500):
    return beat * ms * 150 // 1000


def test_a_phrase_starts_every_32_beats_from_the_first_downbeat():
    beats = grid(200)
    assert [b for b in range(0, 200, 4) if tick(at(b), beats) == GREEN] == [0, 32, 64, 96, 128, 160, 192]
    beats = grid(200, first_bar=3)                          # the grid starts on the third beat of a bar
    assert [b for b in range(2, 200, 4) if tick(at(b), beats) == GREEN] == [2, 34, 66, 98, 130, 162, 194]


def test_phrases_are_counted_from_hot_cue_a():
    beats = grid(200)
    assert [b for b in range(0, 200, 4) if tick(at(b), beats, at(16)) == GREEN] == [16, 48, 80, 112, 144, 176]
    assert tick(at(0), beats, at(16)) == RED                # before it
    assert tick(at(32), beats, at(500)) == GREEN            # past the grid's end: as without it


def strip(beats, length, cue_a=None):
    return drawn(*display('gridstrip', beats, cue_a, length))


def test_the_strip_has_a_marker_and_a_band_for_every_phrase():
    shapes = strip(grid(128), at(128))
    marks = [s[0] for s in shapes if s[4] == WHITE]
    bands = [s for s in shapes if s[4] != WHITE]
    assert marks == [9, 159, 309, 459]
    assert [(x, w) for x, _, w, _, _ in bands] == [(10, 149), (160, 149), (310, 149), (460, 149)]
    assert [s[4] for s in bands] == BLUES
    assert all((y, h) == (60, 8) for _, y, _, h, _ in shapes)


def test_the_strip_counts_from_hot_cue_a():
    assert [s[0] for s in strip(grid(128), at(128), at(16)) if s[4] == WHITE] == [84, 234, 384, 534]


def test_a_beat_before_the_track_has_no_marker():
    assert [s[0] for s in strip(grid(128, offset=-100), at(128)) if s[4] == WHITE] == [158, 308, 458]


@pytest.mark.parametrize('seconds, marks', [(200, 3), (59, 0), (16 * 60, 0)])
def test_a_track_without_a_grid_keeps_its_minute_markers(seconds, marks):
    shapes = strip(grid(0), seconds * 150)
    assert shapes == [(9 + (k + 1) * (36000 // seconds), 60, 1, 8, WHITE) for k in range(marks)]


def test_no_track_draws_nothing():
    assert strip(grid(0), 0) == []


def tag(y, shown=1):
    cue = 0x1C400000
    mem, cpu = display('gridtag', data=[(cue, struct.pack('>II', 0, 200))])
    cpu.r[2], cpu.r[13], cpu.r[14] = shown, cue, y
    mem.put32(STACK, 0x11223344)                            # the cue's colour
    mem.put32(STACK + 4, 196)                               # x
    mem.put32(STACK + 32, 77)                               # the letter's image
    return drawn(mem, cpu)


def test_the_top_tag_is_the_firmwares_and_the_bottom_one_a_bar_under_the_markers():
    assert tag(0) == [(196, 0, 12, 10, 0xFF), (197, 0, 11, 10, 0x11223344), ('letter', 204, 0, 77)]
    assert tag(60) == [(196, 68, 12, 2, 0x11223344)]
    assert tag(60, shown=0) == []


def test_a_new_grid_asks_for_the_strip_again():
    mem, cpu = display('gridnew', data=[(REDRAW, bytes(4))])
    cpu.run(CODE, Sh2a.RET)
    assert mem.u32(REDRAW) == 1
