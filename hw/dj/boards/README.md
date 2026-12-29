# Boards

One folder per main board, named after the first player on it. Other players on
the same board differ by their [model profile](../../../models/README.md) alone.

`board.c` makes the machine: its memory map, its flash and the chips it is wired
to (`djm900nxs2.c` and `mixer.c` in the two mixer folders). The files beside it
are what only this board has.

- `cdj900/` builds on `cdj2000/`, `cdj350/` on `cdj850/`, and `xdj1000/` on the
  SH7724 peripherals in `nxs2/`.
- `nxs2/` holds two machines: MAIN and the display processor (`sh7269gui.c`).
- `nxs2/standin/` answers for the DSP when its program does not run, and
  `nxs2/diag/` has the traces and dumps.
- The CDJ-400 has [notes of its own](cdj400/README.md).
