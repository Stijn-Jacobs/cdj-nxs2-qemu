# SPDX-License-Identifier: GPL-2.0-or-later
# The C67x-family DSPs of the SH7763 and SH7724 boards (boards/cdj2000,
# boards/cdj900, boards/xdj1000) on the C66x core. c6x/Makefile takes the
# EDMA3 from here for the mixers' DSP programs.
sh4_ss.add(when: 'CONFIG_CDJ2000', if_true: files(
  'dsp_host.c', 'dsp_c6747.c', 'dsp_edma3.c', 'dsp_c6727.c', 'dsp_dmax.c', 'dsp_audio_out.c',
))
