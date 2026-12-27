#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Does the player answer over USB? Plays the computer's side of the greeting
that rekordbox, Traktor and Serato exchange with a player, and says how far
it got:

    player: 0x11 announce            computer: 0x12 challenge (SeedA)
    player: 0x13 reply (HashA, SeedE)          0x14 reply (HashE, device id)
    player: 0x15 accepted

By RaftTone. Frame layout and hashes follow Nikolaus Einhauser's (swiftb0y)
public notes, swiftb0y.github.io/CDJHidProtocol: byte 0 the report number
(0), byte 1 0xF0, a fragment's index and the number of fragments, then
[type][length with this header] holding arguments of the same form. The
buffers in arguments 3, 4 and 5 are sent as two nibbles a byte. The hashes
are 32 bit FNV-1a.

What the CDJ-2000NXS2 needs from the computer:
  * the product name in the 0x14 is the one of its own 0x12, not the player's;
  * a 0x14 in one report is fragment 1 of 1;
  * from the 0x12 on an all-zero report about every 0.4 s: without one the
    player drops the greeting after about a second.

Nothing is stored in the player: this sends the two answers and the empty
reports, and no other. Set the player to LINK > CONTROL MODE > USB MIDI first.

  usage: python3 scripts/net/hid_handshake_host.py                    a real player on USB
         python3 scripts/net/hid_handshake_host.py --emulator 27020   an emulated one, started
                                                                      with CDJ_USBF_HOST=27020
"""
import argparse
import os
import struct
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "modtools"))
import deckshell  # noqa: E402

VENDOR, PRODUCT_ID = 0x2B73, 0x0005     # the CDJ-2000NXS2 on USB
MANUFACTURER, PRODUCT = b"PioneerDJ", b"rekordbox"
# From the notes' tables: the device id for this manufacturer and player, and the manufacturer's word.
DEVICE_ID = bytes.fromhex("02F2F4510ED30A2C1042")
MANUFACTURER_WORD = 0x680131FB
REPORT = 64
KEEPALIVE_S = 0.4


def fnv1a(buf):
    h = 0x811C9DC5
    for b in buf:
        h = ((h ^ b) * 0x1000193) & 0xFFFFFFFF
    return h


def spread(buf):
    return bytes(n for b in buf for n in (b >> 4, b & 15))


def unspread(buf):
    return bytes(hi << 4 | lo for hi, lo in zip(buf[::2], buf[1::2]))


def tlv(kind, payload):
    return bytes([kind, len(payload) + 2]) + payload


def frame(stage, *args):
    return (b"\0\xF0" + struct.pack("<HH", 1, 1) + tlv(stage, b"".join(args))).ljust(REPORT, b"\0")


def parse(report):
    """(stage, {argument: payload}) of a greeting report, or None."""
    if len(report) < 8 or report[1] != 0xF0:
        return None
    args, at, end = {}, 8, min(6 + report[7], len(report))
    while at + 2 <= end and report[at + 1] >= 2:
        args[report[at]] = bytes(report[at + 2:at + report[at + 1]])
        at += report[at + 1]
    return report[6], args


class Host:
    """The computer's side on a port of deckshell.py (Relay or Hid)."""

    def __init__(self, port, say=print, seed=None):
        self.port, self.say = port, say
        self.seed_a = seed or b"\0\0" + os.urandom(2) + b"\0\0" + os.urandom(2)
        self.heard = self.accepted = False
        self.recipe = None          # the player's hash is the one the notes give

    def on_report(self, report):
        stage, args = parse(report) or (None, {})
        if stage == 0x11:
            self.heard = True
            version = args.get(1, b"")
            self.say("the player announces itself%s" % (
                ", firmware %d.%02d" % tuple(version) if len(version) == 2 else ""))
            self.port.write(frame(0x12, tlv(1, MANUFACTURER), tlv(2, PRODUCT), tlv(3, spread(self.seed_a))))
        elif stage == 0x13:
            seed_e, hash_a = unspread(args.get(3, b"")), unspread(args.get(4, b""))
            word = struct.pack(">I", int.from_bytes(seed_e, "big") ^ MANUFACTURER_WORD)
            self.recipe = fnv1a(self.seed_a + word) == int.from_bytes(hash_a, "big")
            self.say("it answers the challenge %s" % ("correctly" if self.recipe else "WITH ANOTHER HASH than expected"))
            self.port.write(frame(0x14, tlv(1, MANUFACTURER), tlv(2, PRODUCT),
                                  tlv(4, spread(struct.pack(">I", fnv1a(seed_e + word)))),
                                  tlv(5, spread(DEVICE_ID))))
        elif stage == 0x15:
            self.accepted = True
            self.say("it accepts this computer: the player answers over USB")

    def run(self, wait, stay=0.0, now=time.monotonic):
        """Greet the player: at most `wait` seconds, then `stay` more once it
        has accepted. True when it did."""
        until, last = now() + wait, now()
        while now() < until:
            report = self.port.read(0.05)
            if report:
                accepted = self.accepted
                self.on_report(report)
                if self.accepted and not accepted:
                    until = now() + stay
            if self.heard and now() - last >= KEEPALIVE_S:
                last = now()
                self.port.write(bytes(REPORT))
        return self.accepted


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--emulator", type=int, metavar="PORT")
    ap.add_argument("--wait", type=float, default=60.0, help="seconds to wait for the player (default 60)")
    ap.add_argument("--stay", type=float, default=0.0, help="seconds to stay connected once it has accepted")
    a = ap.parse_args(argv)
    try:
        port = deckshell.Relay(a.emulator) if a.emulator else deckshell.Hid(VENDOR, PRODUCT_ID)
    except deckshell.ShellError as e:
        sys.exit("hid_handshake_host: %s" % e)
    print("connected; waiting for the player (LINK > CONTROL MODE > USB MIDI)", flush=True)
    try:
        host = Host(port)
        if host.run(a.wait, a.stay):
            return 0
        print("it did not accept this computer" if host.heard else
              "no word from the player: is it in CONTROL MODE > USB MIDI? If it was already, "
              "unplug the cable, plug it in again and repeat")
        return 1
    except deckshell.ShellError as e:
        sys.exit("hid_handshake_host: %s" % e)
    finally:
        port.close()


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        pass
