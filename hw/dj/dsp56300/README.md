# Freescale DSP56300

The core of the DSP56371: an interpreter (`dsp56300_core.c`) and a JIT for x86_64
hosts (`dsp56300_jit_x64.h`). Other hosts use the interpreter. The DSP's ports
belong to the board that wires them, in `boards/`.

`tests/boards/test_dsp_jit.py` compares the JIT with the interpreter.
