# SPDX-License-Identifier: GPL-2.0-or-later
"""set_recorder on the CDJ-2000NXS2's MAIN 1.87: what the deck does, written to
its own USB stick or SD card from TAG LIST + INFO until the same again."""
from players.cdj2000nxs2.firmware import DEVICE, DJCONT_PASS, MALLOC, PLAYER_RECORDS, TICK, TITLE, TRACK_LENGTH
from sigfind import Anchor
from sigpatch import Mod

ACRE_TSK = (0x085142D8, Anchor(sig=[0x2FE6, 0x4F22, 0xDD69, 0xD569, 0xDE6A, 0x4D0B], index=2, literal=True))
DLY_TSK = (0x08518FD4, Anchor(sig=[0x4B6A, 0x0C6A, 0xD621, 0xE43C, 0x2CE9, 0x460B], index=2, literal=True))

# the file layer: paths in UTF-16 from the drive's letter on, the mode a C
# string, then {priority, 0, 0, 0, timeout in ms, 0, 0, 0}
FOPEN = (0x08501CB0, Anchor(sig=[0x8F0B, 0x6863, 0xD178, 0x64B3, 0xD578, 0x410B], index=2, literal=True))
FWRITE = (0x08502862, Anchor(sig=[0x2F86, 0xE674, 0xDCBA, 0x64F3, 0x7404, 0xE501], index=2, literal=True))
FFLUSH = (0x085023CE, Anchor(sig=[0x422B, 0x0009, 0xD27D, 0xD57B, 0x422B, 0x0009, 0x4F22], index=2, literal=True))
FCLOSE = (0x08502224, Anchor(sig=[0xE078, 0x08FE, 0xD280, 0x6583, 0x420B, 0x64E3], index=2, literal=True))
MKDIR = (0x08503FDE, Anchor(sig=[0x65F3, 0x4E18, 0xD164, 0x35EC, 0xDE59, 0x64F3], index=2, literal=True))

# drive C's entry, the USB stick, in the table of the drives, 12 bytes a letter
# from A on: flags (bit 0 write protected), type (3 FAT). The SD card is B.
DRIVES = (0x0BF8E894, Anchor(sig=[0x2FA1, 0xCB20, 0xD645, 0x6A03, 0x4A00, 0x3A0C], index=2, literal=True, delta=0x18))

# The files the player looked up last: 8 bytes of key, the track's id the
# second word of it, every 0x1C bytes, and their paths every 0x208 bytes.
PATH_KEYS = (0x0BFB7BCC, Anchor(sig=[0x13E3, 0x79C0, 0xDE0E, 0x4618, 0x58F5, 0x7A18], index=2, literal=True))
PATHS = (0x0BF8F1CC, Anchor(sig=[0x2448, 0x6C63, 0xD832, 0x8D55, 0x6943, 0x35C3], index=2, literal=True))

# TAG LIST's key state, 1 while the key is down, and INFO's behind it: a fixed
# way before MASTER's, which the Ui loads at 0x084DFD00.
KEYS = (0x0B54C9B4, Anchor(sig=[0xED05, 0x4A18, 0xDE40, 0x7ACC, 0xDC40, 0xDB41, 0x60E2, 0x8806, 0x893C, 0x0A07],
                           index=4, literal=True, delta=-0x148))

# What the DISC EJECT lamp does: 0 dark, 1 lit, 2 and 3 blinking.
EJECT_LAMP = (0x0B54C37C, Anchor(sig=[0xE200, 0x2622, 0xD647, 0x5064, 0x8801, 0x8B0E], index=2, literal=True,
                                 delta=0xC))

DJCONT = (0x099470CC, Anchor(sig=[0x8804, 0x8B0D, 0xD58D, 0x56F4, 0x5255, 0x3620], index=2, literal=True))

# everyone's beat in the bar, a byte a player number, set as their beat packets come in
BEATS = (0x0A35F7C0, Anchor(sig=[0xE200, 0x4018, 0xD455, 0x706C, 0xE645, 0x2EC9], index=2, literal=True))

MODS = {
    'setlog': Mod(
        what='TAG LIST + INFO: a log of what the deck does, on the USB stick or SD card',
        target='main',
        fw_versions=('1.87',),
        imports=(TICK, KEYS, EJECT_LAMP, DRIVES, MALLOC, ACRE_TSK, DLY_TSK, DEVICE, PLAYER_RECORDS, DJCONT, TRACK_LENGTH,
                 TITLE, PATH_KEYS, PATHS, BEATS, FOPEN, FWRITE, FFLUSH, FCLOSE, MKDIR),
        hook=True,
        emulated_only=True,
        **DJCONT_PASS,
    ),
}
