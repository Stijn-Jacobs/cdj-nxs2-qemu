# SPDX-License-Identifier: GPL-2.0-or-later
"""The CDJ-2000NXS2's 8 MB NOR flash and the sector its settings are in, from
the firmware's own sector tables (0x080B0978 addresses, 0x080B0B94 sizes):
127 x 64 KB + 8 x 8 KB, top-boot."""

FLASH_SIZE = 0x800000
SETTINGS_OFF = 0x7F6000
SETTINGS_SIZE = 0x2000
