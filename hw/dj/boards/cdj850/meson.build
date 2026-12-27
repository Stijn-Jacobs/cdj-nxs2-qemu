# SPDX-License-Identifier: GPL-2.0-or-later
# The CDJ-850 MAIN board (SH7263/SH-2A), in bring-up.
sh4_ss.add(when: 'CONFIG_CDJ850', if_true: files('board.c', 'dsp56371.c', 'xc/adc.c', 'xc/cmt.c', 'xc/dmac.c', 'xc/dsp_shi.c', 'xc/intc.c', 'xc/loader.c', 'xc/mtu2.c', 'xc/panel_display.c', 'xc/panel_link.c', 'xc/panel_peer.c', 'xc/port.c', 'xc/scif.c', 'xc/ser.c', 'xc/ssi.c', 'xc/usb.c', 'xc/vfd.c'))
if cdj_web
  sh4_ss.add(when: 'CONFIG_CDJ850', if_true: files('web_main.c'))
endif
