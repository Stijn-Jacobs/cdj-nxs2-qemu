# SPDX-License-Identifier: GPL-2.0-or-later
"""What the CDJ-2000's mods share: the shape of its MAIN image (v4.33)."""
from dsppatch import DspFunction, DspLoop
import modelfw
from sigpatch import Anchor

from players.cdj2000nxs2 import firmware as cdj2000nxs2

# MAIN is unpacked to DRAM at 0x04000000 and runs from there.
MAIN_PROFILE = modelfw.main_profile('cdj2000')

# MAIN's idle task on the SH7763 players: the CDJ-2000NXS2's loop with two
# checks a pass, its head jsr @r11.
MAIN_IDLE = Anchor(sig=[0x4B0B, 0x7D01, 0x016A, 0x21E9, 0x4C0B, 0x416A, 0x046A, 0x3DA6], index=0, literal=False)

# The RTOS keeps SR in the same routine as on the CDJ-2000NXS2, and the
# firmware stores its own MAC with the same routine, so the NXS2's anchors find
# this image's slot and MAC buffer (launcher/sites.py).
LAUNCHER = dict(sr_save_slot=cdj2000nxs2.LAUNCHER['sr_save_slot'],
                own_mac=cdj2000nxs2.LAUNCHER['own_mac'],
                main_idle=MAIN_IDLE)

# The C6727's second image, which MAIN sends in 32 KiB chunks for the loader to
# copy to SDRAM at 0x80000000, found by its first words, and in it the main
# loop the program polls in (launcher/sites.py), B15 0x100064B0 at its head.
DSP_IDLE = DspLoop(
    program='0fbc1059,05bf54f5,059021a0,067d4075,063ec2f6,06100226,06fd2075,033d62f7', load=0x80000000,
    sig='0180??6c,00006000,018c2264,00006000,01bc42f4,00002000,0200??6e,00006000,'
        '021002e6,00006000,023c22f6,00002000,023c42e6,00006000,00102a5a,3????d10', off=0,
    stack=(0x10005000, 0x10006600))

# The function that moves its argument into control register 9, which the DSP
# core does not decode (its mvc is at +0x10 of the sig): the dMAX trigger the
# board stands in for (CDJ_C6727_CREG9).
DSP_CREG9 = DspFunction(
    program=DSP_IDLE.program, load=DSP_IDLE.load,
    sig='07bd09c2,023c22f4,00002000,029011a2,049403a2,00002000,000c0362,07bd0942', off=0)
