# Shared by the boards

A board describes itself with a `CdjBoardDesc` (`cdj_common.h`); nothing in this
folder knows a firmware address.

| files | what they do |
|---|---|
| `sh4_*`, `sh4a_dmac` | start an SH board, and its interrupts, timers and DMA |
| `cdj_pnl_*`, `cdj_panelkeys.h`, `cdj_gui_keys` | the front panel: the link to it, keys, touch and lamps |
| `usb_r8a66597`, `usbf_*` | USB, for the stick and for the port to a computer |
| `cdj_ether`, `cdj_netsim` | network, and several players in one process |
| `cdj_ata`, `cdj_auth_chip` | the disc drive and the authentication chip |
| `cdj_host_audio*`, `cdj_loop_mute`, `cdj_booth_tap`, `cdj_speaker_chr` | sound to the computer, to the program that mixes several decks, or back from it to the mixer's board |
| `cdj_aisboot_chr`, `uhpi_link`, `cdj_panel_chr` | links to chips that run in another process |
| `cdj_env`, `cdj_plugin_regs`, `cdj_mpoke`, `cdj_mmio_trace`, `cdj_unimp_log.h` | settings and debugging |
| `cdj_web`, `cdj_link_ring` | the browser build |
| `fpga_window.h`, `serial_flash.h` | two parts of the older DJM mixers, for `k0rrun` and `c6747run` |
