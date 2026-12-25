# SPDX-License-Identifier: GPL-2.0-or-later
"""What the CDJ-2000NXS's mods share: the shape of its MAIN image (v1.44)."""
from dsppatch import DspLoop
import modelfw

from players.cdj2000 import firmware as cdj2000
from players.cdj2000nxs2 import firmware as cdj2000nxs2

# MAIN is unpacked to DRAM at 0x04000000 and runs from there. Its longest erased
# run, 174 KiB, fills up to 0x04100000 behind a table of coefficients at
# 0x040D57C4. Some of those read as loads of a literal just past the table, so
# the routines go in from the next 4 KiB page on, which nothing points into.
MAIN_PROFILE = modelfw.main_profile('cdj2000nxs', room=(0x040D6000, 0x04100000))

# The RTOS keeps SR in the same routine as on the CDJ-2000NXS2, and the
# firmware stores its own MAC with the same routine, so the NXS2's anchors find
# this image's slot and MAC buffer (launcher/sites.py).
LAUNCHER = dict(sr_save_slot=cdj2000nxs2.LAUNCHER['sr_save_slot'],
                own_mac=cdj2000nxs2.LAUNCHER['own_mac'],
                main_idle=cdj2000.MAIN_IDLE)

# The DSP program MAIN copies to the C6747's SDRAM at 0xC0000000, found by its
# first words, and in it the 36-cycle main loop that polls a flag the interrupt
# handlers set (launcher/sites.py): a pass touches no bus address and stores
# only to its stack, B15 0x11805AE0 at the head. The CDJ-900NXS, the XDJ-1000,
# the XDJ-1000MK2 and the XDJ-700 carry builds of the same program, with the
# loop at their own addresses.
DSP_IDLE = DspLoop(
    program='000ed02a,0008c06a,00000362,004003e2,028003a2,0c6e4c6e,0c6e0c6e,ec000000', load=0xC0000000,
    sig='008ca362,01bc94f6,0180??6c,020c2264,023c42f4,020c0264,dc4dac45,e8100000,'
        '00102a5a,202ca120,6c6edc4d,00104a5a,3ff6a120,2626bc0d,00004000,e4800000', off=0xC,
    stack=(0x11804AE0, 0x11805C00))
