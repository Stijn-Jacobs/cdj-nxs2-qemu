# TI 66AK2G

The peripherals of the chip and the machine `cdj-k2g`. The Cortex-A15 is QEMU's.
Each `*_core.h` is one peripheral without QEMU code, which
`tests/boards/test_k2g_blocks.py` compiles and tests by itself; the `.c` file of
the same name connects it to QEMU. The DMA controller comes from
[`../am335x/`](../am335x/README.md).
