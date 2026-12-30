# The DSP module

[Front page](../README.md) › [Documentation](README.md) › The DSP module

This page is for the players whose sound runs on an emulated DSP that needs a
module: the CDJ-2000NXS2, CDJ-2000NXS, CDJ-2000, CDJ-900NXS, CDJ-900,
XDJ-1000MK2, XDJ-1000 and XDJ-700. The other players have no such step, or
[setup](setup.md#the-setup-steps) says what theirs builds.

A deck keeps up with real time only with a native module of the DSP program's
hot code. None is shipped, because it would be derived from Pioneer's code;
setup builds it from your own firmware ([step 5](setup.md#the-setup-steps)) and installs it into
`~/c14gen/` (the downloaded program: into its data folder). A headless deck
plays a track for 45 or 60 seconds, the DSP's hot code is compiled to a native
module from what it ran, and a second such play with that module collects the
profile-guided counts for the final build. With the module, playback holds real
time from the first seconds after a load; without it the DSP runs far below real
time and the sound gaps. MASTER TEMPO is the heaviest thing a deck does, so
that is where a missing or old module is heard first.

Setup builds it by default, in a source checkout and in the downloaded program
alike: it says about how long that takes on your PC and asks, with yes as the
answer to Enter. A setup that cannot ask (`--yes`, or no terminal) builds it.
`--skip-dsp` or `CDJ_BUILD_DSP=0` leaves it out; running setup again for the
player builds it later (`CDJ-Emulator setup --model <id>` for the downloaded
program). The build takes from about 15 minutes on a fast PC to more than 40 on
a slow one, ~2 GB of free disk and at least 2 GB of free memory. It runs as
many compile jobs as the PC has threads, at most 14, and no more than the free
memory holds at 1.2 GB each (`JOBS=<n>` sets the number).

The Windows package has everything the build needs. With the Linux download
install `gcc` and the C library's headers first (Debian's `build-essential`),
with the macOS one Xcode's command line tools (`xcode-select --install`). A PC
that cannot build it is told why, and setup finishes without it. So does a build
that fails or is stopped with Ctrl-C: a module is installed only when it is
complete. Setup for the same player goes on with a stopped build where it was.

The all-in-one players with a mixer DSP of their own (XDJ-XZ, XDJ-AZ,
OPUS-QUAD) get a module for that program the same way. The play it is built
from loads both decks and steps through every effect of the mixer, so it takes
some minutes longer. Until it is there these players start with a simple mix
the emulator makes in place of the unit's own, and the start says why. In a
terminal, on a PC that can build it, the start also offers to build it there.

The DJM-900NXS2 gets a module for its DSP in its own setup, and is far too slow
in [a booth](using-the-deck.md#a-booth-in-one-window) without it.

The module is installed with a stamp naming what it was built from: the
generator version and revision, the DSP core's interface, the firmware and the player.
`./start.sh` compares the stamp with the current code. After a `git pull` that
changed the generator or the core's interface it does not load the module and
shows a banner that it needs building again (`./setup.sh` rebuilds it); the
deck runs far below real time until then. A module with no stamp is older than
the stamps and is left out the same way. If you skipped step 5, the banner
says how to build the module.

A generator change that only makes the module faster bumps a separate revision
in the stamp instead. The older module still loads, and at a terminal
`./start.sh` offers once per revision to build the faster one;
answering no is remembered beside the stamp. Starts without a terminal never
ask.

Mods do not affect it: they patch the MAIN and display firmware, never the DSP
program the module is built from, so turning a mod on or off later needs no
rebuild. To compare without the module, start with `MODULE=none ./start.sh`
(the DSP's hot code is then compiled as it plays).

For the CDJ-2000NXS, `DSP_SUPPLEMENT=1 scripts/build/build_dsp_module.sh` also
builds a second, smaller module (`m.extra.so`, `MODEL_DSP_SUPPLEMENT_ARGS`)
that is loaded after the first under the same stamp. It is off by default: its
gain (about 1.3x on a complete MP3 and MASTER TEMPO replay) was measured on one
broad recording, not on the short play setup uses.
`scripts/dev/test/dsp_native_replay.py --record <dsp.c6rec>` replays a recording
with the interpreter and with the installed modules, and passes only when every
record is EXACT and the final hashes are equal.
