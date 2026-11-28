# SPDX-License-Identifier: GPL-2.0-or-later
"""key_shift on the XDJ-700's MAIN 1.15: a semitone shift of the deck's pitch
that leaves its tempo alone, stepped with the PERFORM screen's hot cue pads
while MASTER TEMPO is held, sent to the DSP in the low half of the speed
block's word 5, which the builder leaves 0, and cleared on every track load.
The DSP program keeps its MASTER TEMPO vocoder running under a shift and feeds
it the stream resampled by 2^(n/12) (dsp_keyshiftdsp.s)."""
from dsppatch import DspMod
from sigpatch import Anchor, FreeEnd, Mod

# The call that writes the finished speed block to the DSP, 0x08BF3720 with
# r4 = r15 + r10, which every mode arm of the block builder branches to, and
# the byte load after it.
BLOCK_SEND = dict(
    sig=[0x4008, 0x06FE, 0x70A0, 0x0F66, 0xD23D, 0x64F3, 0x420B, 0x34AC, 0xE00B, 0x4018,
         0x7084, 0x06BC, 0xE04B, 0x4008, 0x666C, 0x05DE, 0x3560],
    start=4,
    end=12,
)

# The key task's copy of the panel decoder's key word into 0x0B6C40D8 and the
# moves around it (0x08D4A7D4), run once a frame.
PANEL_COPY = dict(
    sig=[0x5EB6, 0x1CE4, 0xDD3B, 0xDE3C, 0x00BD, 0x81CE, 0xE026, 0x2A10, 0x51B7, 0x1C15,
         0xD139, 0x54BA, 0x1C48, 0x55B2, 0x2C52, 0x54B8],
    start=8,
    end=14,
)

# The calibrated touch x and y: words 0xF4 and 0xF8 of the panel decoder's
# record 0x0B6C7A64, which the decoder loads into r8.
TOUCH_XY = (0x0B6C7B58, Anchor(sig=[0x0D24, 0xDD7F, 0xE016, 0xD87F, 0xDB7F, 0xDC80, 0xD980, 0x01DC],
                               index=3, literal=True, delta=0xF4))

# The screen mode, which the getter 0x08DB0DF4 returns.
SCREEN = (0x0BA371D4, Anchor(sig=[0xD681, 0x000B, 0x6062, 0xD680, 0x000B, 0x5061, 0xD67E, 0x000B],
                             index=0, literal=True))

# The pad under the finger in the last frame, beside the shift.
PAD_LAST = (0x08B4BB04, FreeEnd(-10))

# The entry of the DSP mailbox send 0x08BF3618: its pushes and the moves of
# the arguments, before the call that takes the host port.
MAILBOX_SEND = dict(
    sig=[0x2FB6, 0x2FC6, 0x2FD6, 0x2FE6, 0x4F22, 0x6C73, 0x6D63, 0x6E53, 0xBA0E, 0x6B43,
         0xE2B8, 0xE4B8, 0xD1B1],
    start=0,
    end=8,
)

# FUN_08BEF2A8(speed, mt, &speed out, &mt out), the speed snap the block
# builder runs with the MASTER TEMPO flag, at its entry.
SPEED_SNAP = (0x08BEF2A8, Anchor(sig=[0x2558, 0x2642, 0x8D1D, 0x2752, 0xE214, 0x4218, 0x727A, 0x3422],
                                 index=0, literal=False))

# The panel decoder's key state byte with MASTER TEMPO in bit 0x04, one past
# the USB STOP byte the decoder sets from the port pin.
MT_KEY = (0x0B6C7A7D, Anchor(sig=[0xDD43, 0x7201, 0x602C, 0x8801, 0xD042, 0x8B01, 0xA001, 0xCDFE,
                                  0xCF01], index=4, literal=True, delta=1))

# The shift, 0x100 | (n & 0xFF) for n semitones; the cave ends on a halfword.
SHIFT = (0x08B4BB08, FreeEnd(-6))

# The DSP code goes 4 KB into the program's erased run: hotcue_buffers takes
# its start. Its first five branches are the entries of ks_mt, ks_mt_load,
# ks_hop, ks_pull and ks_append, two words each.
CODE = 0xC0053000
KS_MT, KS_MT_LOAD, KS_HOP, KS_PULL, KS_APPEND = (CODE + 8 * k for k in range(5))


def displacement(pc, target):
    """The 21-bit field of a b or callp at pc, counted in words from its fetch packet."""
    return ((target - (pc & ~31)) >> 2 & 0x1FFFFF) << 7


def callp(pc, target):
    return 0x10000012 | displacement(pc, target)


def branch_s1(pc, target):
    return 0x00000010 | displacement(pc, target)


DSP_EDITS = (
    # state handler: the setter call, in parallel with ldw *+a4(0),a6
    (0xC00033C0, 0x000D5591, branch_s1(0xC00033C0, KS_MT) | 1),
    # load path: the setter call
    (0xC00040B0, 0x000B5310, branch_s1(0xC00040B0, KS_MT_LOAD)),
    # the step's call of the append, its speed read for the hop, its hop read for the pulls
    (0xC001CC30, 0x1FFFEC12, callp(0xC001CC30, KS_APPEND)),
    (0xC001CC34, 0x03004F6E, callp(0xC001CC34, KS_HOP)),
    (0xC001CD34, 0x04007C6E, callp(0xC001CD34, KS_PULL)),
)

MODS = {
    'keyshift': Mod(
        what='key shift: the shift sent to the DSP in the speed block',
        target='main',
        fw_versions=('1.15',),
        args=[],
        literal=True,
        imports=(SHIFT, SPEED_SNAP),
        hook=False,
        **BLOCK_SEND,
    ),
    'keyshiftpad': Mod(
        what='key shift: pads A, B and C step it while MASTER TEMPO is held',
        target='main',
        fw_versions=('1.15',),
        args=[],
        literal=False,
        imports=(MT_KEY, SHIFT, SCREEN, TOUCH_XY, PAD_LAST),
        hook=True,
        **PANEL_COPY,
    ),
    'keyshiftload': Mod(
        what='key shift: back to no shift on every track load',
        target='main',
        fw_versions=('1.15',),
        args=[],
        literal=False,
        imports=(SHIFT,),
        hook=True,
        **MAILBOX_SEND,
    ),
    'keyshiftdsp': DspMod(
        what='key shift: the DSP program resamples into MASTER TEMPO',
        target='dsp',
        fw_versions=('1.15',),
        edits=DSP_EDITS,
        code=((CODE, 'keyshiftdsp'),),
    ),
}
