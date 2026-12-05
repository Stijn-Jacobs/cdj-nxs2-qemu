# SPDX-License-Identifier: GPL-2.0-or-later
"""The Linux players' panel port (linux/standin/kinds/framelink.c) on the
XDJ-AZ's own stand-in rows: a controller bridge's lines change the sub-MCU
frames the player reads, a press is never lost to a quick release, a bridge
that goes away leaves nothing held or turning, and the deck lamps go back the
way midi/bridge.py reads them. Built on the host from tests/standin_panel.c."""
import os
import shutil
import subprocess
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from linux import image  # noqa: E402

CC = shutil.which("gcc") or shutil.which("cc")

# The rows in table order: the two decks, the ErP, the mixer, then the panel.
DECK_L, DECK_R, ERP, MIXER = range(4)


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    if not CC or os.name == "nt":
        pytest.skip("no C compiler with POSIX sockets and threads")
    out = str(tmp_path_factory.mktemp("standin") / "standin_panel")
    subprocess.run([CC, "-O1", "-Wall", "-o", out, os.path.join(EMU, "tests", "standin_panel.c"), "-lpthread"],
                   check=True)
    return out


def crc_x25(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return ~crc & 0xFFFF


class Az:
    """The XDJ-AZ's four links, open; steps are queued, then run() plays them
    and returns each read's frame (its CRC checked) and each lamp line."""

    def __init__(self, runner):
        self.runner = runner
        table = image.standin_table(image.family_dir("rk3399-pdj"), ["subucom", "panel_xdjaz"])
        rows = table.splitlines()
        self.crc_at = [int(dict(a.split("=", 1) for a in r.split()[3:])["crc"], 0) for r in rows[:4]]
        self.steps = ["row " + r for r in rows] + ["open %d" % u for u in range(4)]
        self.reads = []

    def line(self, text):
        self.steps.append("line " + text)

    def read(self, unit):
        self.steps.append("read %d" % unit)
        self.reads.append(unit)

    def tx(self, unit, frame):
        self.steps.append("tx %d %s" % (unit, frame.hex()))

    def gone(self):
        self.steps.append("gone")

    def run(self):
        out = subprocess.run([self.runner], input="\n".join(self.steps) + "\n", capture_output=True, text=True,
                             check=True).stdout.splitlines()
        lamps = [line for line in out if " state " in line]
        frames = [bytes.fromhex(line) for line in out if " state " not in line]
        assert len(frames) == len(self.reads)
        for frame, unit in zip(frames, self.reads):
            at = self.crc_at[unit]
            assert int.from_bytes(frame[at:at + 2], "little") == crc_x25(frame[:at])
        return frames, lamps


@pytest.fixture
def az(runner):
    return Az(runner)


def test_a_tap_shorter_than_one_frame_is_still_read_once(az):
    az.line("az1 e2:0x02:hold")
    az.line("az1 e2:0x02:rel")
    az.read(ERP)
    az.read(ERP)
    (pressed, released), _ = az.run()
    assert pressed[0x0A] & 0x02 and not released[0x0A] & 0x02


def test_a_key_already_read_releases_at_once(az):
    az.line("az2 e2:0x04:hold")
    az.read(ERP)
    az.line("az2 e2:0x04:rel")
    az.read(ERP)
    (pressed, released), _ = az.run()
    assert pressed[0x12] == 0x04 and released[0x12] == 0


def test_the_fields_reach_the_mixer_and_each_deck(az):
    az.line("az1 m0x0a:200:w8")
    az.line("az1 m0x22:-3:add16")
    az.line("az2 d0x10:0x3ff:w10")
    az.line("az1 d0x0c:555:w16")
    az.read(MIXER)
    az.read(DECK_R)
    az.read(DECK_L)
    (mixer, right, left), _ = az.run()
    assert mixer[0x0A] == 200
    assert int.from_bytes(mixer[0x22:0x24], "little") == 0xFFFD
    assert right[0x10] == 0xFF and right[0x11] & 3 == 3
    assert int.from_bytes(left[0x0C:0x0E], "little") == 555
    assert int.from_bytes(right[0x0C:0x0E], "little") == 0xFFFF


def test_the_bit_lines_still_work_beside_the_bridge(az):
    az.line("3 6 3 0")
    az.read(MIXER)
    (mixer,), _ = az.run()
    assert not mixer[6] & 0x08


def test_a_bridge_that_goes_away_leaves_no_key_held_and_no_jog_turning(az):
    az.line("az1 e2:0x02:hold")
    az.line("az1 m0x0a:200:w8")
    az.read(ERP)
    az.line("az1 d0x0c:600:w16")
    az.line("az1 d0x09:0x02:hold")
    az.line("az1 d0x09:0x04:rel")
    az.read(DECK_L)
    az.gone()
    az.read(ERP)
    az.read(DECK_L)
    az.read(MIXER)
    (_, turning, erp, deck, mixer), _ = az.run()
    assert turning[0x09] == 0x02 and int.from_bytes(turning[0x0C:0x0E], "little") == 600
    assert not erp[0x0A] & 0x02
    assert deck[0x09] == 0x04 and int.from_bytes(deck[0x0C:0x0E], "little") == 0xFFFF
    # A fader stays where it was left.
    assert mixer[0x0A] == 200


def test_the_deck_lamps_go_back_when_they_change(az):
    sent = bytearray(0x80)
    sent[0x08 + 3] = 0x02
    sent[0x40 + 3] = 0x08
    az.tx(ERP, bytes(sent))
    az.tx(ERP, bytes(sent))
    sent[0x40 + 3] = 0x0A
    az.tx(ERP, bytes(sent))
    _, lamps = az.run()
    left, right = bytearray(0x38), bytearray(0x38)
    left[3], right[3] = 0x02, 0x08
    first = ["az1 state pnl " + left.hex(), "az2 state pnl " + right.hex()]
    assert lamps[:2] == first
    right[3] = 0x0A
    assert lamps[-1] == "az2 state pnl " + right.hex()
    # Unchanged lamps go again only with the once-a-second report.
    assert all(line in first or line.startswith("az1 ") for line in lamps[2:-1])


def test_lines_the_panel_cannot_place_are_dropped(az):
    az.read(ERP)
    az.read(MIXER)
    az.line("az1 x0x02:1:hold")
    az.line("az1 e2:1:spin")
    az.line("az1 m0x5f:0xffff:w16")
    az.read(ERP)
    az.read(MIXER)
    (erp, mixer, erp_after, mixer_after), _ = az.run()
    assert (erp_after, mixer_after) == (erp, mixer)
