# SPDX-License-Identifier: GPL-2.0-or-later
# Shared by every CDJ MAIN board; each board's Kconfig entry selects CDJ_COMMON.
sh4_ss.add(when: 'CONFIG_CDJ_COMMON', if_true: files(
  'cdj_env.c', 'cdj_plugin_regs.c', 'sh4_board.c', 'sh4_intc.c', 'sh4_periph.c', 'sh4a_dmac.c',
  'cdj_pnl_link.c', 'cdj_pnl_touch.c', 'cdj_pnl_stateout.c', 'cdj_gui_keys.c', 'cdj_ether.c', 'cdj_netsim.c', 'cdj_ata.c', 'cdj_auth_chip.c', cdj_web ? 'cdj_host_audio_web.c' : 'cdj_host_audio.c', 'cdj_loop_mute.c', 'cdj_mpoke.c', 'usb_r8a66597.c',
  'usbf_host.c', 'usbf_r8a66597.c',
))
# The DSP56371 core the SH7263 boards share with the CDJ-400.
sh4_ss.add(when: 'CONFIG_CDJ850', if_true: files('dsp56300.c', 'dsp56300_core.c'))
# What the CDJ-400's ColdFire board (qemu-system-m68k) takes from here.
m68k_ss.add(when: 'CONFIG_CDJ400', if_true: files(
  'cdj_booth_tap.c', 'cdj_env.c', 'cdj_host_audio.c', 'cdj_loop_mute.c',
  'cdj_pnl_stateout.c',
  'dsp56300.c', 'dsp56300_core.c', 'usbf_host.c',
))
if cdj_web
  sh4_ss.add(when: 'CONFIG_CDJ_COMMON', if_true: files('cdj_link_ring.c', 'cdj_web.c'))
else
  sh4_ss.add(when: 'CONFIG_CDJ_COMMON', if_true: files('cdj_booth_tap.c'))
endif
