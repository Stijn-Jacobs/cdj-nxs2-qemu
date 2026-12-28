# example

> **This folder is a template, not a mod.** It sits under `docs/` so that
> nothing loads it: setup, start and the rig read `mods/*/mod.conf`, and
> `patch_main.py`, `patch_gui.py`, `patch_update.py`, the validator and the
> browser export read `mods/*/<player>/patch.py`. To start a mod from it:
>
> 1. Copy the folder to `mods/<your_mod>/` (lower case, `_` between words).
> 2. Rename the routine `example` everywhere: the `MODS` key in
>    `cdj2000nxs2/patch.py`, the files `main_example.s` / `.bin`, the label in
>    the `.s`, and the knob `CDJ_MAIN_EXAMPLE` in `mod.conf`. A display
>    routine is `gui_<name>.s` with the knob `CDJ_GUI_<NAME>` and
>    `target='gui'`.
> 3. Write the routine, then `python3 modtools/assemble.py main`
>    (`gui` for a display routine; both need `sh4-linux-gnu-as`). The `.bin`
>    is committed so patching needs no cross tools, and CI fails a `.bin`
>    that is not its `.s` assembled.
> 4. In `mod.conf`, `MOD_NAME`, `MOD_BLURB` and `MOD_GUIDE` give the words the
>    browser pages show the mod with, and `MOD_BROWSER=no` is for a mod the
>    emulator page cannot run (one that needs the network or a USB host). The
>    pages build their list from the folders, so nothing else is edited.
> 5. `python3 -m pytest tests/mods tests/launcher/test_launcher_mods.py tests/web`.
> 6. [Before you flash](../../docs/mods.md#before-you-flash): the static checks, then
>    `scripts/run/mod_gate.sh <your_mod> <stick.img>`.
>
> Then replace this box with the page below, filled in, and add a row for the
> mod to [the list of mods](../../docs/mods.md).

One paragraph: what the deck does with the mod on that it does not do
without it, and which player and firmware it is for.

| | |
|---|---|
| knob | `CDJ_MAIN_EXAMPLE` |
| on / off | `1` / `0` |
| default | off |

**Turning it on.** `./setup.sh` asks about it in step 7 and saves the answer to
`cdj.conf`; `./setup.sh --reconfigure` asks again. For one run,
`CDJ_MAIN_EXAMPLE=1 ./start.sh`.

**What it changes.** Where each routine hooks the firmware, what it reads and
writes there, and the evidence for each address (`cdj2000nxs2/patch.py`).
`python modtools/patch_update.py C2KNXS2.UPD out.UPD example` writes it into a
real update (firmware 1.87).

Not tried on a real deck.

Back to the [mods](../../docs/mods.md).
