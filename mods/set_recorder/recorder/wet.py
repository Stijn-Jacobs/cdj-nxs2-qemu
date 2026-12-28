# SPDX-License-Identifier: GPL-2.0-or-later
"""The decks' sound with their effects, kept for as long as an effect works.

The player hands over its own blocks, each with how much is in it that is not in
the deck's own sound (linux/standin/wet.h). A piece begins with the block before
the effect was seen to be on, and ends with the last one that has something of
it: the tail of an echo is part of the piece.
"""
import os
import struct
from array import array
from collections import deque

LAG_S = 0.25            # how much later than the effects the sound comes, at most
TAIL_S = 5.0            # longer than the longest time between two echoes
HEARD = 1e-7            # -70 dB, a mean square
AFTER_S = 0.05          # a piece goes on for this long after the last sound of an effect


class Wet:
    """One deck, or the master as 0, of which only the times are kept: its sound is
    master.wav. The player's sound times `gain` is at the level of the tracks. `tell`
    takes the value of an "audio" line, `more` goes into it for the master."""

    def __init__(self, deck, folder, rate, master, gain, tell, more=()):
        self.deck, self.folder, self.rate, self.master = deck, folder, rate, master
        self.gain, self.tell, self.more = gain, tell, dict(more)
        self.before = deque()       # (frame, data) not yet part of a piece
        self.wav, self.begin, self.next, self.heard = None, None, None, 0
        self.names, self.last, self.count, self.file = [], [], 0, ""
        self.on, self.off = [], -rate       # what works now, and the frame when the last one stopped

    def works(self, frame, names):
        """`names` are the effects that work on the deck from `frame` on. Gives what is
        wanted of it (keep, in linux/standin/kinds/record.c)."""
        if self.on and not names:
            self.off = frame
        self.on = names
        self.names += [name for name in names if name not in self.names]
        return 1 if names else 2 if self.begin is not None or frame - self.off < LAG_S * self.rate else 0

    def block(self, frame, data):
        """True when it was the last of a piece."""
        left, frames = struct.unpack_from("<f", data)[0], (len(data) - 4) // 8
        if self.begin is not None and frame > self.next:
            self.close()            # the player had no room for some of it
        on = self.on or frame < self.off
        if self.begin is None and not on:
            self.before.append((frame, data[4:]))
            while self.before[0][0] < frame - LAG_S * self.rate:
                self.before.popleft()
            return False
        if self.begin is None:
            self._open(frame)
        self._add(frame, data[4:])
        self.next = frame + (frames or 64)
        if on or left > HEARD:
            self.heard = self.next
        elif frame - self.heard > TAIL_S * self.rate:
            self.close()
            return True
        return False

    def _open(self, frame):
        # What came just before, as far as it is without a gap.
        kept, first = [], frame
        while self.before and first - self.before[-1][0] <= 64:
            kept.append(self.before.pop())
            first = kept[-1][0]
        self.before.clear()
        self.begin, self.count = first, self.count + 1
        for at, data in reversed(kept):
            self._add(at, data)

    def _add(self, frame, data):
        if not data:
            return
        if not self.wav:
            self.file = "deck%d-%d.wav" % (self.deck, self.count)
            self.wav = Floats(os.path.join(self.folder, self.file), self.rate)
        self.wav.add(array("f", [v * self.gain for v in array("f", data)]).tobytes())

    def close(self):
        if self.begin is None:
            return
        seconds = lambda frame: round(frame / self.rate, 6)
        end = min(self.heard + AFTER_S * self.rate, self.next)
        value = {"file": self.master, "role": "effects", "start": 0, **self.more} if not self.wav else {
            "file": self.file, "role": "effects", "start": seconds(self.begin)}
        value.update(begin=seconds(self.begin), end=seconds(end), names=self.names or self.last)
        if self.wav:
            self.wav.close()
        self.wav, self.begin, self.names, self.last = None, None, list(self.on), self.names
        self.tell(self.deck, value)


class Floats:
    """A WAV of 32-bit floats: a deck may be louder than a full scale."""

    def __init__(self, path, rate):
        self.file, self.rate, self.size = open(path, "wb"), rate, 0
        self._head()

    def _head(self):
        self.file.seek(0)
        self.file.write(struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + self.size, b"WAVE", b"fmt ", 16, 3, 2,
                                    self.rate, 8 * self.rate, 8, 32, b"data", self.size))

    def add(self, data):
        self.file.write(data)
        self.size += len(data)

    def close(self):
        self._head()
        self.file.close()
