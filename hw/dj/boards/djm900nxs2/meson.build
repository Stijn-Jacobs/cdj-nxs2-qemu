# SPDX-License-Identifier: GPL-2.0-or-later
# The Pioneer DJM-900NXS2 mixer's main CPU, a TI AM335x (Cortex-A8), as the
# machine cdj-djm900nxs2 in qemu-system-aarch64 and qemu-system-arm.
# The chip's blocks are in am335x/.
arm_common_ss.add(declare_dependency(include_directories: include_directories('../../common')))
arm_common_ss.add(when: 'CONFIG_DJM900NXS2', if_true: files(
  'djm900nxs2.c',
  '../../common/cdj_aisboot_chr.c', '../../common/cdj_booth_tap.c', '../../common/cdj_env.c',
  '../../common/cdj_host_audio.c', '../../common/cdj_loop_mute.c', '../../common/cdj_speaker_chr.c',
  '../../common/cdj_panel_chr.c', '../../common/uhpi_link.c',
))
