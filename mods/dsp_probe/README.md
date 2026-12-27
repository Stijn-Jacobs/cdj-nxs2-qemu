# dsp_probe

A test of patching the CDJ-850's audio DSP (DSP56371), for mod authors: the
player sounds and works as without it.

| | |
|---|---|
| knob | `CDJ_MAIN_DSPPROBE` |
| on / off | `1` / `0` |
| default | off |

**Turning it on.** `./setup.sh --model cdj850` asks about it in step 7 and saves
the answer to `cdj.conf`; `./setup.sh --reconfigure` asks again. For one run,
`CDJ_MAIN_DSPPROBE=1 ./start.sh --model cdj850`.

**What it changes.** A NOP in the main loop of the DSP program (`P:$01EA`) becomes
a call to a subroutine that returns at once, in the zeroed words at `P:$0080`
(`cdj850/patch.py`). `python modtools/patch_update.py --model cdj850 C850MAIN.UPD
out.UPD dsp_probe` writes it into a real update (firmware 1.13).

Back to the [mods](../../docs/mods.md).
