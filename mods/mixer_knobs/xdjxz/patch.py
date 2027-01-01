# SPDX-License-Identifier: GPL-2.0-or-later
"""mixer_knobs on the XDJ-XZ: the routine that puts the mixer's knobs and
faders into the frame the mixer MCU sends the player (1.26), which otherwise
only has the switches."""
from sigfind import Anchor
from sigpatch import Mod

# The mixer's table of values, 0x6A before the switch states the frame builder
# loads next to the words it copies to 4 and 6 of the frame.
VALUES = Anchor(sig=[0xD7AD, 0xC907, 0x334C, 0x6503, 0x6013, 0xC9F8, 0x205B, 0x8041, 0xD5AA, 0x6071], index=8, literal=True,
                delta=-0x6A)

MODS = {
    # The builder's end: its last values, rts and what is in the rts's slot.
    # The call pushes pr, for the routine to return to the builder's caller.
    'knobs': Mod(
        what='the mixer\'s knobs and faders in the frame to the player',
        target='mixer',
        fw_versions=('1.26',),
        sig=[0xD42B, 0x8136, 0x3011, 0x5099, 0x8137, 0x8543, 0x8138, 0x8544, 0x813A, 0x8545, 0xD427, 0x813B, 0x6041,
             0x000B, 0x813C],
        start=7,
        end=15,
        args=(0x4F22,),         # sts.l pr,@-r15
        literal=True,
        imports=((0xFFF86770, VALUES),),
    ),
}
