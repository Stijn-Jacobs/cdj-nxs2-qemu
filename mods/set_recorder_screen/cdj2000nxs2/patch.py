# SPDX-License-Identifier: GPL-2.0-or-later
"""set_recorder_screen on the CDJ-2000NXS2: a hook in MAIN 1.87 that sends what
set_recorder is doing along in the deck state, and three display routines
(1.81) that take it out, draw it and take the drawing away."""
from players.cdj2000nxs2.firmware import BRIGHTNESS, DJCONT_PASS, TICK
from sigfind import Anchor, FreeEnd
from sigpatch import Mod

# The word in which set_recorder leaves the address of its status block.
STATUS = (0x081FB4FC, FreeEnd(-0x4B04))

# TAG LIST's key state and INFO's behind it, as set_recorder has them.
KEYS = (0x0B54C9B4, Anchor(sig=[0xED05, 0x4A18, 0xDE40, 0x7ACC, 0xDC40, 0xDB41, 0x60E2, 0x8806, 0x893C, 0x0A07],
                           index=4, literal=True, delta=-0x148))

# Where a new deck state arrives (bpm_decimals sits there too), the painter of
# the play screen's small windows past the one that opens them, and the
# function that closes those.
ARRIVAL = dict(
    sig=[0xDC63, 0x61C2, 0xE66A, 0xDE66, 0x4108, 0x65E3, 0x7508, 0x351C, 0xD466, 0xDD66, 0x4D0B, 0x4608],
    start=1,
    end=8,
)
PAINTER = dict(
    sig=[0xD369, 0x434B, 0xD369, 0x434B, 0xDC69, 0x32C1, 0x601C, 0x2228, 0x8905],
    start=0,
    end=7,
)
CLOSER = dict(
    sig=[0x2FD6, 0x2FE6, 0x4F22, 0xD651, 0x6462, 0xED00, 0x34D0, 0x8905, 0xD24F, 0x424B],
    start=0,
    end=6,
)
ARRIVAL_AT = (0x0E5015F8, Anchor(sig=ARRIVAL['sig'][8:], index=0, literal=False, delta=-14))
PAINTER_AT = (0x1C008A14, Anchor(sig=PAINTER['sig'][7:] + [0x0500, 0x0258], index=0, literal=False, delta=-14))


def entry(address, *sig):
    """A firmware function by its first instructions."""
    return address, Anchor(sig=list(sig), index=0, literal=False)


# The display's windows, its pen and its text, as its own messages use them.
WINDOW_OPEN = entry(0x0E507C90, 0x2FC6, 0x2FD6, 0x2FE6, 0x4F22, 0x7FA8, 0xD61C)
WINDOW_CLOSE = entry(0x0E50812A, 0x2FE6, 0x4F22, 0xD641, 0x6262, 0x2228, 0x8F02, 0x6E43, 0xA044)
WINDOW_SHOW = entry(0x0E5059B0, 0x2FC6, 0x2FD6, 0x2FE6, 0x4F22, 0xD130, 0x6212, 0x6C63, 0x6D53, 0x2228, 0x8F02,
                    0x6E43, 0xA02D)
SET_PEN = entry(0x0E505A2E, 0x2FD6, 0x2FE6, 0x4F22, 0x7FF0, 0xD611, 0x6262, 0x6D53, 0x2228, 0x8F02, 0x6E43, 0xA0B0)
FILL_RECT = entry(0x0E507AB8, 0x4F22, 0xD60F, 0x6262, 0x2228, 0x895E)
LANGUAGE = entry(0x0E51AEFE, 0xD603, 0x000B, 0x6062, 0x0E59)
FONTS = entry(0x0E513F10, 0xE048, 0x4508, 0x4008, 0x4480)
FONT = entry(0x0E513F22, 0xD620, 0x4408, 0x6043, 0x000B, 0x006E, 0xE00C)
LETTER_SIZE = entry(0x0E506A70, 0x2FE6, 0x4F22, 0xD65D, 0x6262, 0x2228, 0x8F02, 0x6E43, 0xA01E)
TEXT_WIDTH = entry(0x0E506C1C, 0x2FC6, 0x2FD6, 0x2FE6, 0x4F22, 0xD19A, 0x6212, 0x6D63, 0x6C53, 0x2228, 0x8F02,
                   0x6E43, 0xA02D)
TEXT = entry(0x0E50795C, 0x2FA6, 0x2FB6, 0x2FC6, 0x2FD6, 0x2FE6, 0x4F22, 0x7FFC, 0xD163, 0x6212, 0x6B73)
TEXT_LAYER = (0x0E598F8C, Anchor(sig=[0xD162, 0x6512, 0x1FC2, 0x1F63, 0xD661, 0xD762], index=0, literal=True))

# The display's clock in ms, as its get_tim call reads it.
CLOCK = (0x0F6D3EAC, Anchor(sig=[0xD195, 0xD595, 0xD796, 0x5211, 0x5651, 0x2741], index=0, literal=True, delta=4))

MODS = {
    'recsend': Mod(
        what="set_recorder's status for the display",
        target='main',
        fw_versions=('1.87',),
        hook=True,
        imports=(TICK, STATUS, KEYS, BRIGHTNESS),
        **DJCONT_PASS,
    ),
    'rectake': Mod(
        what="set_recorder's status from the deck state",
        target='gui',
        fw_versions=('1.81',),
        hook=True,
        imports=(CLOCK,),
        **ARRIVAL,
    ),
    'recshow': Mod(
        what='a row and a question about the recording on the play screen',
        target='gui',
        fw_versions=('1.81',),
        hook=True,
        imports=(ARRIVAL_AT, CLOCK, WINDOW_OPEN, WINDOW_CLOSE, WINDOW_SHOW, SET_PEN, FILL_RECT, LANGUAGE, FONTS, FONT,
                 LETTER_SIZE, TEXT_WIDTH, TEXT, TEXT_LAYER),
        **PAINTER,
    ),
    'recclose': Mod(
        what='that row away with the play screen',
        target='gui',
        fw_versions=('1.81',),
        hook=True,
        imports=(PAINTER_AT, WINDOW_CLOSE),
        **CLOSER,
    ),
}
