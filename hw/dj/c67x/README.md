# TI C6747 and C6727

The chips around the core in [`../c6x/`](../c6x/README.md), for boards whose main
CPU loads the DSP through its host port (`dsp_host.c`): the C6747 with its EDMA3,
the C6727 with its dMAX, and the sound output they share. `c6747run` uses
`dsp_edma3.c` as well.

A board includes `c67x.h`.
