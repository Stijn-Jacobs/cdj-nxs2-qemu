# SPDX-License-Identifier: GPL-2.0-or-later
# The Pioneer DJM-900NXS2 mixer's main CPU, a TI AM335x (Cortex-A8), as the
# machine cdj-djm900nxs2 in qemu-system-aarch64 and qemu-system-arm. It needs
# no Kconfig entry of its own: the default ARM configuration has the 16550
# and the CFI flash it reuses. The AM335x blocks are generic and live in
# common/, where a second AM335x board can pick them up.
arm_common_ss.add(declare_dependency(include_directories: include_directories('../../common')))
arm_common_ss.add(when: ['CONFIG_SERIAL_MM', 'CONFIG_PFLASH_CFI01'], if_true: files(
  'djm900nxs2.c',
  '../../common/am335x_cm.c', '../../common/am335x_edma.c', '../../common/am335x_gpio.c', '../../common/am335x_i2c.c', '../../common/am335x_mcspi.c', '../../common/am335x_intc.c',
  '../../common/am335x_stub.c', '../../common/am335x_timer.c', '../../common/am335x_uart_ext.c',
  '../../common/cdj_aisboot_chr.c', '../../common/cdj_mmio_trace.c',
))
