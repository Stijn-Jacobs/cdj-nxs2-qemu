# SPDX-License-Identifier: GPL-2.0-or-later
# The XDJ-1000 MAIN board (SH7724), in bring-up. It reuses the SoC models of
# the NXS2 board, so it selects that board.
sh4_ss.add(when: 'CONFIG_XDJ1000', if_true: files('board.c', 'pfc.c', 'lcdc.c', 'gfx.c'))
