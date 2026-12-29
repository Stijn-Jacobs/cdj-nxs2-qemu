# Renesas M16C/63

The core and its chip in plain C, without QEMU headers, so it builds and runs on
its own. `boards/cdj900/display_m16c.c` connects it to QEMU.

`m16crun` runs an image without a player. The M16C/65 (`m16c65.c`) is in that
program only.

    make -C hw/dj/m16c O=/tmp/m16c check
