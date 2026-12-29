# TI C66x DSP

The processor core with its JIT, and the peripherals of the C6655 (`soc_*`).
The C674x is a subset of the C66x, so this core runs those chips too.

It is built three ways:

- into QEMU, as a library (`install_machine.sh` writes its `meson.build`,
  because it holds paths of your computer);
- as `c6747run`, a program that runs a mixer's DSP beside the player, linked to
  it by sockets;
- as `c6xrun` and `c6xreplay`, for testing without a player.

| files | what they are |
|---|---|
| `c66x_*.c` | the core ([how it works](c66x_core.md)) |
| `c66x_native*.c` | fast versions of routines in the players' DSP programs, found by signature |
| `tools/dsp_jitgen.py` | writes the [DSP module](../../../docs/dsp-module.md) |
| `binutils/` | instruction tables from GNU binutils |

    make -C hw/dj/c6x O=/tmp/c6x ext-test
