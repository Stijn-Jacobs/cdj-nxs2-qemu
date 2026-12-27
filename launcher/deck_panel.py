# SPDX-License-Identifier: GPL-2.0-or-later
"""A deck MCU's own inputs, moved by the user's controls: its jog wheel, the
wheel's touch sensing, the tempo slider and the keys wired to it. This carries
input only: the MCU's own firmware counts the wheel, times it, decides
whether it is touched, averages the slider and reads the keys.

The controls come from the stand-in (framelink controls=) in the layout the
MCU answers the player in. The player's board (MODEL_DECK_PANEL) says where
that frame carries each control and which of the MCU's inputs it moves. The
wheel goes to ENC1 as the place it turns to and its speed; the frame gives
its position and the time per position. A key is a GPIO pin, low while it is held. A
touch electrode and the slider's tracks are voltages on ADC inputs.

  usage: deck_panel.py <player> <controls port> <input port>...
         the input ports in the order inputs() gives
"""
import os
import struct
import sys

# A player's board says where its frame carries each control, in its
# profile's MODEL_DECK_PANEL, one line each (numbers as C writes them):
#   frame <size>                          the controls frame's size
#   wheel <position u16> <time per position u16> <ns per unit of that time>
#         <encoder counts per position>
#   electrode <byte> <mask> <ADC input>   a touch electrode, read as a voltage
#   slider <u16> <ADC input>              a 10-bit reading, one line a track
#   key <byte> <mask> <GPIO pin>          a key held while a bit is set
# 12-bit readings of an electrode, at 3.3 V full scale.
UNTOUCHED, TOUCHED = 708, 1489
# Nanoseconds per position at 33 1/3 rpm, 3240 positions a turn.
NOMINAL_NS = 555556


def parse(text):
    """The board a MODEL_DECK_PANEL value describes, or None for a player
    without one. ValueError names the line that is wrong."""
    board = {"frame": None, "wheel": None, "electrode": None, "sliders": [], "keys": []}
    for line in text.splitlines():
        words = line.split()
        if not words:
            continue
        kind, args = words[0], words[1:]
        try:
            if kind == "frame" and len(args) == 1:
                board["frame"] = int(args[0], 0)
            elif kind == "wheel" and len(args) == 4:
                board["wheel"] = tuple(int(a, 0) for a in args)
            elif kind == "electrode" and len(args) == 3:
                board["electrode"] = (int(args[0], 0), int(args[1], 0), args[2])
            elif kind == "slider" and len(args) == 2:
                board["sliders"].append((int(args[0], 0), args[1]))
            elif kind == "key" and len(args) == 3:
                board["keys"].append((int(args[0], 0), int(args[1], 0), args[2]))
            else:
                raise ValueError(line.strip())
        except ValueError:
            raise ValueError("MODEL_DECK_PANEL line '%s' is not one of: frame <size>, wheel <position> <period> "
                             "<ns> <counts>, electrode <byte> <mask> <pin>, slider <at> <pin>, "
                             "key <byte> <mask> <pin>" % line.strip()) from None
    if not board["frame"] or not board["wheel"]:
        if any(board.values()):
            raise ValueError("MODEL_DECK_PANEL needs a frame and a wheel line")
        return None
    board["sliders"], board["keys"] = tuple(board["sliders"]), tuple(board["keys"])
    return board


def inputs(board):
    """The MCU's inputs the board drives, as the chardev ids the machine
    gives them: the encoder, then the electrode, the slider's tracks and the
    keys."""
    electrode = [board["electrode"][2]] if board["electrode"] else []
    return (["enc1"] + electrode + [pin for _at, pin in board["sliders"]]
            + [pin for _at, _mask, pin in board["keys"]])


def wheel(board, last, controls, count, ns):
    """(encoder count, ns per position) the wheel turns to from `count` for
    a frame after one at position `last`. A wheel given no speed keeps the
    last."""
    at, period_at, unit_ns, counts = board["wheel"]
    position, = struct.unpack_from("<H", controls, at)
    period, = struct.unpack_from("<H", controls, period_at)
    moved = (position - last + 0x8000 & 0xFFFF) - 0x8000
    if period not in (0, 0xFFFF):
        ns = period * unit_ns
    return count + counts * moved, ns


def readings(board, controls):
    """What each input other than the encoder reads for this frame."""
    levels = {}
    if board["electrode"]:
        at, mask, pin = board["electrode"]
        levels[pin] = struct.pack("<H", TOUCHED if controls[at] & mask else UNTOUCHED)
    for at, pin in board["sliders"]:
        levels[pin] = struct.pack("<H", (struct.unpack_from("<H", controls, at)[0] & 0x3FF) << 2)
    for at, mask, pin in board["keys"]:
        levels[pin] = b"0" if controls[at] & mask else b"1"
    return levels


def main():
    # A program of its own, which finds mixer_panel beside it and the
    # profiles through the launcher package.
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.dirname(here))
    from launcher import model
    from mixer_panel import connect

    board = model.load(sys.argv[1]).deck_panel
    controls_link, encoder, *others = [connect(int(p)) for p in sys.argv[2:]]
    pins = dict(zip(inputs(board)[1:], others))
    counts = board["wheel"][3]
    # A key's pin reads low from reset: released until the controls say.
    levels = {pin: b"1" for _at, _mask, pin in board["keys"]}
    for pin, level in levels.items():
        pins[pin].sendall(level)
    pending = b""
    last, count, ns = None, 0, NOMINAL_NS
    while True:
        data = controls_link.recv(65536)
        if not data:
            return
        pending += data
        while len(pending) >= board["frame"]:
            controls, pending = pending[:board["frame"]], pending[board["frame"]:]
            position = struct.unpack_from("<H", controls, board["wheel"][0])[0]
            if last is None:
                last = position
            if position != last:
                count, ns = wheel(board, last, controls, count, ns)
                encoder.sendall(struct.pack("<iI", count, ns // counts))
                last = position
            for pin, level in readings(board, controls).items():
                if levels.get(pin) != level:
                    levels[pin] = level
                    pins[pin].sendall(level)


if __name__ == "__main__":
    main()
