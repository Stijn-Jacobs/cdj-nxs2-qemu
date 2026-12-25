# SPDX-License-Identifier: GPL-2.0-or-later
"""phrase_grid on the CDJ-2000NXS2: four display routines (1.81) that mark
every 32 beats of the beat grid on the zoomed waveform and under the overview."""
from sigpatch import Anchor, Mod

# code
SET_PEN = (0x0E505A2E, Anchor(sig=[0xD142, 0x410B, 0x64D2, 0x51FE, 0xE502, 0x64D2], index=0, literal=True))
FILL_RECT = (0x0E507AB8, Anchor(sig=[0xD20B, 0x420B, 0x1F12, 0x2008, 0x8D13, 0x7F0C], index=0, literal=True))
CUE_LETTER = (0x1C002B4C, Anchor(sig=[0xD15E, 0x410B, 0x64E3, 0xDC5E, 0x60C2, 0x2008], index=0, literal=True))

# data
DRAW_CONTEXT = (0x1C041C18, Anchor(sig=[0xD70E, 0x6272, 0x2228, 0x891B, 0xA095, 0xE002], index=0, literal=True))
STRIP_REDRAW = (0x0E592D8C, Anchor(sig=[0xD664, 0x6062, 0x8801, 0x000B, 0x0039, 0xD662], index=0, literal=True))
HOT_CUES = (0x0E604F10, Anchor(sig=[0xD677, 0x3E6C, 0x84E7, 0x870E, 0x8D02, 0x6703], index=0, literal=True))
BEAT_GRID = (0x0E5BC26C, Anchor(sig=[0xD474, 0x6242, 0x56E2, 0x2228, 0x8D0E, 0x5AE3], index=0, literal=True))
TRACK_LENGTH = (0xFFF88074, Anchor(sig=[0xD55B, 0x6252, 0x3266, 0x8900, 0x6623, 0x50F3], index=0, literal=True))

MODS = {
    # The downbeat tick of the zoomed waveform's beat grid (rows 0-11 of the
    # canvas column, red), in the per-column grid renderer. r4 = screen
    # column, r10 = zoom; the canvas is the literal. The column's sample
    # position came in as r5, but the downbeat branch reuses r5 for its
    # column bound; its one caller passes it in r8 as well, which the
    # renderer's prologue pushed first, so it is reloaded from @(28,r15).
    # The renderer is a leaf: its return address stays in PR, so it is pushed
    # for the call and the routine pops it.
    'gridtick': Mod(
        what='phrase marks on the beat grid',
        target='gui',
        fw_versions=('1.81',),
        sig=[
            0x0010, 0xA400, 0xA076, 0x0495, 0x4400, 0xE73C, 0xD240, 0x342C,
            0x4718, 0xE842, 0x6543, 0x347C, 0x4818, 0xE6F4, 0x358C, 0x0700,
            0xF800, 0x4618, 0xE106, 0x4110, 0x2571, 0x2471, 0x356C, 0x8FFA,
            0x346C, 0xA05F, 0x0009, 0x8802, 0x8903,
        ],
        start=4,            # `shll r4`, the tick's own first instruction
        end=25,             # up to its `bra` out of the function
        # mov.l @(28,r15),r5; mov r10,r6; sts.l pr,@-r15 (r4 is already the column)
        args=[0x55F7, 0x66A3, 0x4F22],
        literal=True,
        imports=(BEAT_GRID, HOT_CUES),
    ),
    # The minute markers under the overview strip: from the minute count check
    # to the end of the marker loop, where the strip drawer's two marker
    # branches meet again.
    'gridstrip': Mod(
        what='phrase markers under the overview',
        target='gui',
        fw_versions=('1.81',),
        sig=[
            0x8FE7, 0x3E7C, 0xA030, 0x0009, 0x2EE8, 0x892D, 0xE20F, 0x3E26,
            0x892A, 0xE0FF, 0x2F00, 0x80F1, 0x80F2, 0x80F3, 0x7FFC, 0xD926,
            0x54F1, 0xE501, 0x2F42, 0xD625, 0x460B, 0x6492, 0x7F04, 0xE001,
            0xE801, 0xE73C, 0x81F6, 0xE008, 0x3E82, 0x1F72, 0x8F14, 0x81F7,
            0x6DC3, 0x7D09, 0x1FD1, 0x7FF4, 0x65F3, 0x7510, 0x6A52, 0x5651,
            0x5B52, 0xD719, 0x6472, 0x2FA2, 0x1F61, 0xD119, 0x410B, 0x1FB2,
            0x7F0C, 0x4E10, 0x8FEE, 0x3DCC, 0xEA00, 0xE965, 0xE8FF, 0x6DA3,
        ],
        start=4,            # `tst r14,r14`, the minute count check
        end=52,             # up to `mov #0,r10`, where the branches meet
        args=[],
        literal=False,
        imports=(DRAW_CONTEXT, SET_PEN, FILL_RECT, TRACK_LENGTH, HOT_CUES, BEAT_GRID),
    ),
    # The grid builder, once a new grid is in: its store of the grid's offset
    # and the clearing of the marker array.
    'gridnew': Mod(
        what='phrase markers for a new beat grid',
        target='gui',
        fw_versions=('1.81',),
        sig=[
            0x4D4B, 0xD23F, 0x424B, 0x8801, 0x8B2D, 0xDE3E, 0x60E2, 0xE500,
            0x0601, 0x083D, 0x8192, 0xD43C, 0x4A0B, 0x7660, 0x6292, 0x2228,
            0x8921, 0x5092, 0x8801, 0x8B1E,
        ],
        start=5,            # `mov.l 0xfff880e4,r14`
        end=14,             # through the memset's delay slot
        args=[],
        literal=False,
        hook=True,
        imports=(STRIP_REDRAW,),
    ),
    # Where the strip drawer draws a hot cue's tag, from the test whether it is
    # shown to the call that draws its letter.
    'gridtag': Mod(
        what='hot cue tags clear of the phrase markers',
        target='gui',
        fw_versions=('1.81',),
        sig=[
            0xE200, 0x2228, 0x893E, 0xE310, 0xE000, 0x33FC, 0x2300, 0x8031,
            0x8032, 0x6083, 0x8033, 0x7FFC, 0xD27D, 0x54F5, 0xE501, 0x2F42,
            0xD67C, 0x460B, 0x6422, 0x7FF8, 0x62F3, 0x7210, 0x6522, 0x5721,
            0x2F52, 0x5B22, 0xD576, 0x6452, 0x1F71, 0x1FB2, 0xDB76, 0x4B4B,
            0x7F0C, 0x7C01, 0xE00B, 0x1FC1, 0x81F6, 0x7FFC, 0x5CF1, 0xE501,
            0xD66F, 0x6462, 0xD16F, 0x410B, 0x2FC2, 0x7FF8, 0x62F3, 0x7210,
            0x6122, 0x5C21, 0x2F12, 0x5122, 0xD769, 0x6472, 0x1FC1, 0x4B0B,
            0x1F12, 0x7F0C, 0x55D1, 0xDD65, 0x57F8, 0x7504, 0x64D2, 0xD266,
            0x420B, 0x66E3, 0x4910, 0x8D02, 0x7A01, 0xAE48, 0x0009,
        ],
        start=1,            # `tst r2,r2`, the tag shown or not
        end=66,             # through the letter's call, to the cue loop's `dt`
        args=[],
        literal=False,
        imports=(DRAW_CONTEXT, SET_PEN, FILL_RECT, CUE_LETTER),
    ),
}
