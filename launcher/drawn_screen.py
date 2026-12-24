# SPDX-License-Identifier: GPL-2.0-or-later
"""The probe's screen of a deck that has no framebuffer (screen.json "panel"):
app/panel_screen.py beside the deck, drawing its display from the panel
frames the deck sends, in place of the monitor's screendump."""

import os
import random
import subprocess

from . import deck, host


class DrawnScreen:
    """prepare() before the boot takes the deck's panel frames and starts the
    drawing, dump() writes the display as it is now, stop() ends it."""

    def __init__(self, lay, m, rundir):
        self.lay, self.m, self.rundir = lay, m, rundir
        self.proc = None

    def prepare(self, env):
        """Take the deck's frames, passing them on to the port env gave them to."""
        port = deck.free_udp_block(deck.PANEL_STATE_PORT - random.randrange(1000, 2000, 8))
        argv = host.python_argv() + [os.path.join(self.lay.emu, "app", "panel_screen.py"), "--model", self.m.app_face,
                                     "--state-port", str(port), "--log", os.path.join(self.rundir, "panel.log")]
        if env.get("CDJ_PANEL_STATESOCK"):
            argv += ["--forward", env["CDJ_PANEL_STATESOCK"]]
        env["CDJ_PANEL_STATESOCK"] = str(port)
        with open(os.path.join(self.rundir, "panel-screen.log"), "wb") as log:
            self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True)

    def dump(self, path):
        """The display to `path` as a PPM; OSError while the deck sends no frame."""
        self.proc.stdin.write(path + "\n")
        self.proc.stdin.flush()
        if self.proc.stdout.readline().strip() != "ok":
            raise OSError("no panel frame from the deck")

    def stop(self):
        if self.proc:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
