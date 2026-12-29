# Analog Devices Blackfin BF531

The core and its chip in plain C, without QEMU headers, so it builds and runs on
its own. `boards/cdj2000/display_bf531.c` connects it to QEMU.

`bfinrun` runs an image without a player, and `bfin_gdb.c` lets gdb attach.

    make -C hw/dj/bfin O=/tmp/bfin check
