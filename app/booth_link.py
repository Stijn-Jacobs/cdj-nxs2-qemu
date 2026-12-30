# SPDX-License-Identifier: GPL-2.0-or-later
"""What the window of a booth knows from outside: which machines there are and
how they do (the launcher's files), what it remembered of the last time, and
the line to the bridge that plays the booth from one MIDI controller."""

import collections
import json
import logging
import os
import socket
import threading
import time

log = logging.getLogger("booth")


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):       # not there, or not there yet
        return None


class Booth:
    """The units of a booth, as the launcher wrote them (--booth FILE):

      {"title": "...", "state": "<file>", "memory": "<file>",
       "units": [{"channel": 0, "model": "djm450", "attach": "<file>"}, ...]}

    Channel 0 is the mixer. `attach` is a file its start makes once it has its
    ports: a JSON list of this app's arguments for that machine. `state` is one
    the launcher keeps up to date, {"units": {channel: words}, "speed": 1.0};
    `memory` one of the window's own, beside the user's settings."""

    def __init__(self, path):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        self.title, self.units, self.state = d.get("title") or "Booth", d["units"], d.get("state", "")
        self.memory = Memory(d.get("memory", ""))

    @staticmethod
    def attached(unit):
        """The arguments a unit's start wrote, or None while it is not up."""
        return read_json(unit.get("attach") or "")

    def told(self):
        """({channel: how that machine does}, the booth's speed or None)."""
        d = read_json(self.state) or {}
        return {int(n): words for n, words in d.get("units", {}).items()}, d.get("speed")


class Memory:
    """What the window keeps for the next time, a JSON file; without a path it
    keeps nothing beyond this one."""

    def __init__(self, path):
        self.path = path
        kept = read_json(path) if path else None
        self.kept = kept if isinstance(kept, dict) else {}

    def get(self, key, default=None):
        return self.kept.get(key, default)

    def set(self, key, value):
        if self.kept.get(key) == value:
            return
        self.kept[key] = value
        if not self.path:
            return
        try:
            with open(self.path + ".new", "w", encoding="utf-8") as f:
                json.dump(self.kept, f, indent=1)
            os.replace(self.path + ".new", self.path)
        except OSError as e:            # a folder that cannot be written costs only the memory
            log.warning("%s: %s", self.path, e)


class BoothLine:
    """The line to the controller's bridge (midi/bridge.py --booth-line): one
    JSON object a line. It says which controller it plays from ("controller",
    None while none is found), the channels its sides drive ("sides"), and the
    unit somebody touches on it ("touched"); it is told the active unit."""

    RETRY_S = 1.0

    def __init__(self, port):
        self.addr = ("127.0.0.1", port)
        self.connected = False
        self.controller = None
        self.touched = collections.deque(maxlen=16)
        self.told = None                # what the bridge last heard from here
        self.sock = None
        self.closed = False
        self.thread = threading.Thread(target=self._run, name="booth-line", daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.closed = True
        s = self.sock
        if s:
            try:
                s.close()
            except OSError:
                pass

    def tell(self, active, front):
        """Which unit is active and which decks are drawn large, when it changed."""
        s, state = self.sock, {"active": active, "front": list(front)}
        if s is None or state == self.told:
            return
        try:
            s.sendall((json.dumps(state) + "\n").encode())
            self.told = state
        except OSError:
            pass

    def _run(self):
        while not self.closed:
            try:
                with socket.create_connection(self.addr, timeout=2) as s:
                    s.settimeout(None)
                    self.told, self.sock = None, s
                    for raw in s.makefile("rb"):
                        self._feed(raw)
            except OSError:
                pass
            self.sock, self.connected, self.controller = None, False, None
            if not self.closed:
                time.sleep(self.RETRY_S)

    def _feed(self, raw):
        try:
            d = json.loads(raw)
        except ValueError:
            return
        if not isinstance(d, dict):
            return
        if "controller" in d:
            self.controller, self.connected = d["controller"], True
        if isinstance(d.get("touched"), int):
            self.touched.append(d["touched"])

    def health(self):
        """The status bar's (name, state, whether all is well), or None while no
        bridge runs: then no controller was chosen."""
        if not self.connected:
            return None
        return ("Controller", self.controller, True) if self.controller else ("Controller", "not found", False)
