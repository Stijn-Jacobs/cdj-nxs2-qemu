# SPDX-License-Identifier: GPL-2.0-or-later
# The Renesas SH7269 (SH-2A) blocks the boards built on it share: the NXS2
# display processor (boards/nxs2) and the XDJ-XZ mixer MCU (boards/xdjxz).
sh4_ss.add(when: 'CONFIG_SH7269', if_true: files(
  'sh7269_adc.c', 'sh7269_cmt.c', 'sh7269_dmac.c', 'sh7269_intc.c',
  'sh7269_irq.c', 'sh7269_mtu2.c', 'sh7269_port.c', 'sh7269_rspi.c',
  'sh7269_scif.c', 'sh7269_spiflash.c', 'sh7269_ssif.c',
))
sh4_ss.add(when: ['CONFIG_SH7269', 'CONFIG_I2C'], if_true: files('sh7269_iic3.c'))
