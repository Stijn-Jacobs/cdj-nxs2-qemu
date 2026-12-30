# SPDX-License-Identifier: GPL-2.0-or-later
"""set_recorder's hooks that keep TAG LIST and INFO, held together, from the
player. The player's part is a record a key, filled in every 3 ms or so, and a
function a key that runs when something happened to a key. It is played twice:
by a model, which needs no firmware, and, with the firmware here, by the
player's own code out of the patched image, from the start that says which
function is whose."""
import os
import struct

import pytest

import modelfw
from helpers import path
from patch_image import IMAGES
from test_set_recorder_screen import CODE, SAVED, SP_MAIN, Main, blob

RECORDS, FIRST = 0x0B5462E4, 6                  # TAG LIST is key 6, INFO 7
DOWN, ROUNDS, WHAT = 0, 4, 8
LONG = {1: 0x6E, 2: 0x14D}
HOOKS = (("setkeys", 0x084D28EA), ("setkeysinfo", 0x084D2AB8))      # and where each function ends
WAVEFORM, BROWSE, TAG_LIST = 1, 2, 3            # the player's numbers of its screens
TICK = 0x0B0C5258
STOCK = path("..", "extract", "main_unpacked.bin")


class Model(Main):
    def __init__(self, screen=WAVEFORM):
        super().__init__()
        for key, (name, _) in enumerate(HOOKS):
            self.write(CODE + 0x100 * key, blob('main', name))
        self.write(RECORDS, bytes(16 * 68))
        self.screen = screen

    def step_op(self, op, pc):
        if op & 0xF00F == 0x3003:                               # cmp/ge
            self.t = int((self.r[op >> 8 & 15] ^ 1 << 31) >= (self.r[op >> 4 & 15] ^ 1 << 31))
            return pc + 2
        return super().step_op(op, pc)

    def get(self, key, at):
        return self.u32(RECORDS + 16 * (FIRST + key) + at)

    def put(self, key, at, value):
        self.put32(RECORDS + 16 * (FIRST + key) + at, value)

    def take_in(self, key, down):
        """0x084D2060: True if the keys' functions are to be called."""
        what, was, happened = self.get(key, WHAT), self.get(key, DOWN), False
        if down and was != 1 and what == 0:
            self.put(key, ROUNDS, self.get(key, ROUNDS) + 1)
            self.put(key, WHAT, 1)
            happened = True
        elif down and what in LONG:
            self.put(key, ROUNDS, self.get(key, ROUNDS) + 1)
            if self.get(key, ROUNDS) > LONG[what]:
                self.put(key, WHAT, what + 1)
                happened = True
        elif not down:
            happened = bool(was and what)
            self.put(key, ROUNDS, 0)
        self.put(key, DOWN, down)
        return happened

    def let_through(self, key):
        """The hook in the head of the key's function: False if it is left at once."""
        its_call, end = 0x084CFDBA, HOOKS[key][1]
        self.write(SAVED, struct.pack('<8I', 5, 0, 0, 0, 0, 0, its_call, 0))
        self.r[4], self.r[5], self.r[15] = SAVED, SP_MAIN, SP_MAIN
        self.r[8:15] = kept = [8, 9, 10, 11, RECORDS + 16 * (FIRST + key), 13, 14]
        self.pr = 0xFFFF0000
        self.run(CODE + 0x100 * key)
        assert self.r[8:16] == kept + [SP_MAIN]
        r0, r6 = self.u32(SAVED), self.u32(SAVED + 24)
        assert (r0, r6) in ((5, its_call), (0, end))
        return r6 == its_call

    def done(self):
        for key in (0, 1):
            self.put(key, WHAT, 0)

    def function(self, key):
        if not self.let_through(key):
            return None
        down, what = self.get(key, DOWN), self.get(key, WHAT)
        if key == 0 or self.screen == WAVEFORM:
            did = "page"
        elif what >= 2:
            did = "long"
        elif down:
            return None
        else:
            did = "short"
        self.done()
        return did

    def dispatch(self):
        """0x084D2274: [(key, what it did)]."""
        did = [(key, self.function(key)) for key in (0, 1) if self.get(key, WHAT)]
        return [x for x in did if x[1]]

    def told(self, *presses, ms=1000, round=3):
        """[(ms, key, what it did)] for presses (key 0 or 1, from ms, to ms), `round` ms a round."""
        seen, self.began = [], getattr(self, "began", 1000000) + 100000
        for at in range(0, ms, round):
            self.put32(TICK, self.began + at)
            down = [int(any(k == key and start <= at < end for k, start, end in presses)) for key in (0, 1)]
            if any([self.take_in(key, down[key]) for key in (0, 1)]):
                seen += [(at,) + x for x in self.dispatch()]
            if all(down):               # main_setlog.s, on its own loop
                self.done()
        return seen


_images = {}


def patched(names):
    if names not in _images:
        with open(STOCK, 'rb') as f:
            report = {}
            _images[names] = IMAGES['main'].patch(f.read(), list(names), 'cdj2000nxs2', report, {})
        assert {state for state, _ in report.values()} <= {'applied'}
    return _images[names]


class Player(Model):
    """The player's own code; only what the keys' functions call is made up."""
    START, TAKE_IN, DISPATCH = 0x084D1E54, 0x084D2060, 0x084D2274
    PAGE = 0x084C5DFC                       # opens a page: 1 and 3 TAG LIST's, 4 INFO's
    ANSWERS = {0x084D61A6: 0, 0x084D5ED0: 0, 0x084D5F44: 0, 0x084CFDC6: 1, 0x084D8674: 0, 0x084DF312: 0}

    def __init__(self, screen=WAVEFORM, names=("setlog", "setkeys", "setkeysinfo")):
        super().__init__(screen)
        image, base = patched(names), modelfw.main_base('cdj2000nxs2')
        for at in range(0, len(image), 4096):
            self.pages[(base + at) >> 12] = bytearray(image[at:at + 4096].ljust(4096, b'\0'))
        self.did = []
        for target, answer in self.ANSWERS.items():
            self.stubs[target] = lambda cpu, answer=answer: self.answer(answer)
        self.stubs[0x084CFDBA] = lambda cpu: self.answer(self.screen)
        self.stubs[self.PAGE] = lambda cpu: self.opens(self.r[4])
        self.stubs[0x084C60DC] = lambda cpu: self.says(1, "short")
        self.call(self.START, RECORDS)

    def answer(self, value):
        self.r[0] = value

    def says(self, key, what):
        self.did.append((key, what))
        self.r[0] = 1

    def opens(self, page):
        self.says(int(page == 4), "page" if page != 4 or self.screen == WAVEFORM else "long")

    def read(self, a, n):                   # the image through its uncached window too
        return super().read(a & 0x1FFFFFFF if a >> 24 == 0xA8 else a, n)

    def step_op(self, op, pc):
        r, n = self.r, op >> 8 & 15
        if op & 0xF0FF == 0x400B and r[n] not in self.stubs:    # jsr into the image
            target = r[n]
            self.delay(pc)
            self.pr = pc + 4
            return target
        if op & 0xF0FF == 0x402B:                               # jmp
            target = r[n]
            self.delay(pc)
            return target
        return super().step_op(op, pc)

    def call(self, pc, *args):
        self.r[4:4 + len(args)] = args
        self.r[8:16] = kept = [8, 9, 10, 11, 12, 13, 14, SP_MAIN]
        self.pr = 0xFFFF0000
        self.run(pc)
        assert self.r[8:16] == kept
        return self.r[0]

    def take_in(self, key, down):
        return bool(self.call(self.TAKE_IN, FIRST + key, down))

    def dispatch(self):
        self.did = []
        self.call(self.DISPATCH)
        return self.did


@pytest.fixture(params=[Model, Player], ids=["model", "player"])
def keys(request):
    if request.param is Player and not os.path.exists(STOCK):
        pytest.skip("the unpacked MAIN of the CDJ-2000NXS2 is not here")
    return request.param


def about(told, *wanted):
    """The same things done, each at its ms or up to 15 ms later."""
    return [x[1:] for x in told] == [x[1:] for x in wanted] and all(0 <= a[0] - b[0] <= 15 for a, b in zip(told, wanted))


@pytest.mark.parametrize("round", [2, 3, 10])           # it follows the panel's frames
@pytest.mark.parametrize("screen", [WAVEFORM, BROWSE])
@pytest.mark.parametrize("gap", [0, 10, 35, 50, 110])
@pytest.mark.parametrize("first", [0, 1])
def test_both_together_are_the_recorders(keys, first, gap, screen, round):
    deck = keys(screen)
    assert deck.told((first, 0, 1500), (1 - first, gap, 1600), ms=1700, round=round) == []
    assert deck.told((first, 0, 300), (1 - first, gap, 250), ms=400, round=round) == []
    assert len(deck.told((first, 100, 300), ms=600, round=round)) == 1  # the next press alone is the player's


@pytest.mark.parametrize("key", [0, 1])
def test_one_alone_opens_its_page_a_little_later(keys, key):
    assert about(keys().told((key, 0, 500)), (120, key, "page"))
    assert about(keys().told((key, 0, 60)), (60, key, "page"))  # let go sooner: once, then
    deck = keys()
    for _ in range(3):
        assert about(deck.told((key, 0, 500), ms=600), (120, key, "page"))


def test_where_info_waits_for_a_long_press_it_still_tells_long_from_short(keys):
    for screen in (BROWSE, TAG_LIST):
        assert about(keys(screen).told((1, 0, 60)), (60, 1, "short"))
        assert about(keys(screen).told((1, 0, 250)), (250, 1, "short"))
        assert about(keys(screen).told((1, 0, 900)), (330, 1, "long"))


def test_a_second_key_much_later_stays_the_recorders(keys):
    assert about(keys().told((0, 0, 900), (1, 400, 800)), (120, 0, "page"))
    assert about(keys().told((1, 0, 900), (0, 400, 800)), (120, 1, "page"))
    assert keys(BROWSE).told((1, 0, 900), (0, 200, 800)) == []


@pytest.mark.parametrize("key", [0, 1])
def test_a_wait_that_another_key_ended_does_not_hold_up_the_next_press(keys, key):
    deck = keys()
    assert deck.told((key, 0, 50), ms=50) == []
    deck.done()
    assert deck.told(ms=100) == []
    assert about(deck.told((key, 0, 500)), (120, key, "page"))
    assert deck.told((key, 0, 500), (1 - key, 80, 500)) == []


@pytest.mark.skipif(not os.path.exists(STOCK), reason="the unpacked MAIN of the CDJ-2000NXS2 is not here")
def test_without_the_hooks_the_player_opens_both_pages():
    def opened(*presses):
        return Player(names=("setlog",)).told(*presses, ms=2000)
    assert opened((0, 0, 1500), (1, 50, 1500)) == [(0, 0, "page"), (51, 1, "page")]
    assert opened((1, 0, 1500), (0, 50, 1500)) == [(0, 1, "page"), (51, 0, "page")]
