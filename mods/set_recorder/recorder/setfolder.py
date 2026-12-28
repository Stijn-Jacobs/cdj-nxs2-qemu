# SPDX-License-Identifier: GPL-2.0-or-later
"""A set's folder: set.jsonl in the order of its times, the copies of the tracks,
and the project a DAW's writer makes of them."""
import glob
import json
import os
import re
import subprocess
import sys
import time

from launcher import stick_tracks
from launcher.chain import say

from .players import MOD

LOG, MASTER = "set.jsonl", "master.wav"
STEM_MAX = 80
EFFECTS = "CDJ_SET_EFFECTS"         # the mod's setting (settings.json)
WRITERS = os.path.join(MOD, "daw")


def writer(file):
    """What writes lines, as dicts, to an open file."""
    return lambda line: file.write(json.dumps(line, ensure_ascii=False) + "\n")


class Lines:
    """The lines of set.jsonl on their way to the file, which gets them in the order
    of their times. A value may be a future."""

    def __init__(self, write):
        self.write, self.waiting, self.count = write, [], 0

    def add(self, at, line, before=False):
        """`before` puts it before the other lines of its time."""
        self.count += 1
        self.waiting.append(((at, not before, self.count), line))

    def write_until(self, at):
        """Writes the lines up to `at`, every one with None."""
        self.waiting.sort(key=lambda waiting: waiting[0])
        while self.waiting and (at is None or self.waiting[0][0][0] <= at):
            line = self.waiting[0][1]
            if hasattr(line["value"], "result"):
                # A track still being read off the stick holds up what follows it.
                if at is not None and not line["value"].done():
                    return
                line["value"] = line["value"].result()
            self.write(line)
            del self.waiting[0]


class Tracks:
    """The loaded tracks off the sticks: their details, and a copy of each in
    the set's folder. `sticks` is [(where the player mounts it, the stick)]."""

    def __init__(self, folder, sticks):
        self.folder, self.sticks = folder, sticks
        self.open, self.copied = {}, {}

    def __call__(self, path, seconds):
        value = {"file": path, "duration": seconds}
        for mount, stick in self.sticks:
            if path.startswith(mount + "/"):
                try:
                    self._look(stick, path[len(mount):], value)
                except (OSError, ValueError) as e:
                    say("the recording has no copy of %s: %s" % (path, e))
        return value

    def by_id(self, number, seconds):
        """The load line's value for the track with that rekordbox id on the first stick."""
        value = {"file": "track %d" % number, "duration": seconds}
        path = self.sticks[0][1]
        try:
            track = next((t for t in self._stick(path).tracks if t["id"] == number), None)
            if track:
                self._look(path, track["audio"], value)
            else:
                say("the recording has no copy of track %d: it is not on the stick" % number)
        except (OSError, ValueError) as e:
            say("the recording has no copy of track %d: %s" % (number, e))
        return value

    def _stick(self, path):
        if path not in self.open:
            self.open[path] = stick_tracks.Stick(path)
        return self.open[path]

    def _look(self, path, name, value):
        stick = self._stick(path)
        track = stick.track(name)
        if track:
            grid = stick.grid(track)
            value.update(title=track["title"], artist=track["artist"])
            if stick_tracks.tempo(grid):
                value["bpm"] = round(stick_tracks.tempo(grid), 2)
            value["beats"] = [[beat, ms / 1000] for beat, ms in grid]
        if (path, name) not in self.copied:
            self.copied[path, name] = self._copy(name, stick.read(name))
        value["file"] = self.copied[path, name]

    def _copy(self, name, data):
        stem, ext = os.path.splitext(re.sub(r'[<>:"/\\|?*]', "_", name.rsplit("/", 1)[1]))
        stem = stem[:STEM_MAX].rstrip(" .")     # a set in a deep folder stays within Windows' path limit
        taken, copy = {c.lower() for c in self.copied.values()}, "tracks/" + stem + ext
        n = 1
        while copy.lower() in taken:
            n += 1
            copy = "tracks/%s (%d)%s" % (stem, n, ext)
        os.makedirs(os.path.join(self.folder, "tracks"), exist_ok=True)
        with open(os.path.join(self.folder, copy), "wb") as f:
            f.write(data)
        return copy


def folder_base(env):
    return env.get("CDJ_RECORD_DIR") or os.path.join(os.path.expanduser("~"), "cdj-sets")


def new_folder(base, now=None):
    """A folder for one more set under `base`, named after the date and time; never one
    that is there already."""
    name = time.strftime("set-%Y-%m-%d-%H%M", time.localtime(now))
    folder, n = os.path.join(base, name), 1
    while os.path.exists(folder):
        n += 1
        folder = os.path.join(base, "%s-%d" % (name, n))
    return folder


def daws():
    """[what daw/<name>.json says] of each DAW a project can be written for."""
    found = []
    for path in sorted(glob.glob(os.path.join(WRITERS, "*.json"))):
        with open(path, encoding="utf-8") as f:
            found.append(json.load(f))
    return found


def effects(env, conf):
    """How the effects of a set go into its project (the writers' --effects)."""
    return env.get(EFFECTS) or conf.get(EFFECTS) or "recorded"


def export(folder, effects="recorded"):
    """The projects of the set in `folder` that are written after each recording,
    beside it. The recording stays as it is when this fails."""
    for daw in daws():
        if daw["after_recording"]:
            _export(folder, daw, effects)


def _export(folder, daw, effects):
    command = [sys.executable, os.path.join(WRITERS, daw["writer"]), folder, "--effects", effects]
    done = subprocess.run(command, capture_output=True, text=True, errors="replace")
    for line in done.stdout.splitlines():
        say(line)
    if done.returncode:
        say("the recording is kept, but no %s project could be written from it:" % daw["title"])
        say((done.stderr.strip().splitlines() or ["exit code %d" % done.returncode])[-1])
        say('to try again: "%s" "%s" "%s"' % tuple(command[:3]))


def folder_problem(folder):
    """Why a set cannot be recorded into `folder`, or ""."""
    if os.path.exists(os.path.join(folder, LOG)) or os.path.exists(os.path.join(folder, MASTER)):
        return "%s already holds a recording; name another folder" % folder
    if os.path.exists(folder) and not os.path.isdir(folder):
        return "%s is not a folder" % folder
    if not os.path.isdir(folder) and not os.path.isdir(os.path.dirname(os.path.abspath(folder))):
        return "there is no folder %s to make it in" % os.path.dirname(os.path.abspath(folder))
    return ""
