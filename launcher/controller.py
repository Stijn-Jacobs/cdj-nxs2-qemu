# SPDX-License-Identifier: GPL-2.0-or-later
"""The MIDI controller's bridge (midi/bridge.py) beside a running player."""
import os
import subprocess
import threading

from .chain import say


class Bridge:
    """The bridge with its output in logs/bridge.log. The player goes on without
    it, so an end that nobody asked for is said in the start's own window."""

    def __init__(self, argv, logs):
        self.log = os.path.join(logs, "bridge.log")
        with open(self.log, "wb") as log:
            self.process = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT)
        self.stopping = False
        self.watch = threading.Thread(target=self._watch, name="controller bridge", daemon=True)
        self.watch.start()

    def _watch(self):
        if self.process.wait() and not self.stopping:
            say("the controller does not play, the player goes on without it: %s" % self._last_line())
            say("connect it and start again (log: logs/bridge.log)")

    def _last_line(self):
        with open(self.log, encoding="utf-8", errors="replace") as f:
            lines = f.read().split("\n")
        return next((line.strip() for line in reversed(lines) if line.strip()), "it said nothing")

    def terminate(self):
        self.stopping = True
        self.process.terminate()
