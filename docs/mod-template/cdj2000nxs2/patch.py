# SPDX-License-Identifier: GPL-2.0-or-later
"""example on the CDJ-2000NXS2's MAIN 1.87: a hook that does nothing yet.

A template (copy the folder to mods/<your_mod>/ and rename): one routine,
main_example.s, hooked on a site several mods already share. STATUS_SEND is
the Sentinel task's one call to the status serialiser; the hooks on it run
after the call with r11 holding the deck's own status record (see
players/cdj2000nxs2/firmware.py). A site only this mod hooks is declared here
instead, as a dict of sig/start/end: the halfwords around the code, found by
its instructions, not its address (docs/mods.md, Hooking code).

The routine's name is the MODS key, its source main_<name>.s beside this file,
its knob CDJ_MAIN_<NAME> in mod.conf's MOD_ENV.
"""
from players.cdj2000nxs2.firmware import STATUS_SEND
from sigpatch import Mod

MODS = {
    'example': Mod(
        what='example: a status-send hook that does nothing yet',
        target='main',
        # The firmware the site and every import were checked against;
        # patch_update.py refuses any other version without --force-version.
        fw_versions=('1.87',),
        args=[],
        literal=False,
        # (stock address, Anchor or FreeEnd) for each firmware address the
        # routine loads: the routine is written against 1.87's addresses and
        # the patcher rewrites each word to where the Anchor finds it.
        imports=(),
        # One of possibly several hooks on the site: the stock span runs
        # first in a shared trampoline, then each hook with r4 pointing at the
        # saved r0-r7.
        hook=True,
        **STATUS_SEND,
    ),
}
