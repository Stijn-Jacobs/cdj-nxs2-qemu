# SPDX-License-Identifier: GPL-2.0-or-later
"""The record key: what starts and stops a recording, with the player's lamp and without."""
import pytest

from recorder import key

KEYS, LAMP = ("m0x5e:0x04:hold", "m0x5e:0x02:hold"), (57, 128)
PRESS, MARK = b"rx3 m0x5e:0x04:hold", b"rx3 m0x5e:0x02:hold"


class Recording:
    def __init__(self, log):
        self.log = log
        log.append("start")

    def mark(self):
        self.log.append("mark")

    def close(self):
        self.log.append("stop")


class Deck:
    def __init__(self, own, always=False):
        self.now, self.log, self.told = 0.0, [], []
        self.button = key.RecordKey(KEYS, LAMP, own, lambda: Recording(self.log), self.told.extend, always,
                                    lambda: self.now)

    def keys(self, *lines):
        self.button.lines(list(lines), False)

    def lamp(self, lit):
        frame = bytearray(64)
        frame[57] = 0x80 if lit else 0
        self.button.lines([b"rx3 state pnl " + bytes(frame).hex().encode()], True)

    def run(self, seconds):
        for _ in range(int(seconds * 10)):
            self.now += 0.1
            self.button.poll()

    def done(self):
        self.button.close()
        return self.log


def test_a_blinking_lamp_is_one_recording():
    deck = Deck(own=True)
    for _ in range(5):
        deck.lamp(True)
        deck.run(0.5)
        deck.lamp(False)
        deck.run(0.5)
    assert deck.log == ["start"]
    deck.run(1.0)
    assert deck.done() == ["start", "stop"]
    assert deck.told[-1] == b"- rec off"


def test_a_lamp_that_stays_lit_keeps_recording():
    deck = Deck(own=True)
    deck.lamp(True)
    deck.run(5)
    assert deck.log == ["start"]


def test_with_a_stick_the_key_alone_starts_nothing():
    deck = Deck(own=True)
    deck.keys(PRESS)
    assert deck.done() == []


def test_without_a_stick_the_key_starts_and_stops():
    deck = Deck(own=False)
    deck.keys(PRESS, b"rx3 m0x5e:0x04:rel", MARK)
    deck.run(2)
    assert deck.told[-1] == b"- rec 2 emulator 57 128"
    deck.keys(PRESS)
    deck.keys(MARK)
    assert deck.done() == ["start", "mark", "stop"]


def test_a_recording_under_way_is_closed_with_the_player():
    deck = Deck(own=False)
    deck.keys(PRESS)
    assert deck.done() == ["start", "stop"]


@pytest.mark.parametrize("own", [False, True])
def test_a_recording_of_the_whole_start_takes_only_the_marks(own):
    deck = Deck(own, always=True)
    assert deck.log == ["start"]
    deck.keys(PRESS, MARK)
    deck.lamp(True)
    deck.lamp(False)
    deck.run(5)
    assert deck.log == ["start", "mark"]
    assert deck.done() == ["start", "mark", "stop"]
