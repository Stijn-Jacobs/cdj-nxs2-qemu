# SPDX-License-Identifier: GPL-2.0-or-later
"""beat_jump_long on the CDJ-2000NXS2's MAIN 1.87: the 2 and 4 beat jumps
become 32 and 64 beat jumps where the player can make those.

The Player's beat jump pass 0x084414A0 turns a beat jump key into the jump it
posts through a table of beat counts. Writing 32 and 64 into that table is not
enough: the player refuses a long jump without a beat grid, below 80 BPM, in a
loop, near the track's start and with too little loaded, and the key then does
nothing where stock firmware jumps 2 or 4 beats. So the table stays, the pass
checks the 2 or 4 beats it holds, and a hook where the jump is posted makes it
long when the firmware's own conditions for that hold."""
from sigfind import Anchor
from sigpatch import Mod

# What the pass asks of more than 8 beats: a word of the loaded track that must
# not be 1, and the tempo x 100.
LONG_TEST = [0xDD28, 0x4D0B, 0x0009, 0x016A, 0x8801, 0xD519, 0x2159, 0x8D0C, 0x416A, 0xD424, 0x440B, 0x0009, 0xE71F]
MEDIA = (0x084474A8, Anchor(sig=LONG_TEST, index=0, literal=True))
TEMPO = (0x08429366, Anchor(sig=LONG_TEST, index=9, literal=True))

# The beats a jump can make, as the pass calls it, and the play context that
# function gives on.
ROOM = (0x08429BB0, Anchor(sig=[0x312C, 0xD947, 0x1F13, 0x490B, 0x5411, 0x51F3], index=1, literal=True))
CONTEXT = (0x099470CC, Anchor(sig=[0x2448, 0xD46B, 0x8902, 0xD26B, 0x422B, 0x0009, 0xD26A, 0x422B, 0x0009, 0xD36A, 0x6763],
                              index=1, literal=True))

MODS = {
    'beatjumplong': Mod(
        what='beat jumps of 2 and 4 beats lengthened to 32 and 64',
        target='main',
        fw_versions=('1.87',),
        # The loads of the arguments of the post, up to its call.
        sig=[0x7FFC, 0xD972, 0x58F5, 0xDB73, 0x52F4, 0x54F2, 0x6792, 0x5681, 0x6582, 0xDD6D, 0x4B0B, 0x2F22, 0x0C6A],
        start=2,
        end=9,
        imports=(CONTEXT, MEDIA, TEMPO, ROOM),
        hook=True,
    ),
}
