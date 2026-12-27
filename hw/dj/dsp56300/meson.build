# SPDX-License-Identifier: GPL-2.0-or-later
# The DSP56300 core (a DSP56371 in these players) and its x86_64 JIT, for the
# SH7263 boards (CDJ-850, CDJ-350) and the CDJ-400's ColdFire board.
sh4_ss.add(when: 'CONFIG_CDJ850', if_true: files('dsp56300.c', 'dsp56300_core.c'))
m68k_ss.add(when: 'CONFIG_CDJ400', if_true: files('dsp56300.c', 'dsp56300_core.c'))
