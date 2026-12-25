# SPDX-License-Identifier: GPL-2.0-or-later
"""smart_cue on the CDJ-2000NXS2's MAIN 1.87: a hook on the hot cue recall and
one on the hot cue set that note the pad's slot, and a hook on the Player's pad
pass that makes that hot cue the main cue with the firmware's own cue copy."""
from players.cdj2000nxs2.firmware import CUE_ARG, HOT_CUE_SET, PAD_MODES, PLAYER_STATE, RECALL_ENTRY
from sigpatch import Anchor, FreeEnd, Mod

# The end of the hot cue set 0x08435A34, from the loads of the save list and of
# the slot (r14) to the shift before the last call: straight-line code with no
# way in but its start.
SET_DONE = dict(
    sig=[0xD643, 0x60E3, 0xE704, 0x51F3, 0x4008, 0x4718, 0x77E8, 0x410B, 0x0676, 0x046A, 0x8804],
    start=0,
    end=6,
)

# 0x08433F68(slot, loop, three words on the stack): notes what a cue slot takes
# when its command is answered; and the Player's cue records it loads.
SLOT_WAIT = dict(sig=[0x4F12, 0xD223, 0xE16C, 0x0147, 0x071A, 0xE603, 0x2242, 0xD426, 0x374C, 0x64F3])
CUE_WAIT = (0x08433F68, Anchor(index=0, literal=False, **SLOT_WAIT))
CUE_SLOTS = (0x0B055D2C, Anchor(index=7, literal=True, **SLOT_WAIT))

# The slot the deck plays from, and 0x0842B3DC(from, to, loop, mode, *CUE_ARG),
# which posts the copy of one cue slot to another.
CUE_COPY = (0x0842B3DC, Anchor(sig=HOT_CUE_SET, index=6, literal=True))
CURRENT_SLOT = (0x0B058BF4, Anchor(sig=HOT_CUE_SET, index=4, literal=True))

# The word that is set while a transport command is unanswered, which the hot
# cue set tests first.
COMMAND_BUSY = (0x0AC9F0DC, Anchor(sig=[0x2FE6, 0x4F22, 0x7FDC, 0xD69B, 0x6262, 0x2228, 0x8D02, 0x6E43],
                                   index=3, literal=True))

# The JOG MODE word, 1 in VINYL mode, as the hot cue set picks a paused deck's
# mode by it.
JOG_MODE = (0x0B058C00, Anchor(sig=[0xD68F, 0x6062, 0x8801, 0x8B02, 0xE702, 0xA00C, 0x1F74, 0xE701],
                               index=0, literal=True))

# The platter-held byte, as the handler of the copy's answer tests it.
PLATTER_HELD = (0x0B058C11, Anchor(sig=[0xD649, 0x6060, 0x8801, 0x8B2A, 0xD645, 0x6062, 0x8801, 0x8926,
                                        0xD744, 0xE602, 0xE501], index=0, literal=True))

# The slot noted at the press, until it is the main cue.
NOTED = (0x081FFFE4, FreeEnd(-28))

MODS = {
    'smartcue': Mod(
        what='Smart Cue: the hot cue called or set becomes the cue point',
        target='main',
        fw_versions=('1.87',),
        args=[],
        literal=False,
        imports=(NOTED, CUE_SLOTS, CURRENT_SLOT, COMMAND_BUSY, PLATTER_HELD, PLAYER_STATE, JOG_MODE,
                 CUE_WAIT, CUE_ARG, CUE_COPY),
        hook=True,
        **PAD_MODES,
    ),
    'smartcuecall': Mod(
        what='Smart Cue: a hot cue called',
        target='main',
        fw_versions=('1.87',),
        args=[],
        literal=False,
        imports=(NOTED,),
        hook=True,
        **RECALL_ENTRY,
    ),
    'smartcueset': Mod(
        what='Smart Cue: a hot cue set',
        target='main',
        fw_versions=('1.87',),
        args=[],
        literal=False,
        imports=(NOTED,),
        hook=True,
        **SET_DONE,
    ),
}
