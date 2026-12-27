# SPDX-License-Identifier: GPL-2.0-or-later
"""What the CDJ-900's mods share: the shape of its MAIN image (v4.32)."""
import modelfw

from players.cdj2000 import firmware as cdj2000
from players.cdj2000nxs2 import firmware as cdj2000nxs2

# MAIN is unpacked to DRAM at 0x04000000 and runs from there.
MAIN_PROFILE = modelfw.main_profile('cdj900')

# The RTOS keeps SR in the same routine as on the CDJ-2000NXS2, and the
# firmware stores its own MAC with the same routine, so the NXS2's anchors find
# this image's slot and MAC buffer (launcher/sites.py). Its idle task is the
# CDJ-2000's, so that anchor finds the loop MAIN may halt in.
LAUNCHER = dict(sr_save_slot=cdj2000nxs2.LAUNCHER['sr_save_slot'],
                own_mac=cdj2000nxs2.LAUNCHER['own_mac'],
                main_idle=cdj2000.MAIN_IDLE)

# The DSP program is the CDJ-2000's byte for byte.
DSP_IDLE = cdj2000.DSP_IDLE
DSP_CREG9 = cdj2000.DSP_CREG9
