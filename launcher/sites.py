# SPDX-License-Identifier: GPL-2.0-or-later
"""The firmware addresses the launcher pokes while it runs a player.

Each player's module (players/<model>/firmware.py) names them in LAUNCHER, as
anchors: the instructions around each place. They are looked up in the MAIN
image installed for the model, the supported update or any other (another
version, a modded update installed with --any-firmware), and a site that is not
found exactly once stays unset, so the launcher leaves out the poke that needed
it and start says so. A player whose module names none is poked nowhere.
The DSP's idle loop (DSP_IDLE) and the play words the board watches (DSP_PLAY)
are looked up the same way, by their code in the DSP program the image carries,
and the display board's idle loop (GUI_IDLE) in the display image.
"""

import functools
import importlib
import os
import struct
import sys

from . import firmware, model, units

# What is lost when the site (or one of the sites, for a poke that needs two)
# is missing.
OFF = (
    (("load_poke_pc", "load_poke_addr"), "the load poke: the loader may stall waiting for the file layer"),
    (("own_mac",), "the firmware's own MAC hold: two decks may not settle their device numbers"),
    (("colour_capability",), "the colour capability byte: the display may stay in its monochrome mode"),
    (("deck_ready",), "the wait for the deck-ready word before the first key"),
    (("sr_save_slot",), "the status-register seed: the firmware may fault in its first interrupt"),
    (("native_memcmp", "native_strlen"), "the native memcmp/strlen speed-up (the machine runs the firmware's own code: slower)"),
    (("dsp_idle",), "the DSP idle-loop skip (the DSP program is run in full: slower)"),
    (("dsp_creg9",), "the stand-in for the DSP's control register 9 write: the DSP core stops at its first use"),
    (("dsp_play",), "the pause mute: a paused deck may keep sounding its last buffers"),
    (("main_idle",), "MAIN's idle-loop halt (it keeps a host core busy)"),
    (("gui_idle",), "the display board's idle-loop halt (it keeps a host core busy)"),
)

# Switched off on the rig whenever MAIN is not the CDJ-2000NXS2 1.87 image
# (Sites.board_image): they are tied to addresses in it with nothing to look up
# or to check them by. Another player built on the same machine has other
# code at those addresses.
UNPINNED = (
    "the firmware log and trace taps, and the play-key holds and edge pokes of the test rig",
)


class Sites:
    """`values` holds every site the model's launcher looks up, None for one
    that is not found. `pinned`: the installed MAIN is the update the model's
    profile pins. `board_image`: it is the pinned MAIN of the model's machine,
    the image the board's own defaults and the test rig's fixed addresses were
    measured on (for every rig model the CDJ-2000NXS2 1.87)."""

    def __init__(self, values, pinned, board_image):
        self.values = values
        self.pinned = pinned
        self.board_image = board_image

    def get(self, name):
        return self.values.get(name)

    def has(self, *names):
        return all(self.values.get(n) is not None for n in names)

    def sr_seed_slot(self):
        """CDJ_SR_SEED_SLOT for this image: the slot found in it, else 0 (seed
        nothing)."""
        if self.has("sr_save_slot"):
            return "0x%08X" % self.get("sr_save_slot")
        return "0"

    def dsp_idle(self):
        """The DSP idle-loop knob's value for this image (<head>:<stack_lo>:<stack_hi>),
        or None when its program or loop is not found."""
        loop = self.get("dsp_idle")
        return None if loop is None else "0x%08X:0x%08X:0x%08X" % loop

    def dsp_creg9(self):
        """CDJ_C6727_CREG9's value, the entry of the function that writes control
        register 9, or None when it is not found."""
        entry = self.get("dsp_creg9")
        return None if entry is None else "0x%08X" % entry

    def dsp_play(self):
        """The DSP's play flag and play position as <flag>:<position>, or None
        when the code that builds either is not found."""
        play = self.get("dsp_play")
        return None if play is None else "0x%08X:0x%08X" % play

    def main_idle(self):
        """The knobs that run MAIN's idle task as a halt: the head of its loop
        and the instruction there; none for a player that names no anchor or an
        image it is not found in."""
        idle = self.get("main_idle")
        return {} if idle is None else {"CDJ_MAIN_IDLE_PC": "0x%08X" % idle[0], "CDJ_MAIN_IDLE_HEAD": "0x%04X" % idle[1]}

    def gui_idle(self):
        """CDJ_GUI_IDLE_PC for this image, empty (no halt) when the display
        board's idle loop is not found."""
        pc = self.get("gui_idle")
        return "" if pc is None else "0x%08X" % pc

    def native_pcs(self, *names):
        """The colon-separated addresses of the routines `names`, the value of a
        CDJ_NATIVE_* knob, or None when one of them is not found."""
        if not self.has(*names):
            return None
        return ":".join("0x%08X" % self.get(n) for n in names)

    def switched_off(self, m):
        """What the launcher leaves out of a start of model `m` on this image,
        one line each."""
        lines = [what for names, what in OFF if all(n in self.values for n in names) and not self.has(*names)]
        if m.is_rig and not self.board_image:
            lines += list(UNPINNED)
        return lines


def _player(emu, m):
    """The module of the player whose anchors fit model `m`: its own, else that
    of the player whose machine it runs on (a player built on the CDJ-2000NXS2
    platform); None for a player with neither."""
    folder = os.path.join(emu, "modtools")
    for name in (m.id, m.main_machine):
        if os.path.isfile(os.path.join(units.folder(name, emu), "firmware.py")):
            if folder not in sys.path:
                sys.path.insert(0, folder)
            if emu not in sys.path:
                sys.path.append(emu)
            return importlib.import_module(units.package(name, emu) + ".firmware")
    return None


@functools.lru_cache(maxsize=None)
def _found(path, mtime_ns, size, emu, player_name):
    """The launcher anchors of players/<player_name>/firmware.py looked up in the
    MAIN image at `path`, its DSP idle loop as (head, stack_lo, stack_hi) and
    its DSP play words as (flag, position); None for a site that is not found
    exactly once."""
    folder = os.path.join(emu, "modtools")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    if emu not in sys.path:
        sys.path.append(emu)
    import dspfind
    import sigfind
    player = importlib.import_module(units.package(player_name, emu) + ".firmware")
    with open(path, "rb") as f:
        data = f.read()
    img = sigfind.Image(player.MAIN_PROFILE, data)
    values = {}
    for name, anchor in player.LAUNCHER.items():
        try:
            values[name] = sigfind.anchor_value(img, anchor)
        except (sigfind.NotApplied, SystemExit):
            values[name] = None
    if values.get("main_idle") is not None:    # with the instruction the machine checks for there
        anchor = player.LAUNCHER["main_idle"]
        values["main_idle"] = (values["main_idle"], anchor.sig[anchor.index])
    loop = getattr(player, "DSP_IDLE", None)
    if loop:
        try:
            values["dsp_idle"] = (dspfind.loop_head(data, loop),) + loop.stack
        except sigfind.NotApplied:
            values["dsp_idle"] = None
    function = getattr(player, "DSP_CREG9", None)
    if function:
        try:
            values["dsp_creg9"] = dspfind.function_head(data, function)
        except sigfind.NotApplied:
            values["dsp_creg9"] = None
    play = getattr(player, "DSP_PLAY", None)
    if play:
        try:
            values["dsp_play"] = tuple(dspfind.built_address(data, place) for place in play)
        except sigfind.NotApplied:
            values["dsp_play"] = None
    return values


@functools.lru_cache(maxsize=None)
def _gui_idle(path, mtime_ns, size, emu, player_name):
    """The display board's idle loop in the display image at `path`, None when it
    is not found exactly once."""
    import sigfind
    player = importlib.import_module(units.package(player_name, emu) + ".firmware")
    try:
        with open(path, "rb") as f:
            return sigfind.anchor_value(sigfind.Image(player.GUI_PROFILE, f.read()), player.GUI_IDLE)
    except (sigfind.NotApplied, SystemExit, struct.error):    # struct: a truncated image
        return None


def _is_stock_main(path, m):
    """`path` is the MAIN image the supported update of `m` unpacks to (a
    profile that pins no image counts every image as that one)."""
    want = dict((os.path.basename(rel), sha) for rel, sha in m.expected).get("main_unpacked.bin")
    return want is None or firmware.installed_sha256(path) == want


def find(lay, m=None, main=None):
    """The sites in the MAIN image installed for model `m` (the selected one
    when None), or in the image at `main`, a MAIN run in the installed one's
    place (a modified one under test); none while no image is installed."""
    m = m or model.load()
    folder = model.extract_dir(lay, m)
    differ = firmware.differing_images(folder, m)
    if main is None:
        path = os.path.join(folder, "main_unpacked.bin")
        pinned = "main_unpacked.bin" not in differ
    else:
        path = main
        pinned = _is_stock_main(path, m)
    board_image = pinned
    # A board that takes its images as properties has no unpacked MAIN to compare.
    if m.main_machine != m.id and not m.boots_images:
        machine_sha = firmware.stock_main_sha256(model.load(m.main_machine))
        board_image = machine_sha == (firmware.installed_sha256(path) if os.path.isfile(path)
                                      else firmware.stock_main_sha256(m))
    player = _player(lay.emu, m)
    if player is None or not getattr(player, "LAUNCHER", None) or not os.path.isfile(path):
        return Sites({}, pinned, board_image)
    st = os.stat(path)
    name = player.__name__.split(".")[1]
    values = dict(_found(path, st.st_mtime_ns, st.st_size, lay.emu, name))
    gui = os.path.join(folder, "gui_unpacked.bin")
    if hasattr(player, "GUI_IDLE") and os.path.isfile(gui):
        st = os.stat(gui)
        values["gui_idle"] = _gui_idle(gui, st.st_mtime_ns, st.st_size, lay.emu, name)
    return Sites(values, pinned, board_image)
