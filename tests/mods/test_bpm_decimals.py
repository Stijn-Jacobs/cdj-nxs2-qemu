# SPDX-License-Identifier: GPL-2.0-or-later
"""The bpm_decimals routines: MAIN's hook, which puts the BPM to hundredths into
the word for the screen's brightness, and the display's two, which take it out
of the deck state and draw the readout, run on the interpreters of
test_main_phrase and sh2a against a model of the deck state and of the
readout's widgets."""
import os
import struct

import pytest

import patch_image
import routines
import sigfind
import sigpatch
from helpers import mod_row
from sh2a import Memory, Sh2a
from test_main_phrase import RET, STACK, Sh4

MAIN = patch_image.IMAGES['main']
GUI = patch_image.IMAGES['gui']

PATCH = routines.mod_patch('bpm_decimals', 'cdj2000nxs2')
EXTRACT = os.path.join(os.path.dirname(__file__), '..', '..', '..', 'extract')

# MAIN
CODE, SAVED = 0x08140000, STACK - 0x100
P = 0x0B568C7C                          # the BPM x 1000000
LIGHT = 0x10DC1540                      # the screen's brightness, percent
MACH, MACL = 0x5A5A5A5A, 0xA5A5A5A5

# the display
DRAW, TAKE = 0x1C300000, 0x1C300400
HEAD, BODY = 0x0E51869C, 0x0E5186AC
WIDGETS, SP = 0x0F700000, 0x1C3F0800
# Where the display takes in a message: the words its code loads, by the register they go to, the
# message's place in the buffer (in words), and the deck state at that place.
ARRIVAL, COPY, TRAMPOLINE = 0x0E5015F6, 0x0E50160A, 0x1C300800
LITERALS = {12: (0x0E501784, 0x0E592D64), 14: (0x0E501798, 0xFFF8AFEC), 4: (0x0E5017A0, 0xFFF88000), 13: (0x0E5017A4, 0x0E530BD8)}
PLACE = 3
STATE = 0xFFF8AFEC + 8 + 4 * PLACE
BPM_WORD, LIGHT_WORD = 0x68, 0x1D0      # in the deck state
CALLER = 0x0E51646E             # the dispatcher, past its call for a widget of the kind 0x0a
CHARACTERS = {'hundreds': (684, 24), 'tens': (709, 24), 'ones': (734, 24), 'point': (758, 8), 'small': (762, 16)}
WHITE, ORANGE = 0x0E000324, 0x0E00032B
IMAGE = 0x0A000000 - 0x0E000000             # a tag's top byte is the widget's kind: a group 0x0e, an image 0x0a
POINT, BLANK, BOX = 0x2B5, 0, 0x22E
NO_TRACK = 0xFFFFFFFF


class Cpu(Sh4):
    """test_main_phrase's interpreter with the few instructions more this
    routine uses."""

    def step_op(self, op, pc):
        r, n, m = self.r, op >> 8 & 15, op >> 4 & 15
        if op & 0xF000 == 0x9000:                               # mov.w @(disp,pc),Rn
            r[n] = self.s16(pc + 4 + (op & 0xFF) * 2)
        elif op & 0xF0FF == 0x4011:                             # cmp/pz
            self.t = int(not r[n] >> 31)
        elif op & 0xF00F == 0x600D:                             # extu.w
            r[n] = r[m] & 0xFFFF
        elif op & 0xF00F == 0x400D:                             # shld
            shift = r[m] - (1 << 32) if r[m] >> 31 else r[m]
            r[n] = r[n] << shift & 0xFFFFFFFF if shift >= 0 else r[n] >> -shift
        elif op & 0xF00F == 0x3005:                             # dmulu.l
            self.mach, self.macl = divmod(r[n] * r[m], 1 << 32)
        elif op & 0xF0FF == 0x000A:                             # sts mach
            r[n] = self.mach
        elif op & 0xF0FF == 0x400A:                             # lds mach
            self.mach = r[n]
        elif op & 0xF0FF == 0x401A:                             # lds macl
            self.macl = r[n]
        elif op & 0xF0FF == 0x4028:                             # shll16
            r[n] = r[n] << 16 & 0xFFFFFFFF
        elif op & 0xF0FF == 0x0063:                             # movli.l
            r[0], self.linked = self.u32(r[n]), True
        elif op & 0xF0FF == 0x0073:                             # movco.l
            if self.meanwhile is not None:                      # another task got in between
                self.put32(r[n], self.meanwhile)
                self.meanwhile, self.linked = None, False
            self.t = int(self.linked)
            if self.linked:
                self.put32(r[n], r[0])
        else:
            return super().step_op(op, pc)
        return pc + 2


def blob(image, name):
    with open(routines.blob(image, name), 'rb') as f:
        return f.read()


def light(millionths, word=80, meanwhile=None):
    """The brightness word after a pass of the Player at a BPM x 1000000, from
    `word`; `meanwhile` is what another task sets it to during the pass."""
    cpu = Cpu()
    cpu.write(CODE, blob('main', 'bpm100'))
    cpu.put32(P, millionths)
    cpu.put32(LIGHT, word)
    cpu.meanwhile = meanwhile
    cpu.r[4], cpu.r[5], cpu.r[15] = SAVED, STACK, STACK
    cpu.r[8:15] = kept = list(range(8, 15))
    cpu.mach, cpu.macl, cpu.pr = MACH, MACL, RET
    cpu.run(CODE)
    assert cpu.r[8:16] == kept + [STACK] and (cpu.mach, cpu.macl) == (MACH, MACL)
    return cpu.u32(LIGHT)


def tenths(millionths):
    """The firmware's BPM x 10."""
    return (millionths + 50000) // 100000


class Display:
    """The display with both routines in: the call at the head of "draw an
    image widget", and a readout of six widgets."""

    def __init__(self, group=WHITE, called=True):
        self.mem = mem = Memory()
        mem.add(DRAW, blob('gui', 'bpmdraw'))
        mem.add(TAKE, blob('gui', 'bpmtake'))
        mod = PATCH.MODS['bpmdraw']
        stock = struct.pack('>8H', *mod.sig[mod.start:mod.end])
        mem.add(HEAD, sigpatch.call_site(mod, HEAD, BODY, DRAW) if called else stock)
        mem.add(STATE, bytes(0x1FC))
        self.arrival()
        mem.add(SP - 0x800, bytes(0x1000))
        mem.add(WIDGETS, bytes(0x50 * 8))
        self.colour = int(group == ORANGE)
        self.group = self.widget(0, group, 0, 679, 104, BOX)
        self.box = self.widget(1, group + IMAGE - 1, self.group, 679, 104, BOX)
        self.at = {name: self.widget(2 + i, group + IMAGE - 2 - i, self.group, x, w, BLANK)
                   for i, (name, (x, w)) in enumerate(CHARACTERS.items())}

    def arrival(self):
        """The display's code from the load of the message's place to the copy, with the hook in."""
        mem, mod = self.mem, PATCH.MODS['bpmtake']
        code, site = bytearray(struct.pack('>12H', *mod.sig)), ARRIVAL + 2 * mod.start
        words = [LITERALS[op >> 8 & 15][1] for op in mod.sig[mod.start:mod.end] if op >> 12 == 0xD]
        code[2 * mod.start:2 * mod.end] = sigpatch.call_site(mod, site, ARRIVAL + 2 * mod.end, TRAMPOLINE, jump=True)
        mem.add(ARRIVAL, bytes(code))
        mem.add(TRAMPOLINE, sigpatch.trampoline(mod.sig[mod.start:mod.end], words, [TAKE], ARRIVAL + 2 * mod.end, TRAMPOLINE))
        for at, value in LITERALS.values():
            mem.add(at, struct.pack('>I', value))
        mem.add(LITERALS[12][1], struct.pack('>I', PLACE))

    def widget(self, n, tag, parent, x, width, image):
        at = WIDGETS + 0x50 * n
        self.mem.put32(at + 4, tag)
        self.mem.put32(at + 8, parent)
        self.mem.write(at + 0x18, struct.pack('>4H', x, 13, x + width - 1, 48))
        self.mem.put32(at + 0x44, image)
        return at

    def arrive(self, word, light):
        """A deck state with this BPM x 10 and brightness word; what the
        display's copy gets of the two."""
        mem, cpu = self.mem, Sh2a(self.mem)
        state = bytearray(range(1, 0xD5)) * 2
        struct.pack_into('>I', state, BPM_WORD, word)
        mem.write(STATE, bytes(state) + bytes(0x1FC - len(state)))
        mem.put32(STATE + LIGHT_WORD, light)
        before = bytearray(mem.read(STATE, 0x1FC))
        cpu.r[:] = [0xBAD0000 + k for k in range(15)] + [SP]
        cpu.run(ARRIVAL, COPY)
        # What the copy is called with is what the firmware's own code would have made.
        assert (cpu.r[5], cpu.r[6], cpu.r[4]) == (STATE, 0x1A8 // 4, LITERALS[4][1])
        assert cpu.r[8:16] == [0xBAD0008 + k for k in range(4)] + [LITERALS[12][1], LITERALS[13][1], LITERALS[14][1], SP]
        before[LIGHT_WORD:LIGHT_WORD + 2] = bytes(2)
        assert mem.read(STATE, 0x1FC) == before             # nothing else of the state moved
        self.firmware_sets(word)
        return mem.u32(STATE + LIGHT_WORD)

    def plays(self, millionths, before=None):
        """The state of a deck at this BPM x 1000000; `before` is the BPM the
        Player's last pass saw, when the tempo has moved since."""
        return self.arrive(tenths(millionths), light(millionths if before is None else before))

    def firmware_sets(self, word):
        """The images the firmware gives the readout for a BPM x 10."""
        digits = '    ' if word == NO_TRACK else '%3d%d' % divmod(word, 10)
        for name, digit in zip(('hundreds', 'tens', 'ones', 'small'), digits):
            first = (0x323 if name == 'small' else 0x30F) + self.colour
            self.mem.put32(self.at[name] + 0x44, BLANK if digit == ' ' else first + 2 * int(digit))
        self.mem.put32(self.at['point'] + 0x44, BLANK if digits.isspace() else POINT)

    def draw(self, widget):
        """[(x, right edge, image)] the firmware's function draws for a
        widget, called as the renderer calls it."""
        mem, cpu, out = self.mem, Sh2a(self.mem), []
        before = mem.read(WIDGETS, 0x50 * 8)
        cpu.r[:] = [0xBAD0000 + k for k in range(15)] + [SP]
        cpu.r[4:8] = args = [0xC0C0, widget, 6, 7]
        kept, cpu.pr, pc = cpu.r[8:16], CALLER, HEAD
        while pc != CALLER:
            if pc != BODY:
                pc = cpu.step(pc)
                continue
            # The body, with the frame its head makes: pushes under 156 bytes.
            assert cpu.r[5] == widget
            if widget not in self.at.values():
                assert cpu.r[4:8] == args
            left, _, right, _ = struct.unpack('>4H', mem.read(widget + 0x18, 8))
            out.append((left, right, mem.u32(widget + 0x44)))
            frame = cpu.r[15] + 156
            pc, cpu.r[14], cpu.r[13], cpu.r[12], cpu.r[11] = struct.unpack('>5I', mem.read(frame, 20))
            cpu.r[15] = frame + 20
            cpu.r[0:8] = [0xDEAD0000 + k for k in range(8)]
        assert cpu.r[8:16] == kept
        assert mem.read(WIDGETS, 0x50 * 8) == before            # as the firmware left them
        return out

    def readout(self):
        return [shape for name in self.at for shape in self.draw(self.at[name])]

    def text(self):
        """The readout as read from left to right."""
        said = ''
        for left, right, image in sorted(self.readout()):
            if image == POINT:
                said += '.'
            elif image != BLANK:
                n, colour = divmod(image - 0x30F, 2)
                assert colour == self.colour
                assert right - left == (23 if n < 10 else 15)
                assert (n >= 10) == ('.' in said)              # small after the point only
                said += str(n % 10)
        return said


# Every hundredth around the places where a digit comes, goes or is carried,
# and one in 37 of the rest.
HUNDREDTHS = sorted(set(range(1000, 20000, 37)) | set(range(1000, 1012)) | set(range(9985, 10015))
                    | set(range(12590, 12612)) | set(range(19980, 20000)))


@pytest.mark.parametrize('group', [WHITE, ORANGE])
def test_the_readout_shows_mains_bpm_to_two_decimals(group):
    display = Display(group)
    for hundredths in HUNDREDTHS:
        for millionths in (hundredths * 10000 - 5000, hundredths * 10000 + 4999):
            assert display.plays(millionths) == 80              # the brightness is the firmware's
            assert display.text() == '%d.%02d' % divmod(hundredths, 100)


@pytest.mark.parametrize('bpm, x', [(12605, [680, 697, 721, 744, 748, 763]), (9876, [697, 721, 744, 748, 763])])
def test_the_characters_stand_in_the_box_without_overlap(bpm, x):
    display = Display()
    display.plays(bpm * 10000)
    shapes = sorted(s for s in display.readout() if s[2])
    assert [left for left, _, _ in shapes] == x
    assert 679 <= shapes[0][0] and shapes[-1][1] < 679 + 104


def is_the_firmwares(display, text):
    return display.text() == text and [s[0] for s in display.readout()] == [x for x, _ in CHARACTERS.values()]


@pytest.mark.parametrize('bpm, text', [(20000, '200.0'), (20005, '200.1'), (30000, '300.0'), (995, '10.0')])
def test_a_bpm_without_room_keeps_the_firmwares_readout(bpm, text):
    display = Display()
    display.plays(bpm * 10000)
    assert is_the_firmwares(display, text)


def test_a_stock_main_gets_the_firmwares_readout():
    display = Display()
    display.plays(126050000)
    assert display.text() == '126.05'
    for _ in range(100):
        assert display.arrive(1261, 80) == 80
        assert display.text() == '126.05'                       # MAIN has just set its brightness again
    for _ in range(3):
        assert display.arrive(1261, 80) == 80
        assert is_the_firmwares(display, '126.1')
    fresh = Display()
    fresh.arrive(1261, 80)
    assert is_the_firmwares(fresh, '126.1')


def test_hundredths_kept_over_a_gap_are_not_another_tracks():
    display = Display()
    display.plays(126050000)
    display.arrive(1740, 80)
    assert is_the_firmwares(display, '174.0')


def test_no_track_shows_no_digits():
    display = Display()
    display.plays(126050000)
    display.arrive(NO_TRACK, light(126050000))                  # the BPM of the track before
    assert display.text() == ''


def test_hundredths_of_a_moving_tempo_are_shown_and_a_new_tracks_are_waited_for():
    display = Display()
    display.plays(126300000, before=126050000)
    assert display.text() == '126.05'
    display.plays(174000000, before=126050000)
    assert is_the_firmwares(display, '174.0')
    display.plays(99900000, before=100300000)                   # no hundreds digit to draw one with
    assert is_the_firmwares(display, '99.9')


def test_main_keeps_the_brightness_and_leaves_a_dimmed_screen_alone():
    for level in (0, 10, 23, 47, 81, 99):
        assert light(126050000, level) == 12605 << 16 | level
        assert light(126050000, 9999 << 16 | level) == 12605 << 16 | level
    assert light(126050000, 5) == 5
    assert light(0, 80) == 80                                   # no BPM yet


def test_a_brightness_set_during_the_pass_stays():
    assert light(126050000, 80, meanwhile=47) == 12605 << 16 | 47
    assert light(126050000, 80, meanwhile=5) == 5


def test_a_bpm_past_the_half_word_is_not_sent():
    assert light(327670000) == 32767 << 16 | 80
    assert light(327680000) == 80
    assert light(655360000) == 80


def test_a_half_that_is_marked_as_no_bpm_is_left_alone():
    assert light(126050000, 0x8123 << 16 | 80) == 0x8123 << 16 | 80
    assert light(126050000, 80, meanwhile=0x8123 << 16 | 80) == 0x8123 << 16 | 80


def test_every_other_widget_is_passed_on_as_it_came():
    display = Display()
    display.plays(126050000)
    assert display.draw(display.group) == [(679, 782, BOX)]
    assert display.draw(display.box) == [(679, 782, BOX)]
    display.mem.put32(display.group + 4, WHITE + 1)             # the digits of another group
    assert [s[0] for s in display.readout()] == [x for x, _ in CHARACTERS.values()]


def test_the_arrival_hook_alone_still_leaves_the_firmware_its_brightness():
    assert Display(called=False).plays(126050000) == 80


def test_the_mod_is_off_until_it_is_switched_on():
    row = mod_row('bpm_decimals')
    assert row.default == 'off' and row.models == 'cdj2000nxs2'
    assert sorted(row.env.split('+')) == ['CDJ_GUI_BPMDRAW', 'CDJ_GUI_BPMTAKE', 'CDJ_MAIN_BPM100']


REAL = [(MAIN, 'main_unpacked.bin'), (GUI, 'gui_unpacked.bin')]


@pytest.mark.parametrize('tool, image', REAL)
def test_the_places_and_imports_are_found_in_the_firmware(tool, image):
    path = os.path.join(EXTRACT, image)
    if not os.path.exists(path):
        pytest.skip('extract/%s not present' % image)
    with open(path, 'rb') as f:
        stock = f.read()
    img = sigfind.Image(tool.sets['cdj2000nxs2'].profile, stock)
    names = [n for n, mod in PATCH.MODS.items() if n in tool.names()]
    for name in names:
        mod = PATCH.MODS[name]
        assert len(sigfind.sig_hits(img, mod.sig)) == 1
        for value, source in mod.imports:
            assert sigfind.import_value(img, source) == value
    report = {}
    once = tool.patch(stock, names, report=report)
    assert {n: s for n, (s, _) in report.items()} == dict.fromkeys(names, 'applied')
    assert tool.patch(once, names) == once
