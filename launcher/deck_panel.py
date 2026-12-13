# SPDX-License-Identifier: GPL-2.0-or-later
"""An XDJ-AZ deck MCU's jog wheel, touch electrode and tempo slider, moved by
the user's controls. This carries input only: the MCU's own firmware counts
the wheel, times it, decides whether it is touched and averages the slider.

The controls come from the stand-in (framelink controls=) in the layout the
MCU answers the player in, 0x98 bytes a frame: the jog flags at 0x09 (bit 1
touched), its position at 0x0a (3240 a turn), the time per position in
microseconds at 0x0c (0xffff stopped) and the slider's two 10-bit readings at
0x10 and 0x12. The wheel goes to ENC1 as the place it turns to and its speed,
four counts per position. The electrode and the slider's two tracks are
voltages on ADC1 inputs 0, 3 and 13. The firmware takes 420-720 mV on the
electrode for an untouched wheel when it starts and 330 mV more for a hand.

  usage: deck_panel.py <controls port> <encoder port> <electrode port> <slider port> <slider port>
"""
import struct
import sys

from mixer_panel import connect

FRAME = 0x98
# 12-bit readings of the electrode, at 3.3 V full scale.
UNTOUCHED, TOUCHED = 708, 1489
# Nanoseconds per position at 33 1/3 rpm.
NOMINAL_NS = 555556


def wheel(last, controls, count, ns):
    """(count, ns per position) the wheel turns to from `count` for a frame
    after one at position `last`. A wheel given no speed keeps the last."""
    position, period = struct.unpack_from("<HH", controls, 0x0A)
    moved = (position - last + 0x8000 & 0xFFFF) - 0x8000
    if period not in (0, 0xFFFF):
        ns = period * 1000
    return count + 4 * moved, ns


def main():
    controls_link, encoder, electrode, *tracks = [connect(int(p)) for p in sys.argv[1:6]]
    pending, levels = b"", {}
    last, count, ns = None, 0, NOMINAL_NS
    while True:
        data = controls_link.recv(65536)
        if not data:
            return
        pending += data
        while len(pending) >= FRAME:
            controls, pending = pending[:FRAME], pending[FRAME:]
            position = struct.unpack_from("<H", controls, 0x0A)[0]
            if last is None:
                last = position
            if position != last:
                count, ns = wheel(last, controls, count, ns)
                encoder.sendall(struct.pack("<iI", count, ns // 4))
                last = position
            readings = {electrode: TOUCHED if controls[0x09] & 2 else UNTOUCHED}
            for track, at in zip(tracks, (0x10, 0x12)):
                readings[track] = (struct.unpack_from("<H", controls, at)[0] & 0x3FF) << 2
            for pin, level in readings.items():
                if levels.get(pin) != level:
                    levels[pin] = level
                    pin.sendall(struct.pack("<H", level))


if __name__ == "__main__":
    main()
