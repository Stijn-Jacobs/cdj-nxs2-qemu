# SPDX-License-Identifier: GPL-2.0-or-later
"""MEDIA_COPY=keep: what a player writes to its sticks stays when it stops.

A start normally throws those writes away. This one gives the player a copy of
each stick, so the stick's own image or folder is never written, and leaves the
copies in the folder `sticks` beside cdj.conf, each start's under a name of its own. A
copy the player wrote nothing to is removed again. A mod that writes to the
stick asks for it with MOD_STICK=keep (mods.py).

A player that records to one of its ports (MODEL_RECORDS_TO) gets a blank stick
there when nothing else is in it.

Such a start boots cold: a saved one holds the stick as it was then.
"""
import os
import shutil
import time

from . import blank_stick, chain, host

SPARE = 64 << 20        # free space to leave
RECORDING = 4 << 30     # what two hours of the player's own recording can come to


def wanted(env):
    return env.get("MEDIA_COPY") == "keep"


def _size(path):
    if path is None:
        return 0
    if os.path.isfile(path):
        return os.path.getsize(path)
    return sum(os.path.getsize(os.path.join(at, name)) for at, _, names in os.walk(path) for name in names)


def _use(path):
    return host.disk_use(path) if os.path.isfile(path) else _size(path)


class Copies:
    """The copies of one player's sticks; `tag` tells it from others that run."""

    def __init__(self, lay, tag):
        self.folder = os.path.join(lay.data, "sticks")
        self.name = "%s-%s" % (time.strftime("%Y-%m-%d-%H%M%S"), tag)
        self.planned, self.made = [], []

    def add(self, stick):
        """The path the copy of a stick will have; of a blank one for None."""
        kind = ".img" if stick is None else os.path.splitext(stick)[1] if os.path.isfile(stick) else ""
        self.planned.append((stick, os.path.join(self.folder, "%s-usb%d%s" % (self.name, len(self.planned) + 1, kind))))
        return self.planned[-1][1]

    def make(self):
        os.makedirs(self.folder, exist_ok=True)
        blank = blank_stick.size_in(self.folder) if any(stick is None for stick, _ in self.planned) else 0
        room = host.room_for_blank(self.folder, blank) if blank else 0
        need = room + sum(_size(stick) for stick, _ in self.planned)
        free = shutil.disk_usage(self.folder).free
        if need + SPARE > free:
            raise SystemExit("keeping what the player writes needs a copy of its stick, %d MB, and %s has %d MB free; "
                             "MEDIA_COPY=0 starts without" % (need >> 20, host.native(self.folder), free >> 20))
        chain.say("copying the stick, %d MB, to keep what the player writes: %s" % (need >> 20, host.native(self.folder)))
        try:
            for stick, copy in self.planned:
                if stick is None:
                    blank_stick.make(copy, blank)
                    self._say_room(copy, blank, room, free - need)
                elif os.path.isdir(stick):
                    shutil.copytree(stick, copy)
                else:
                    shutil.copyfile(stick, copy)
                self.made.append((copy, None if os.path.isdir(copy) else os.stat(copy).st_mtime_ns))
        except BaseException as e:      # Ctrl-C too: no half copy stays
            self.made = []
            for _, copy in self.planned:
                shutil.rmtree(copy, ignore_errors=True) if os.path.isdir(copy) else chain.remove(copy)
            if isinstance(e, OSError):
                raise SystemExit("the copy of the stick, %d MB, could not be written to %s (%s); MEDIA_COPY=0 starts "
                                 "without" % (need >> 20, host.native(self.folder), e.strerror or e))
            raise

    @staticmethod
    def _say_room(copy, size, room, free):
        chain.say("the player records to an empty stick of %.0f GB: %s" % (size / (1 << 30), host.native(copy)))
        if not room and free < RECORDING:
            chain.say("the disk has %d MB free and two hours can take %d GB: when it is full the recording ends"
                      % (free >> 20, RECORDING >> 30))

    def close(self):
        """Once the player has stopped."""
        for copy, written in self.made:
            if written is not None and os.stat(copy).st_mtime_ns == written:
                chain.remove(copy)
            else:
                chain.say("the stick as the player left it, %d MB: %s" % (_use(copy) >> 20, host.native(copy)))
        self.made = []
