# SPDX-License-Identifier: GPL-2.0-or-later
# The i.MX RT10xx (Cortex-M7) machine, imxrt10xx, in qemu-system-arm and
# qemu-system-aarch64. The M-profile core and the i.MX GPIO, GPT and eLCDIF
# models are QEMU's.
arm_common_ss.add(when: 'CONFIG_CDJ_IMXRT', if_true: files(
  'imxrt.c', 'imxrt_adc.c', 'imxrt_dsprom.c', 'imxrt_edma.c', 'imxrt_enc.c', 'imxrt_flexspi.c', 'imxrt_image.c',
  'imxrt_lpi2c.c', 'imxrt_lpspi.c', 'imxrt_lpuart.c', 'imxrt_pit.c', 'imxrt_pxp.c',
  'imxrt_qtmr.c', 'imxrt_regs.c',
))
