#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Makes a set folder of what a recorder in a player left on its stick.

  usage: recset.py <file>.SET ... [<set folder>] [--stick <name>=<stick or its image>]

The set folder gets set.jsonl (SETLOG.md), the tracks off the sticks and, from a
player that records its sound, master.wav; the programs in daw/ make a project
of it. It is the log's name in the current folder when none is named. Several
logs are those of several linked players, one each, of the same set. A track is
looked for on the stick the log is on; --stick names another of the player's.

Each player's own reader is <player>/setfile.py. It has

  MAGIC                         how its files begin
  sticks(path)                  {name: (what the player calls it in a path, the
                                stick the file is on, or None)}
  read(paths, folder, tracks)   the lines of set.jsonl, the "set" line first;
                                tracks[i](path, seconds) and tracks[i].by_id(
                                number, seconds) give a load line's value for a
                                track of paths[i]
"""
import argparse
import glob
import importlib.util
import os
import sys
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(os.path.dirname(HERE))]
from recorder import setfolder  # noqa: E402


def readers():
    """The setfile module of every player that has one."""
    for path in sorted(glob.glob(os.path.join(HERE, "*", "setfile.py"))):
        spec = importlib.util.spec_from_file_location("setfile_" + os.path.basename(os.path.dirname(path)), path)
        reader = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(reader)
        yield reader


def reader_of(paths):
    known = list(readers())
    found = []
    for path in paths:
        with open(path, "rb") as f:
            head = f.read(64)
        found.append(next((r for r in known if head.startswith(r.MAGIC)), None))
        if not found[-1]:
            raise ValueError("%s is not a set log" % path)
    if any(r is not found[0] for r in found):
        raise ValueError("these logs are of different players")
    return found[0]


def convert(paths, folder, named=None):
    """`named` is {a stick's name: the stick}."""
    reader = reader_of(paths)
    tracks, copied = [], {}
    for path in paths:
        sticks = reader.sticks(path)
        unknown = set(named or {}) - set(sticks)
        if unknown:
            raise ValueError("this player's sticks are %s, not %s" % (", ".join(sticks), ", ".join(sorted(unknown))))
        where = {name: (prefix, (named or {}).get(name, stick)) for name, (prefix, stick) in sticks.items()}
        tracks.append(setfolder.Tracks(folder, [s for s in where.values() if s[1]]))
        tracks[-1].copied = copied      # a track two of them played is copied once
    os.makedirs(folder, exist_ok=True)
    lines = reader.read(paths, folder, tracks)
    with open(os.path.join(folder, setfolder.LOG), "w", encoding="utf-8", newline="\n") as f:
        write = setfolder.writer(f)
        for line in sorted(lines, key=lambda line: line["t"]):
            write(line)


def main():
    ap = argparse.ArgumentParser(usage=__doc__.split("usage: ")[1].splitlines()[0])
    ap.add_argument("set", nargs="+")
    ap.add_argument("--stick", action="append", default=[], metavar="<name>=<stick>")
    a = ap.parse_args()
    folder = os.path.splitext(os.path.basename(a.set[0]))[0]
    if len(a.set) > 1 and not a.set[-1].upper().endswith(".SET"):
        folder = a.set.pop()
    problem = setfolder.folder_problem(folder)
    if not all("=" in stick for stick in a.stick):
        problem = "--stick is given as <name>=<stick or its image>"
    if problem:
        sys.exit("recset: " + problem)
    try:
        convert(a.set, folder, dict(stick.split("=", 1) for stick in a.stick))
    except (OSError, ValueError, wave.Error) as e:
        sys.exit("recset: %s" % e)
    print("the set is in %s" % folder)


if __name__ == "__main__":
    main()
