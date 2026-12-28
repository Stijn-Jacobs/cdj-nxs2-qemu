# SPDX-License-Identifier: GPL-2.0-or-later
"""The wait for an all-in-one's own mixer. Its screen is up and its keys are
taken before the mixer's microcontroller has finished starting, and until then
nothing comes out of it, so the window says so. The end of the wait is the
microcontroller's own: the bytes of its lamp frame that change once it runs
(the player's mixer_panel.json, `lamps.ready`)."""

WAITING = "The mixer is still starting: no sound yet"
LATE = "The mixer has not started: no sound (see the mixer-dsp log)"
# From the first screen. The slowest start measured took about 70 s from the
# program's own start to the ready frame.
LATE_S = 180.0


class MixerWait:
    def __init__(self, state, ready, say=lambda line: print(line, flush=True)):
        """state: the relay's DeckState of the mixer's lamp page; ready: "at:mask"
        pairs, comma separated: once the mixer runs, that page has a bit of
        each mask set."""
        self.state = state
        self.ready = [tuple(int(n, 0) for n in pair.split(":")) for pair in ready.split(",")]
        self.say = say
        self.since = None
        self.told = None
        self.done = False

    def words(self, now, on_screen):
        """What the status line shows, or None: before the first screen, and
        for good once the mixer has started."""
        if self.done:
            return None
        frame = self.state.pnl if self.state.live else None
        if frame and all(at < len(frame) and frame[at] & mask for at, mask in self.ready):
            self.done = True
            if self.told:
                self.say("the mixer has started: sound is on")
            return None
        if self.since is None:
            if not on_screen:
                return None
            self.since = now
        words = LATE if now - self.since >= LATE_S else WAITING
        if words != self.told:
            self.told = words
            self.say(words)
        return words
