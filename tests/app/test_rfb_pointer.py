# SPDX-License-Identifier: GPL-2.0-or-later
"""app/rfb.py's pointer events: every press and release reaches the server
after a move to where it happens, so a guest that acts on a button before the
position sent with it still presses at the right pixel."""
import os
import struct
import sys

import pytest

Image = pytest.importorskip("PIL.Image")

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "app")
if APP not in sys.path:
    sys.path.insert(0, APP)

from rfb import RfbClient  # noqa: E402


class Wire:
    def __init__(self):
        self.sent = []

    def sendall(self, data):
        self.sent.append(struct.unpack(">BBHH", data))


@pytest.fixture
def rfb():
    c = RfbClient("127.0.0.1", 1)
    c.frame = Image.new("RGB", (1280, 800))
    c.sock = Wire()
    return c


def test_a_tap_moves_before_it_presses_and_releases(rfb):
    rfb.pointer(360, 115, True)
    rfb.pointer(360, 115, False)
    rfb.pointer(960, 190, True)
    rfb.pointer(960, 190, False)
    assert rfb.sock.sent == [
        (5, 0, 360, 115), (5, 1, 360, 115),
        (5, 1, 360, 115), (5, 0, 360, 115),
        (5, 0, 960, 190), (5, 1, 960, 190),
        (5, 1, 960, 190), (5, 0, 960, 190)]


def test_a_drag_sends_one_event_a_move(rfb):
    rfb.pointer(10, 10, True)
    rfb.sock.sent.clear()
    rfb.pointer(20, 30, True)
    rfb.pointer(40, 50, True)
    assert rfb.sock.sent == [(5, 1, 20, 30), (5, 1, 40, 50)]


def test_points_are_clamped_to_the_screen(rfb):
    rfb.pointer(1500, -4, True)
    assert rfb.sock.sent[-1] == (5, 1, 1279, 0)
