# The emulated hardware

The boards and chips that QEMU does not have itself. Which player has which
chip is in [Platforms](../../docs/platforms.md); this page is about the code.

| folder | what it is | built into |
|---|---|---|
| [`boards/`](boards/README.md) | one folder per main board: its memory map and what is wired to it | the QEMU of its main CPU |
| [`common/`](common/README.md) | what several boards share: boot, front panel, USB, network, sound out | the same |
| [`c6x/`](c6x/README.md) | TI C66x DSP core, and the C6655 around it | `qemu-system-sh4`, `c6747run` |
| [`c67x/`](c67x/README.md) | TI C6747 and C6727, on the core in `c6x/` | `qemu-system-sh4` |
| [`dsp56300/`](dsp56300/README.md) | Freescale DSP56300 core | `qemu-system-sh4eb`, `qemu-system-m68k` |
| [`bfin/`](bfin/README.md) | Analog Devices Blackfin BF531 | `qemu-system-sh4` |
| [`m16c/`](m16c/README.md) | Renesas M16C/63 | `qemu-system-sh4` |
| [`78k0r/`](78k0r/README.md) | Renesas 78K0R/KG3 | nothing yet: a program of its own |
| [`sh7269/`](sh7269/README.md) | Renesas SH7269 peripherals | `qemu-system-sh4eb` |
| [`am335x/`](am335x/README.md) | TI AM335x peripherals | `qemu-system-aarch64`, `qemu-system-arm` |
| [`k2g/`](k2g/README.md) | TI 66AK2G peripherals and machine | the same |
| [`imxrt/`](imxrt/README.md) | NXP i.MX RT10xx peripherals and machine | the same |

## Which chips a board gets

[`Kconfig`](Kconfig) has one entry per board and one per chip. A board selects
its chips, and a chip folder's `meson.build` asks only whether its chip was
selected. A new board on known chips is therefore a folder in `boards/`, an
entry in `Kconfig` and a `subdir()` line in `meson.build`; the chip folders stay
as they are.

## How it gets into QEMU

`scripts/build/install_machine.sh` copies this tree into the QEMU source, as
`hw/sh4/cdj/`, before every build. Edit the files here, never the copy.
Changes to QEMU's own files are in [`hw/patches/`](../patches/).
