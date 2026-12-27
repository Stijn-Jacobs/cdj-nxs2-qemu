# SPDX-License-Identifier: GPL-2.0-or-later
"""bpm_decimals on the CDJ-2000NXS2: a hook in MAIN 1.87 that sends the BPM to
hundredths along in the deck state, and two display routines (1.81) that take
it out as the state arrives and draw the readout with two decimals."""
from players.cdj2000nxs2.firmware import PAD_MODES
from sigfind import Anchor
from sigpatch import Mod

# The BPM x 1000000, where the BPM function stores it.
BPM_MILLIONTHS = (0x0B568C7C, Anchor(sig=[0xD17F, 0xD27F, 0x0E07, 0x051A, 0x2152, 0x352C], index=0, literal=True))

# The screen's brightness in percent, as its getter reads it (its setter and
# the next function follow).
BRIGHTNESS = (0x10DC1540, Anchor(sig=[0xD63D, 0x000B, 0x6062, 0xD23B, 0x000B, 0x2242, 0xD036, 0x000B, 0x0009],
                                 index=0, literal=True))

# "Draw an image widget" past the head the call takes the place of, and that
# head: found by the body, which stays as it is.
BODY = [0xD27D, 0x6122, 0x6D53, 0x5C22, 0x5423, 0x5B21, 0x2F12, 0x1FC2]
WIDGET_BODY = (0x0E5186AC, Anchor(sig=BODY, index=0, literal=False))
WIDGET_HEAD = (0x0E51869C, Anchor(sig=BODY, index=0, literal=False, delta=-16))

MODS = {
    'bpm100': Mod(
        what='BPM to hundredths for the display',
        target='main',
        fw_versions=('1.87',),
        hook=True,
        imports=(BPM_MILLIONTHS, BRIGHTNESS),
        **PAD_MODES,
    ),
    # The head of "draw an image widget": its pushes and its stack frame. The
    # routine is the function from there on, so the call only hands it PR.
    'bpmdraw': Mod(
        what='BPM readout with two decimals',
        target='gui',
        fw_versions=('1.81',),
        sig=[0x2FB6, 0x2FC6, 0x2FD6, 0x2FE6, 0x4F22, 0x03F0, 0xFF64, 0x3F3C] + BODY,
        start=0,
        end=8,
        args=[0x4F22],      # sts.l pr,@-r15
        imports=(WIDGET_BODY,),
    ),
    # A new deck state's arrival: from the load of the message's place in the
    # buffer, into r1, which the jump to the hook uses, to the last step of the
    # copy's source, before the copy itself.
    'bpmtake': Mod(
        what='BPM hundredths from the deck state',
        target='gui',
        fw_versions=('1.81',),
        sig=[0xDC63, 0x61C2, 0xE66A, 0xDE66, 0x4108, 0x65E3, 0x7508, 0x351C, 0xD466, 0xDD66, 0x4D0B, 0x4608],
        start=1,
        end=8,
        hook=True,
        imports=(WIDGET_HEAD,),
    ),
}
