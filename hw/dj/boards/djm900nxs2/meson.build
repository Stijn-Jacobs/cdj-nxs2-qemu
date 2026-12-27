# SPDX-License-Identifier: GPL-2.0-or-later
# The Pioneer DJM-900NXS2 mixer's main CPU, a TI AM335x (Cortex-A8), as the
# machine cdj-djm900nxs2 in qemu-system-aarch64 and qemu-system-arm. It needs
# no Kconfig entry of its own: the default ARM configuration has the CFI
# flash it reuses, and the 16550 am335x/ asks for. The chip's blocks are in am335x/.
arm_common_ss.add(declare_dependency(include_directories: include_directories('../../common')))
arm_common_ss.add(when: ['CONFIG_SERIAL_MM', 'CONFIG_PFLASH_CFI01'], if_true: files(
  'djm900nxs2.c',
  '../../common/cdj_aisboot_chr.c',
  '../../common/cdj_panel_chr.c', '../../common/uhpi_link.c',
))
