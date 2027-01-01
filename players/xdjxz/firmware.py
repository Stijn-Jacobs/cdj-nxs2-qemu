# SPDX-License-Identifier: GPL-2.0-or-later
"""What the mods of the XDJ-XZ share: where its mixer MCU's program is in the
image of that chip's flash (MIXER.bin in the update, 1.26)."""
from sigfind import ImageProfile

# The loader at 0 copies the program from 0x20000 on to RAM by the table behind
# the entry point; the same kind of table, for the same chip, as the
# CDJ-2000NXS2's display program has.
MIXER_PROFILE = ImageProfile(flash_base=0, loadtab_off=0x20010, loadtab_n=16, ram_base=0x1C000000, ram_end=0x1C180000)
