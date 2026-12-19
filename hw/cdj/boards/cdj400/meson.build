# SPDX-License-Identifier: GPL-2.0-or-later
# The CDJ-400 MAIN board (ColdFire MCF5249), a machine of qemu-system-m68k, in
# bring-up. The hw/cdj/common/ files it shares are listed in common/meson.build.
m68k_ss.add(when: 'CONFIG_CDJ400', if_true: files('board.c', 'dsp_shi.c', 'fpga.c', 'mcf5249.c', 'td242lp.c'))
