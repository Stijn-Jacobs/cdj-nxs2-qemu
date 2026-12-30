# SPDX-License-Identifier: GPL-2.0-or-later
"""set_recorder on the CDJ-2000NXS2's MAIN 1.87: what the deck does, written to
its own USB stick or SD card from TAG LIST + INFO until the same again."""
from players.cdj2000nxs2.firmware import (DEVICE, DJCONT_PASS, MALLOC, PLAYER_RECORDS, TICK, TITLE, TRACK_LENGTH,
                                          UDP_SND_DAT, UDP_WRAP)
from sigfind import Anchor, FreeEnd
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

# the list of the drives that are in, as the FAT layer keeps them
VOLUMES = (0x099FDD34, Anchor(sig=[0xD27A, 0x6153, 0x654C, 0xE700, 0xE011, 0x6622, 0x026C, 0x3520], index=0, literal=True))

# reads sectors of a drive: its record, the first one, where to, how many; 0 when it went well
READ_SECTORS = (0x083614DA, Anchor(sig=[0x3E1C, 0xE535, 0xD194, 0x4518, 0x64D3, 0x7504, 0x375C], index=2, literal=True))

# The files the player looked up last: 8 bytes of key, the track's id the
# second word of it, every 0x1C bytes, and their paths every 0x208 bytes.
PATH_KEYS = (0x0BFB7BCC, Anchor(sig=[0x13E3, 0x79C0, 0xDE0E, 0x4618, 0x58F5, 0x7A18], index=2, literal=True))
PATHS = (0x0BF8F1CC, Anchor(sig=[0x2448, 0x6C63, 0xD832, 0x8D55, 0x6943, 0x35C3], index=2, literal=True))

# TAG LIST's key state, 1 while the key is down, and INFO's behind it: a fixed
# way before MASTER's, which the Ui loads at 0x084DFD00.
KEYS = (0x0B54C9B4, Anchor(sig=[0xED05, 0x4A18, 0xDE40, 0x7ACC, 0xDC40, 0xDB41, 0x60E2, 0x8806, 0x893C, 0x0A07],
                           index=4, literal=True, delta=-0x148))

# What is to be done about TAG LIST, in the records of 16 bytes a key that the
# panel's task fills in (0x084D2060); INFO's is the next.
KEY_WHATS = (0x0B54634C, Anchor(sig=[0x2FC6, 0x2FD6, 0x2FE6, 0x4F22, 0xE244, 0x6D53, 0x3423, 0x8F02, 0xEE00, 0xA0C8,
                                     0xE000, 0x2DD8, 0x4408, 0xD216], index=13, literal=True, delta=0x68))
# Where TAG LIST's function and INFO's end, r0 given back: r15 as their heads leave it.
TAG_LIST_OUT = (0x084D28EA, Anchor(sig=[0x466A, 0x076A, 0x2DD8, 0x27E9, 0x8D07, 0x476A, 0xDC3A, 0x2FC6, 0xDE33,
                                        0x4E0B, 0xE408, 0xA005, 0x7F04, 0x60C2, 0x8801, 0x8901, 0xE200, 0x1C22,
                                        0x60D3, 0x4F26],
                                   index=19, literal=False))
INFO_OUT = (0x084D2AB8, Anchor(sig=[0x7F04, 0x60C2, 0x8801, 0x8901, 0xE200, 0x1C22, 0x60D3, 0x7F0C, 0x4F26, 0x6EF6,
                                    0x6DF6, 0x000B, 0x6CF6],
                               index=7, literal=False))

# What the DISC EJECT lamp does: 0 dark, 1 lit, 2 and 3 blinking.
EJECT_LAMP = (0x0B54C37C, Anchor(sig=[0xE200, 0x2622, 0xD647, 0x5064, 0x8801, 0x8B0E], index=2, literal=True,
                                 delta=0xC))

DJCONT = (0x099470CC, Anchor(sig=[0x8804, 0x8B0D, 0xD58D, 0x56F4, 0x5255, 0x3620], index=2, literal=True))

# everyone's beat in the bar, a byte a player number, set as their beat packets come in
BEATS = (0x0A35F7C0, Anchor(sig=[0xE200, 0x4018, 0xD455, 0x706C, 0xE645, 0x2EC9], index=2, literal=True))

# The address of everything on the link, 0 when it is not there, in entries of
# 0x414 bytes by its number; entry 0 is the player's own.
ADDRESSES = (0x0A35F80C, Anchor(sig=[0x4F12, 0xE244, 0x3426, 0x8906, 0xE204, 0xD645, 0x4218], index=5, literal=True))
# Where the block for a display is; below key_shift's words, clear of serato's.
STATUS_WORD = (0x081FB4FC, FreeEnd(-0x4B04))

UDP_VCRE_CEP = (0x08233A22, Anchor(sig=[0xEE03, 0xD477, 0x4E18, 0xD777, 0x7EFC, 0xE014], index=3, literal=True))
UDP_RCV_DAT = (0x0823415E, Anchor(sig=[0x0009, 0x6EF3, 0xDD2C, 0xEA00, 0x2FA6, 0x65E3], index=2, literal=True))

MODS = {
    'setlog': Mod(
        what='TAG LIST + INFO: a log of what the deck and the linked ones do, on the USB stick or SD card',
        target='main',
        fw_versions=('1.87',),
        imports=(TICK, KEYS, KEY_WHATS, EJECT_LAMP, DRIVES, VOLUMES, READ_SECTORS, MALLOC, ACRE_TSK, DLY_TSK, DEVICE,
                 PLAYER_RECORDS, DJCONT, TRACK_LENGTH, TITLE, PATH_KEYS, PATHS, BEATS, FOPEN, FWRITE, FFLUSH,
                 FCLOSE, MKDIR, ADDRESSES, UDP_WRAP, UDP_VCRE_CEP, UDP_RCV_DAT, UDP_SND_DAT, STATUS_WORD),
        hook=True,
        **DJCONT_PASS,
    ),
    'setkeys': Mod(
        what="the recorder's two keys kept from the player's screens: TAG LIST",
        target='main',
        fw_versions=('1.87',),
        sig=[0x2FC6, 0x2FD6, 0x2FE6, 0x4F22, 0xD13F, 0xDE40, 0x410B, 0x6C43, 0x046A, 0xD642, 0x24E9, 0x460B],
        start=4,
        end=11,
        imports=(TAG_LIST_OUT, TICK),
        hook=True,
    ),
    'setkeysinfo': Mod(
        what="the recorder's two keys kept from the player's screens: INFO",
        target='main',
        fw_versions=('1.87',),
        sig=[0x2FC6, 0x2FD6, 0x2FE6, 0x4F22, 0x7FF4, 0xD125, 0x6C43, 0xDE25, 0x410B, 0xED00, 0x046A, 0xD627, 0x24E9,
             0x460B, 0x446A, 0x056A, 0x8804, 0x25E9, 0x8F56, 0x456A],
        start=4,
        end=13,
        imports=(INFO_OUT, TICK),
        hook=True,
    ),
}
