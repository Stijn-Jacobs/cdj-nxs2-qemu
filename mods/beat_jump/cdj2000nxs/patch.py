# SPDX-License-Identifier: GPL-2.0-or-later
"""beat_jump on the CDJ-2000NXS MAIN 1.44: QUANTIZE held and a pair of keys
jumps by 4, 8, 16 or 32 beats inside the sound the DSP already holds."""
from sigpatch import Anchor, DataPatch, Edit, FreeEnd, Mod

# The UI task's copy of the panel's key state: the last two stores of it, the
# call between them (its result in r0) and the read of fpscr after it.
KEY_COPY = dict(
    sig=[0x1545, 0x815E, 0xD597, 0xD497, 0x6C72, 0x22C2, 0x450B, 0x26D2, 0x026A, 0x8801, 0x22E9, 0x8F1A, 0x426A],
    start=5,
    end=11,
)

# Where the branches of a pass of the DSP link task meet: r10 is loaded with
# the link block and its word at +0x94 is tested.
LINK_PASS = dict(
    sig=[0xE0D8, 0x600C, 0x0AFE, 0x70BC, 0x00AE, 0x8801, 0x8B03, 0xE094],
    start=0,
    end=6,
)

# The QUANTIZE key's own handler: it reads the setting, sets the other one and
# tells the player's settings changed.
QUANTIZE_KEY = [0xD516, 0x450B, 0x0009, 0x066A, 0x8801, 0xD70B, 0xE401, 0xD214, 0x2679, 0x8F01,
                0x466A, 0xE400, 0x420B, 0x0009, 0x016A, 0xD606, 0xD510, 0xE440]

KEYS = (0x04E3504C, Anchor(sig=[0xD19E, 0xE024, 0xD29E, 0xED01, 0xD59E, 0xD69F], index=4, literal=True, delta=0x20))
# The keys of the report before, in the panel's receive task; the literal is the
# block they are in, from the first lines of the QUANTIZE key's handler.
KEYS_BEFORE = (0x051E2204, Anchor(sig=[0xD613, 0xE053, 0x006C, 0xC880, 0x891A, 0xE087, 0x600C, 0x006C, 0xC880, 0x8B15,
                                       0xD516, 0x450B, 0x0009, 0x066A, 0x8801, 0xD70B],
                                  index=0, literal=True, delta=0x80))
WORK = (0x040FFFE0, FreeEnd(-32))      # the words the two routines share
GET_QUANTIZE = (0x042A0A3E, Anchor(sig=QUANTIZE_KEY, index=0, literal=True))
SET_QUANTIZE = (0x042A0A32, Anchor(sig=QUANTIZE_KEY, index=7, literal=True))
SETTING_CHANGED = (0x04256DB2, Anchor(sig=QUANTIZE_KEY, index=16, literal=True))
# The DSP link task's own way to send a command from the link block.
SEND_COMMAND = (0x041C72C6, Anchor(sig=[0x5EDE, 0x2FE6, 0x51DD, 0x2F16, 0xDB68, 0x57DC, 0x56DB, 0x55DA, 0x4B0B, 0x54D9],
                                   index=4, literal=True))
# 1 while a loop plays, in the deck's block, which the call in KEY_COPY gets.
LOOPING = (0x0491B845, Anchor(sig=KEY_COPY['sig'], index=3, literal=True, delta=0x899))

# The DSP's jump moves whole frames only when there are fewer than 600 of them
# (4 s), a pair of mvk constants in front of this code. 32 beats take 4800
# frames at 60 BPM; the ring holds 6691.
JUMP_LIMIT = bytes.fromhex('f84a8d01f8581102786f100020a104d010d1fe0f62618401d80f2802')

MODS = {
    'beatjump': Mod(
        what='beat jump: QUANTIZE held turns four pairs of keys into 4/8/16/32 beat jumps',
        target='main',
        fw_versions=('1.44',),
        args=[],
        literal=False,
        imports=(KEYS, KEYS_BEFORE, WORK, GET_QUANTIZE, SET_QUANTIZE, SETTING_CHANGED, LOOPING),
        hook=True,
        **KEY_COPY,
    ),
    'beatjumpsend': Mod(
        what='beat jump: the distance from the beat grid, sent to the DSP',
        target='main',
        fw_versions=('1.44',),
        args=[],
        literal=False,
        imports=(WORK, SEND_COMMAND),
        hook=True,
        **LINK_PASS,
    ),
    'beatjumpreach': DataPatch(
        what='beat jump: the DSP jumps up to 44 s instead of 4 s',
        target='main',
        fw_versions=('1.44',),
        table=JUMP_LIMIT,
        before=8,
        reach=8,
        edits=(Edit(bytes.fromhex('2bd47e02'), bytes.fromhex('2b1c7302')),       # mvk -600 -> -6600
               Edit(bytes.fromhex('282c8101'), bytes.fromhex('28e48c01'))),      # mvk  600 ->  6600
    ),
}
