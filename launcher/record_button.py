# SPDX-License-Identifier: GPL-2.0-or-later
"""A player's record key: one press starts recording the set, the next stops it.

The player's own key is used (record.json "button"). With a stick in the USB
port the player records to itself, the key does what it always did and its lamp,
which blinks, says when: the set is recorded for as long. Without that stick the
key does nothing in the player, so here a press starts and the next one stops.
Every recording gets a folder of its own, named after the date and time.
"""
import os
import threading
import time

from . import record
from .chain import say

# The lamp is off for half a second in every second while the player records.
BLINK_S = 0.8


def folder_base(env):
    return env.get("CDJ_RECORD_DIR") or os.path.join(os.path.expanduser("~"), "cdj-sets")


class RecordButton:
    """`button` is record.json's: the key and track-mark key as field:mask, the lamp as
    [byte, mask]. `own` when the player records too (its lamp is followed). `start`
    gives a started Recorder for a new folder; `tell` sends a line to the app."""

    def __init__(self, button, own, start, tell, clock=time.monotonic):
        self.press = (" %s:hold" % button["key"]).encode()
        self.mark = (" %s:hold" % button["track_mark"]).encode()
        self.lamp_at, self.lamp_bit = button["lamp"]
        self.own, self.start, self.tell, self.clock = own, start, tell, clock
        self.recorder, self.since = None, 0.0
        self.lit, self.last_lit = False, -BLINK_S
        self.closing = []
        self.lock = threading.RLock()

    def lines(self, lines, from_player):
        """What passes the panel port."""
        with self.lock:
            for line in lines:
                if from_player:
                    self._lamp(line)
                elif line.endswith(self.press) and not self.own:
                    self._stop() if self.recorder else self._start()
                elif line.endswith(self.mark) and self.recorder:
                    self.recorder.mark()

    def _lamp(self, line):
        words = line.split()
        if not self.own or len(words) != 4 or words[1:3] != [b"state", b"pnl"]:
            return
        at = 2 * self.lamp_at
        if len(words[3]) < at + 2:
            return
        lit = bool(int(words[3][at:at + 2], 16) & self.lamp_bit)
        if lit or self.lit:     # lit up to this moment
            self.last_lit = self.clock()
        self.lit = lit
        if lit and not self.recorder:
            self._start()

    def poll(self):
        """Called a few times a second."""
        with self.lock:
            if self.own and self.recorder and not self.lit and self.clock() - self.last_lit > BLINK_S:
                self._stop()
            if self.recorder:
                self._show()
            self.closing = [t for t in self.closing if t.is_alive()]

    def _start(self):
        try:
            self.recorder = self.start()
        except OSError as e:
            say("cannot record: %s" % e)
            return
        self.since = self.clock()
        self._show()

    def _show(self):
        """"- rec <seconds> <who records> <the key's lamp>", for the app. Where only the
        emulator records, the app lights the key itself."""
        who = b"player" if self.own else b"emulator"
        self.tell([b"- rec %d %s %d %d" % (int(self.clock() - self.since), who, self.lamp_at, self.lamp_bit)])

    def _stop(self):
        # Writing the project takes a while, and the panel port must go on.
        closing = threading.Thread(target=self.recorder.close, name="record close")
        closing.start()
        self.closing.append(closing)
        self.recorder = None
        self.tell([b"- rec off"])

    def close(self):
        """Once the player has ended."""
        with self.lock:
            if self.recorder:
                self._stop()
        for t in self.closing:
            t.join()
