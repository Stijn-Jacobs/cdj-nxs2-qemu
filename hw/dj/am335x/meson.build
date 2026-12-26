# SPDX-License-Identifier: GPL-2.0-or-later
# The TI AM335x blocks the boards of qemu-system-aarch64 and qemu-system-arm
# share: the DJM-900NXS2's main CPU (boards/djm900nxs2) is one, and the 66AK2G
# (k2g) has its DMA controller and UART.
arm_common_ss.add(declare_dependency(include_directories: include_directories('.')))
arm_common_ss.add(when: ['CONFIG_SERIAL_MM', 'CONFIG_PFLASH_CFI01'], if_true: files(
  'am335x_cm.c', 'am335x_edma.c', 'am335x_gpio.c', 'am335x_i2c.c', 'am335x_intc.c',
  'am335x_mcspi.c', 'am335x_stub.c', 'am335x_timer.c', 'am335x_uart_ext.c',
))
