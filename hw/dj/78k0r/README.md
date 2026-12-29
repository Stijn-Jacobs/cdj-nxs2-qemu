# Renesas 78K0R/KG3

The panel processor of the DJM-850 and the DJM-900NXS, in plain C without QEMU
headers.

There is no `meson.build` because it is not part of QEMU: no machine here uses it
yet. The `Makefile` builds it as programs of its own, `k0rrun` to run an image
and `k0rdis` to disassemble one. When a mixer board needs the chip, it gets a
`meson.build` and an entry in [`../Kconfig`](../Kconfig), as `bfin/` and `m16c/`
have.

    make -C hw/dj/78k0r O=/tmp/78k0r check
