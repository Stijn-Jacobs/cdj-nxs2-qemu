# SPDX-License-Identifier: GPL-2.0-or-later
# The TI 66AK2G (Cortex-A15 and C66x) and the machine cdj-k2g around it, in
# qemu-system-aarch64 and qemu-system-arm. The DMA controller, the stub and the UART's extra registers
# are the AM335x's (am335x/), the access trace is common/'s.
arm_common_ss.add(declare_dependency(include_directories: include_directories('../common')))
arm_common_ss.add(when: 'CONFIG_CDJ_K2G', if_true: files(
  'k2g.c', 'k2g_gpio.c', 'k2g_i2c.c', 'k2g_panel.c', 'k2g_qspi.c', 'k2g_spi.c', 'k2g_sysctl.c', 'k2g_timer.c',
))
