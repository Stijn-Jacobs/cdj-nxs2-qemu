# SPDX-License-Identifier: GPL-2.0-or-later
"""What the CDJ-850's mods share: the shape of its MAIN and DSP images (v1.13)."""
from dsppatch import DspShiProfile
from sigpatch import Cave, ImageProfile

# Firmware 1.13 addresses a mod is likely to need (MAIN image, load 0x0C000000).
# Player and transport state, bytes unless noted:
#   0x0CE6D25A  1 in USB/data mode, 0 in CD mode (set by 0x0C0EEFB0)
#   0x0CE6D25F  player state: 2 loading, 3 playing, 4 or 5 paused (CDJ or
#               VINYL mode), 6 cued, 0x0A USB browse. The deck starts playing
#               by itself once 75 sectors are buffered (0x0C0EAE2A..0x0C0EAE7A)
#   0x0CE6D0DD  1 = REMAIN, 0 = elapsed (toggled at 0x0C0D9194)
#   0x0CE6D0DE  1 = VINYL jog mode (the factory default), 0 = CDJ
#   0x0CE6D0DF  A.CUE on (toggled at 0x0C0D91E4)
#   0x0CE6D0E0  MASTER TEMPO on (toggled at 0x0C0D8D78)
#   0x0CE6D0E1  tempo range: 1 = +-6, 2 = +-10, 3 = +-16, 4 = WIDE
#   0x0CE6D0F3  platter touched
#   0x0CE6CA48  tempo fader sample (halfword, 0x8000 centre)
#   0x0CE6C938  halfword sent to the DSP: bit 15 HOLD
#   0x0CE6C940  24-bit speed sent to the DSP (0x080000 = 1.0x)
# Routines: 0x0C0D59B8 speed and HOLD calculator, run every player tick;
# 0x0C0D8D78 TEMPO and MASTER TEMPO handler; 0x0C0DEB50 PLAY/PAUSE;
# 0x0C0DC996 CUE; 0x0C0DD978 player tick and jog bend; 0x0C0D7464 sends a
# command to the audio task through mailbox 2. User settings are read with
# 0x0C08EFE0 from RAM at 0x0C9DA23C, defaults loaded at 0x0C08F294.
# The PCM sector ring (2400 entries of 0x930 bytes, one CD sector each) runs
# 0x0C1E8E5C..0x0C74B05C; the play and write indices are halfwords at
# 0x0C7F645C and 0x0C7F645E.

# MAIN runs in place from flash 0x0C000000 on the big-endian SH7263 (SH-2A).
# Erased flash in the image is sparse, so routines go into six unused debug
# shell handlers (1,118 bytes) that only the shell command table points to.
MAIN_PROFILE = ImageProfile(
    flash_base=0x0C000000, loadtab_off=0, loadtab_n=0,
    ram_base=None, ram_end=None, byteorder='>',
    cave=Cave(
        handlers=(b'show semaphore info', b'show event flag info',
                  b'show data queue info', b'show mail box info',
                  b'show mutex info'),
        end=b'show message buffer info',
        sha256='891c18aac15fe3179e6b6f72df866a24c9bdb443359cfdd63fe2465e0ee6bba8',
    ),
)

# The DSP56371 program MAIN uploads over SHI as four contiguous big-endian
# segments (0x0C155B28..0x0C1593A1, 0x3879 bytes). Segments 1-3 are stage
# loaders that re-enter the DSP bootstrap ROM via JMP $FF0000; segment 4 holds
# the main application with unused zero vector space P:0080..P:00FE.
DSP_PROFILE = DspShiProfile(
    head=(0x000009, 0x000000, 0x300013, 0x04D03F),
    length=0x3879,
    seg_count=4,
    free=(0x0080, 0x00FE),
)
