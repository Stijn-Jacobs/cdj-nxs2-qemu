# SPDX-License-Identifier: GPL-2.0-or-later
"""The steps' "shows" and "sends" conditions and a press that holds a second
key, without a deck."""
import os
import socket
import struct
import sys

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import probe, wire  # noqa: E402
from scripts.net import segment  # noqa: E402


def test_a_udp_frame_gives_its_port_and_payload():
    udp = struct.pack(">4H", 1234, 50010, 8 + 3, 0) + b"abc"
    ip = bytes([0x45] + [0] * 8 + [17] + [0] * 10)
    frame = bytes(12) + b"\x08\x00" + ip + udp
    assert wire.udp_payload(frame) == (50010, b"abc")
    assert wire.udp_payload(frame[:30]) is None
    assert wire.udp_payload(bytes(12) + b"\x08\x06" + ip + udp) is None


def test_a_usb_packet_is_read_past_its_endpoint_and_time():
    assert wire.usb_payload(b"\x85" + bytes(8) + b"\x0f\xf8\x00\x00") == b"\x0f\xf8\x00\x00"
    assert wire.usb_payload(b"\x00configured") == b"configured"
    assert wire.payload_bytes("0x0ff8") == b"\x0f\xf8"


def test_a_deck_can_hold_the_segment_s_port_as_well():
    deck = wire.Wire()
    try:
        segment.join_group(wire.GROUP, deck.gport).close()
    finally:
        deck.close()


def test_sends_counts_only_what_came_after_the_control():
    deck = wire.Wire()
    try:
        out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        out.sendto(b"\x00configured vid=2b73 pid=004e", ("127.0.0.1", deck.usb_port))
        for _ in range(100):
            if deck.packets:
                break
            probe.time.sleep(0.02)
        q = {"wire": deck, "sent_from": 0}
        assert probe.condition("sends:usb=pid=004e", {}, [], {}, q)
        assert not probe.condition("sends:usb=pid=0005", {}, [], {}, q)
        assert not probe.condition("sends:50010=pid", {}, [], {}, q)
        assert not probe.condition("sends:usb=pid=004e", {}, [], {}, dict(q, sent_from=len(deck.packets)))
    finally:
        deck.close()


def test_shows_counts_the_pixels_of_a_colour_in_a_region():
    img = (4, 2, bytes([255, 165, 0]) * 6 + bytes(6))
    o = {"x": -1, "img": img, "boxes": {"all": (0, 0, 4, 2)}}
    q = dict(probe.STEP_DEFAULTS, colour_px=6)
    assert probe.condition("shows:all=ffa600", o, [o], {}, q)
    assert not probe.condition("shows:all=ffa600", o, [o], {}, dict(q, colour_px=7))
    assert not probe.condition("shows:all=0000ff", o, [o], {}, q)


def test_shows_takes_either_of_two_colours_but_not_a_few_pixels_of_each():
    orange, white = bytes([255, 113, 0]), bytes([255, 255, 255])
    q = dict(probe.STEP_DEFAULTS, colour_px=6)
    for pixels, met in ((orange * 6 + bytes(6), True), (white * 6 + bytes(6), True), (orange * 4 + white * 4, False)):
        o = {"x": -1, "img": (4, 2, pixels), "boxes": {"all": (0, 0, 4, 2)}}
        assert probe.condition("shows:all=ffffff|ff7100", o, [o], {}, q) is met


def test_a_press_of_two_keys_holds_the_first_while_the_second_is_pressed():
    sent = []

    class Deck:
        id = "cdj2000nxs2"
    probe.actor(Deck(), sent.append, {"hold_s": 0})({"press": "master_tempo+hot_cue_b"})
    assert sent == ["0x15:16:0:hold", "0x1a:4:0:hold", "0x1a:4:0:rel", "0x15:16:0:rel"]
