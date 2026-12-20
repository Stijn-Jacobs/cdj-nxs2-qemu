# SPDX-License-Identifier: GPL-2.0-or-later
"""players/tsp16/actions.py: the Toraiz SP-16's panel frame as the bridge sends it.

The SP-16's player (EP085_Main_R, firmware v1.60) reads the DJS-1000's
128-byte panel frame, with its own layout. Only what was measured on the VM
is mapped here; the face draws the other keys unwired.

A pad's sensor words are big-endian 16-bit values, the analogue one at
0x06+2n and the contact one at 0x3f+2n (n = 0..15). The handler (0x55b730)
scales the analogue word against the pad's calibration, 700 being well over
it, and keeps the pad held while the contact word is at least 0x3c. With both
words at those values for half a second the player's lamp frame flashes the
pad's three colour bytes (0x01+3n) and fades them to 0; zeroing both words
releases the pad.
"""

from cdj_actions import CONFIRMED, FramePad, FrameKey, pad_rgb, resolver  # noqa: F401

PRESS = (700, 511)

ACTIONS = {a.name: a for a in [
    # Starts the pattern clock (byte 2 bit 3), as on the DJS-1000.
    FrameKey("play_pause", "p0x02", 0x08, CONFIRMED),
    *[FramePad(f"pad_{n}", f"p0x{0x04 + 2 * n:02x}", f"p0x{0x3d + 2 * n:02x}", PRESS, CONFIRMED, op="w16be")
      for n in range(1, 17)],
]}

LAMPS = {}

# Each pad carries a colour of three bytes, red first, in the lamp frame.
RGB_LAMPS = {f"pad_{n}": 0x01 + 3 * (n - 1) for n in range(1, 17)}

resolve = resolver("TORAIZ SP-16", ACTIONS)
