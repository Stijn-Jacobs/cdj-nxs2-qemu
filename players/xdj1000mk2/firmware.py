# SPDX-License-Identifier: GPL-2.0-or-later
"""What the XDJ-1000MK2's mods share: the shape of its MAIN image (v1.45)."""
import modelfw

from players.cdj2000nxs import firmware as cdj2000nxs
from players.cdj2000nxs2 import firmware as cdj2000nxs2

# MAIN runs in place, as on the CDJ-2000NXS2.
MAIN_PROFILE = modelfw.main_profile('xdj1000mk2')

# The firmware stores its own MAC with the same routine as the CDJ-2000NXS2, so
# the NXS2's anchor finds this image's MAC buffer (launcher/sites.py).
LAUNCHER = dict(own_mac=cdj2000nxs2.LAUNCHER['own_mac'],
                main_idle=cdj2000nxs2.MAIN_IDLE)

# The CDJ-2000NXS's DSP program, in this player's build.
DSP_IDLE = cdj2000nxs.DSP_IDLE
