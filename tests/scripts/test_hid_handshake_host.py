# SPDX-License-Identifier: GPL-2.0-or-later
"""scripts/net/hid_handshake_host.py: the computer's side of the HID greeting."""
import os
import struct
import subprocess
import sys

import pytest

from scripts.net import hid_handshake_host as hh

# A real exchange from an emulated CDJ-2000NXS2 (firmware 1.87).
SEED_A = bytes.fromhex("00005d5e00004e06")
SEED_E = bytes.fromhex("35227052")
HASH_A = 0x559C246C
ANNOUNCE = bytes.fromhex("00 F0 01 00 01 00 11 06 01 04 01 57").ljust(64, b"\0")

# A whole exchange with the greeting code of that firmware, which refuses it when one digit of the
# hash or of the device id in the 0x14 is another: the 0x12, the player's 0x13 and the 0x14.
CHALLENGE, REPLY, ANSWER = (bytes.fromhex(h).ljust(64, b"\0") for h in (
    "00f001000100122a010b50696f6e656572444a020b72656b6f7264626f78031200000000050d050e00000000040e0006",
    "00f001000100132e010b50696f6e656572444a020d43444a323030304e585332040a05040807050c0a0d030a05030d0c02070004",
    "00f0010001001438010b50696f6e656572444a020b72656b6f7264626f78"
    "040a0301010a0d02010e051600020f020f040501000e0d03000a020c01000402"))


class Player:
    """The player's side: announces, checks the 0x12, answers, accepts."""

    def __init__(self, mute=False, refuses=False):
        self.out, self.got, self.refuses = [] if mute else [ANNOUNCE], [], refuses
        self.t = 0.0

    def now(self):
        return self.t

    def read(self, timeout):
        self.t += timeout
        return self.out.pop(0) if self.out else b""

    def write(self, report):
        assert len(report) == 64
        self.got.append(report)
        stage, args = hh.parse(report) or (None, {})
        if stage == 0x12:
            self.out.append(hh.frame(0x13, hh.tlv(3, hh.spread(SEED_E)), hh.tlv(4, hh.spread(struct.pack(">I", HASH_A)))))
        elif stage == 0x14:
            word = struct.pack(">I", int.from_bytes(SEED_E, "big") ^ hh.MANUFACTURER_WORD)
            assert hh.unspread(args[4]) == struct.pack(">I", hh.fnv1a(SEED_E + word))
            assert args[2] == b"rekordbox" and hh.unspread(args[5]) == hh.DEVICE_ID
            self.out.append(bytes(64) if self.refuses else hh.frame(0x15))

    def close(self):
        pass


def test_spread_halves_each_byte_into_two_nibbles():
    assert hh.spread(bytes([0x12, 0x34])) == bytes([1, 2, 3, 4])
    assert hh.unspread(hh.spread(b"\xde\xad\xbe\xef")) == b"\xde\xad\xbe\xef"


def test_fnv1a_known_values():
    assert hh.fnv1a(b"") == 0x811C9DC5
    assert hh.fnv1a(b"a") == 0xE40C292C


def test_parse_reads_a_greeting_and_nothing_else():
    assert hh.parse(ANNOUNCE) == (0x11, {1: bytes([1, 0x57])})
    assert hh.parse(bytes.fromhex("00 20 00 00 00 80 60").ljust(64, b"\0")) is None
    assert hh.parse(bytes(64)) is None


def test_a_player_that_answers_is_accepted():
    player, said = Player(), []
    host = hh.Host(player, said.append, seed=SEED_A)
    assert host.run(60, stay=2, now=player.now) and host.recipe
    assert said[-1].endswith("the player answers over USB")
    kinds = {(hh.parse(r) or (0,))[0] for r in player.got}
    assert kinds == {0x12, 0x14, 0}         # its two answers and empty reports, no other
    assert 3 <= player.got.count(bytes(64)) <= 6


def test_the_answers_are_the_ones_the_firmware_takes():
    port = Player(mute=True)
    port.write = port.got.append
    host = hh.Host(port, seed=SEED_A)
    host.on_report(ANNOUNCE)
    host.on_report(REPLY)
    assert port.got == [CHALLENGE, ANSWER] and host.recipe


@pytest.mark.parametrize("player, status", [(Player(), 0), (Player(refuses=True), 1), (Player(mute=True), 1)])
def test_only_an_accepted_greeting_ends_with_status_0(monkeypatch, capsys, player, status):
    monkeypatch.setattr(hh.deckshell, "Relay", lambda port: player)
    assert hh.main(["--emulator", "27020", "--wait", "0.2"]) == status
    assert ("accepts this computer" in capsys.readouterr().out) == (status == 0)


def test_the_version_in_the_announcement_is_the_firmware():
    said = []
    hh.Host(Player(mute=True), said.append, seed=SEED_A).on_report(ANNOUNCE)
    assert said == ["the player announces itself, firmware 1.87"]


def test_a_player_that_says_nothing_gets_nothing():
    player = Player(mute=True)
    host = hh.Host(player, seed=SEED_A)
    assert not host.run(5, now=player.now) and not host.heard
    assert player.got == []


def test_it_starts_as_a_program_of_its_own():
    """The tests' own path holds the tool folders; a user's has only what the program adds."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    r = subprocess.run([sys.executable, hh.__file__, "--help"], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
