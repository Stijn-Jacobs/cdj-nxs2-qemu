# SPDX-License-Identifier: GPL-2.0-or-later
"""The smart_cue MAIN mod: smartcuecall on the hot cue recall's entry and
smartcueset at the end of the hot cue set note the pad's slot, and smartcue on
the pad pass's mode switch, which runs every Player pass, copies that slot to
the main cue once the deck plays from it. They run here on the interpreter of
test_main_phrase against a model of the Player's words and the two firmware
calls; where the real 1.87 MAIN is extracted, the sites and every address they
import are found in it."""
import os
import struct

import pytest

import patch_image
import routines
import sigfind
from players.cdj2000nxs2 import firmware as nxs2
from test_main_phrase import RET, STACK, Sh4
from helpers import mod_row

MAIN_MODS = patch_image.PATCH_SETS['main']['cdj2000nxs2'].mods

SMART_CUE = routines.mod_patch('smart_cue', 'cdj2000nxs2')

PASS, CALL, SET = 0x08140000, 0x08140400, 0x08140800
SAVED = STACK - 0x100
SLOTS, RECORD = 0x0B055D2C, 0x6C    # state at +4, three words of the cue at +0xC..+0x14
CURRENT = 0x0B058BF4                # the slot the deck plays from
BUSY = 0x0AC9F0DC                   # set while a transport command is unanswered
HELD = 0x0B058C11                   # 1 while the platter is held
STATE = 0x0B058BFC
JOG_MODE = 0x0B058C00               # 1 in VINYL mode
NOTED = 0x081FFFE4
CUE_ARG = 0x0B058C04
CUE_WAIT, CUE_COPY = 0x08433F68, 0x0842B3DC
EMPTY, STORED, WAITING = 0, 1, 3
PLAYING, LOOPING, PAUSED, AT_CUE = 3, 4, 5, 7
FP_BITS = 0x00180000                # fpscr size and precision, cleared after every call
NONE = 0xFFFFFFFF                   # the erased word it starts from
MACL = 0x5A5A5A5A

REAL_MAIN = os.path.join(os.path.dirname(__file__), '..', '..', '..', 'extract', 'main_unpacked.bin')
needs_main = pytest.mark.skipif(not os.path.exists(REAL_MAIN), reason='extract/main_unpacked.bin not present')


def blob(name):
    with open(routines.blob('main', name), 'rb') as f:
        return f.read()


def words(slot):
    return [0x100 * slot + k for k in (1, 2, 3)]


class Deck:
    """The Player's words the routines read, with all nine cues stored and
    the deck playing from the main cue."""

    def __init__(self, noted=NONE, current=0, state=PLAYING, vinyl=0):
        self.cpu = cpu = Sh4()
        for at, name in ((PASS, 'smartcue'), (CALL, 'smartcuecall'), (SET, 'smartcueset')):
            cpu.write(at, blob(name))
        cpu.put32(NOTED, noted)
        cpu.put32(CUE_ARG, 0x2A)
        cpu.put32(CURRENT, current)
        cpu.put32(STATE, state)
        cpu.put32(JOG_MODE, vinyl)
        cpu.put32(BUSY, 0)
        cpu.write(HELD, b'\0')
        for slot in range(9):
            self.cue(slot, STORED, words(slot))
        self.calls = []
        cpu.stubs[CUE_WAIT] = self.wait
        cpu.stubs[CUE_COPY] = self.copy

    def cue(self, slot, state, what):
        self.cpu.put32(SLOTS + RECORD * slot + 4, state)
        for k, word in enumerate(what):
            self.cpu.put32(SLOTS + RECORD * slot + 0xC + 4 * k, word)

    def called(self, cpu, *call):
        assert cpu.fpscr & FP_BITS == 0, call[0]
        self.calls.append(call)
        for k in range(8):              # what a call leaves in the registers it owns
            cpu.r[k] = 0xDEAD0000 + k
        cpu.fpscr = 0xFFFFFFFF

    def wait(self, cpu):
        self.called(cpu, 'wait', cpu.r[4], cpu.r[5], [cpu.u32(cpu.r[15] + 4 * k) for k in range(3)])

    def copy(self, cpu):
        self.called(cpu, 'copy', *cpu.r[4:8], cpu.u32(cpu.r[15]))

    @property
    def noted(self):
        return self.cpu.u32(NOTED)

    def hook(self, at, r4=4, r14=0x8000000E):
        """Run a hook the way the shared trampoline calls it: r4 = the saved r0-r7."""
        cpu = self.cpu
        saved = [0, 1, 2, 3, r4, 5, 6, 7]
        cpu.write(SAVED, struct.pack('<8I', *saved))
        cpu.r[4], cpu.r[15], cpu.pr, cpu.macl = SAVED, STACK, RET, MACL
        kept = [0x80000000 + k for k in range(8, 14)] + [r14]
        cpu.r[8:15] = kept
        cpu.run(at)
        assert cpu.r[8:16] == kept + [STACK] and cpu.macl == MACL
        assert list(struct.unpack('<8I', cpu.read(SAVED, 32))) == saved

    def recall(self, slot):
        self.hook(CALL, r4=slot)

    def store(self, slot):
        self.hook(SET, r14=slot)

    def pass_(self):
        self.hook(PASS)


def copied(slot, mode=0):
    return [('wait', 0, 0, words(slot)), ('copy', slot, 0, 0, mode, 0x2A)]


# -- registry ---------------------------------------------------------------------

def test_registered_as_hooks_on_the_pad_pass_the_recall_and_the_set():
    for name, site in (('smartcue', nxs2.PAD_MODES), ('smartcuecall', nxs2.RECALL_ENTRY),
                       ('smartcueset', SMART_CUE.SET_DONE)):
        mod = MAIN_MODS[name]
        assert mod.target == 'main' and mod.hook and not mod.literal
        assert dict(sig=mod.sig, start=mod.start, end=mod.end) == site


def test_the_registry_row_enables_all_three_and_is_off_by_default():
    row = mod_row('smart_cue')
    assert row.env.split('+') == ['CDJ_MAIN_SMARTCUE', 'CDJ_MAIN_SMARTCUECALL', 'CDJ_MAIN_SMARTCUESET']
    assert (row.on, row.off, row.default, row.models) == ('1', '0', 'off', 'cdj2000nxs2')


# -- the notes ---------------------------------------------------------------------

@pytest.mark.parametrize('slot', range(1, 9))
def test_a_called_and_a_set_hot_cue_are_noted(slot):
    deck = Deck()
    deck.recall(slot)
    assert deck.noted == slot
    deck = Deck()
    deck.store(slot)
    assert deck.noted == slot and deck.calls == []


# -- the copy ----------------------------------------------------------------------

@pytest.mark.parametrize('slot', range(1, 9))
def test_the_noted_hot_cue_is_copied_to_the_main_cue_once(slot):
    deck = Deck(noted=slot, current=slot)
    deck.pass_()
    assert deck.calls == copied(slot) and deck.noted == 0
    deck.pass_()
    assert deck.calls == copied(slot)


@pytest.mark.parametrize('noted', [NONE, 0, 9])
def test_nothing_noted_calls_nothing(noted):
    deck = Deck(noted=noted)
    deck.pass_()
    assert deck.calls == [] and deck.noted == noted


@pytest.mark.parametrize('state, vinyl, mode', [
    (PLAYING, 0, 0), (PLAYING, 1, 0), (LOOPING, 1, 0), (PAUSED, 0, 1), (PAUSED, 1, 2), (AT_CUE, 0, 1), (AT_CUE, 1, 2)])
def test_the_copy_leaves_the_deck_playing_or_paused_as_it_was(state, vinyl, mode):
    deck = Deck(noted=2, current=2, state=state, vinyl=vinyl)
    deck.pass_()
    assert deck.calls == copied(2, mode)


@pytest.mark.parametrize('state', [0, 1, 2, 6, 8, 9, 10])
def test_it_waits_in_every_other_state(state):
    deck = Deck(noted=2, current=2, state=state)
    deck.pass_()
    assert deck.calls == [] and deck.noted == 2
    deck.cpu.put32(STATE, PLAYING)
    deck.pass_()
    assert deck.calls == copied(2)


def test_it_waits_for_the_recall_to_be_answered():
    deck = Deck(noted=2, current=2)
    deck.cpu.put32(BUSY, 0xFF)
    deck.pass_()
    assert deck.calls == [] and deck.noted == 2
    deck.cpu.put32(BUSY, 0)
    deck.pass_()
    assert deck.calls == copied(2)


def test_it_waits_until_the_deck_plays_from_the_hot_cue():
    deck = Deck(noted=2, current=0)
    deck.pass_()
    assert deck.calls == [] and deck.noted == 2


def test_it_waits_while_the_platter_is_held():
    deck = Deck(noted=2, current=2)
    deck.cpu.write(HELD, b'\1')
    deck.pass_()
    assert deck.calls == [] and deck.noted == 2


def test_it_waits_for_a_hot_cue_that_is_still_being_stored():
    deck = Deck(noted=2, current=2)
    deck.cue(2, WAITING, words(2))
    deck.pass_()
    assert deck.calls == [] and deck.noted == 2


def test_an_emptied_slot_is_forgotten():
    deck = Deck(noted=2, current=2)
    deck.cue(2, EMPTY, words(2))
    deck.pass_()
    assert deck.calls == [] and deck.noted == 0


def test_hot_cues_whose_words_are_alike_are_told_apart():
    deck = Deck(noted=2, current=2)
    deck.cue(0, STORED, words(2))
    deck.pass_()
    assert deck.calls == copied(2)


def test_the_hot_cue_called_last_wins():
    deck = Deck()
    deck.recall(1)
    deck.recall(3)
    deck.cpu.put32(CURRENT, 3)
    deck.pass_()
    assert deck.calls == copied(3)


def test_the_routine_leaves_fpscr_as_the_firmware_does_after_a_call():
    deck = Deck(noted=1, current=1)
    deck.pass_()
    assert deck.cpu.fpscr == 0xFFFFFFFF & ~FP_BITS


# -- the real image ----------------------------------------------------------------

@needs_main
def test_real_main_has_each_site_once_where_the_design_puts_it():
    with open(REAL_MAIN, 'rb') as f:
        img = sigfind.Image(nxs2.MAIN_PROFILE, f.read())
    for name, at in (('smartcue', 0x08442D96), ('smartcuecall', 0x08435384), ('smartcueset', 0x08435BE4)):
        mod = MAIN_MODS[name]
        assert img.addr_of(sigfind.find_sig(img, mod) + 2 * mod.start) == at


@needs_main
def test_every_address_the_routines_hold_is_found_in_real_main():
    with open(REAL_MAIN, 'rb') as f:
        img = sigfind.Image(nxs2.MAIN_PROFILE, f.read())
    for name in ('smartcue', 'smartcuecall', 'smartcueset'):
        for stock, source in MAIN_MODS[name].imports:
            assert sigfind.import_value(img, source) == stock, (name, hex(stock))
