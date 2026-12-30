# SPDX-License-Identifier: GPL-2.0-or-later
# The TI 66AK2G (Cortex-A15 and C66x) and the machine cdj-k2g around it, in
# qemu-system-aarch64 and qemu-system-arm. The DMA controller, the stub and the UART's extra registers
# are the AM335x's (am335x/); common/ has the access trace, the fader board and the host's voice.
arm_common_ss.add(declare_dependency(include_directories: include_directories('../common')))
arm_common_ss.add(when: 'CONFIG_CDJ_K2G', if_true: files(
  '../common/i2c_regs.c', 'k2g.c', 'k2g_dsp.c', 'k2g_dss.c', 'k2g_gpio.c', 'k2g_i2c.c', 'k2g_mcasp.c', 'k2g_panel.c', 'k2g_qspi.c', 'k2g_spi.c', 'k2g_sysctl.c', 'k2g_timer.c',
))
# The DSP's core and its interrupt controller, the library the SH-4 boards use.
arm_common_ss.add(when: 'CONFIG_CDJ_K2G', if_true: declare_dependency(link_with: cdjc6x))
