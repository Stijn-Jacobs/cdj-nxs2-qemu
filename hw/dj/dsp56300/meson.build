# SPDX-License-Identifier: GPL-2.0-or-later
# The DSP56300 core (a DSP56371 in these players) and its x86_64 JIT.
foreach dsp56300_ss : [sh4_ss, m68k_ss]
  dsp56300_ss.add(when: 'CONFIG_CDJ_DSP56300', if_true: files('dsp56300.c', 'dsp56300_core.c'))
endforeach
