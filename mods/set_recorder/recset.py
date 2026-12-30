#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Makes a set of what the recorder in a player left on its stick: a set folder,
and the project of it for a DAW.

  usage: recset.py <stick or log> ... [<set folder>] [--log <name>] [--stick <name>=<stick>] [--effects recorded|daw|similar|none]

A stick is its drive or folder, or its image. The last log on it is taken, or the
one --log names, but not one that was thrown away on the player; a log may be
given as a file instead (<file>.SET). Several are
those of several linked players, one each, of the same set.

The set folder gets set.jsonl (SETLOG.md), the tracks off the sticks and, from a
player that records its sound, master.wav; the programs in daw/ make a project
of it. It is the log's name in the current folder when none is named. A track is
looked for on the stick the log is on; --stick names another of the player's, or
with a number before it one of a linked player: --stick 2:usb=E:
--effects none leaves the effects out of the project.

What reads a player's logs is named in its record.json, "log": a module of recorder/.
It has

  MAGIC                         how its files begin
  player_of(data)               the name of the player that wrote one, "" when it
                                does not say
  sticks(player, spec, path)    {name: (what the player calls it in a path, the
                                stick the file is on, or None)}
  beside(spec, data)            the names of the files that belong to a log
  thrown_away(data)             whether that was done on the player (may be missing)
  read(player, spec, paths, folder, tracks)
                                the lines of set.jsonl, the "set" line first;
                                tracks[i](path, seconds) and tracks[i].by_id(
                                number, seconds) give a load line's value for a
                                track of paths[i], and tracks[i].others[<player>]
                                does for the sticks named of a linked player

with `player` the player's model and `spec` its record.json.
"""
import argparse
import importlib
import os
import re
import shutil
import sys
import tempfile
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(os.path.dirname(HERE))]
from launcher import model, stick_tracks  # noqa: E402
from recorder import players, setfolder  # noqa: E402


def kinds():
    """[(player, its record.json, what reads its logs)] of the players that write one."""
    found = []
    for mid in players.ids():
        spec = players.load(mid)
        if "log" in spec:
            found.append((model.load(mid), spec, importlib.import_module("recorder." + spec["log"]["reader"])))
    return found


def kind_of(paths):
    """The entry of kinds() these logs are of."""
    known, found = kinds(), []
    for path in paths:
        with open(path, "rb") as f:
            data = f.read()
        fits = [kind for kind in known if data.startswith(kind[2].MAGIC)]
        if not fits:
            raise ValueError("%s is not a set log" % path)
        name = fits[0][2].player_of(data)
        own = [kind for kind in fits if kind[0].title == name] if name else fits
        if len(own) != 1:
            raise ValueError("%s is of a player that is not known: %s" % (path, name or "it does not say which"))
        found += own
    if any(kind[0].id != found[0][0].id for kind in found):
        raise ValueError("these logs are of different players")
    return found[0]


def logs_on(files):
    """{name: the folder it is in} of the logs on a stick."""
    folders = sorted({spec["log"]["folder"] for _player, spec, _reader in kinds()})
    return {name: folder for folder in folders for name in files.names(folder) if name.upper().endswith(".SET")}


def is_stick(path):
    return os.path.isfile(path) or os.path.isdir(path) and bool(logs_on(stick_tracks.Files(path)))


def last_kept(files, logs):
    """The last log that was not thrown away on the player. One that cannot be read, as when the
    power went just as it began, does not hide those before it."""
    wrong = "every log there was thrown away on the player"
    with tempfile.TemporaryDirectory(prefix="recset-") as temp:
        for name in sorted(logs, reverse=True):
            path = os.path.join(temp, name)
            files.copy("%s/%s" % (logs[name], name), path)
            try:
                _player, _spec, reader = kind_of([path])
            except ValueError as e:
                wrong = str(e).replace(path, name)
                print("%s is passed over: %s" % (name, wrong))
                continue
            with open(path, "rb") as f:
                if not getattr(reader, "thrown_away", lambda data: False)(f.read()):
                    return name
            print("%s was thrown away on the player" % name)
    raise ValueError(wrong)


def take(stick, name, to):
    """Copies a log, the last one without a name, and what belongs to it off a
    stick into the folder `to`, in its place there. Its path."""
    files = stick_tracks.Files(stick)
    logs = logs_on(files)
    if not logs:
        raise ValueError("%s has no set log" % stick)
    if name and name not in logs:
        raise ValueError("%s has no %s, but %s" % (stick, name, ", ".join(sorted(logs))))
    name = name or last_kept(files, logs)
    if len(logs) > 1:
        print("taking %s off %s, which has %s" % (name, stick, ", ".join(sorted(logs))))
    where = os.path.join(to, logs[name].strip("/"))
    os.makedirs(where)
    path = os.path.join(where, name)
    files.copy("%s/%s" % (logs[name], name), path)
    _player, spec, reader = kind_of([path])
    with open(path, "rb") as f:
        more = reader.beside(spec, f.read())
    for other in more:
        files.copy("%s/%s" % (logs[name], other), os.path.join(where, other))
    return path


def convert(paths, folder, named=None, taken=None):
    """`named` is {a stick's name: the stick}, with "<number>:" before it that of another
    player, `taken` {where a log was taken to: the stick}."""
    player, spec, reader = kind_of(paths)
    tracks, copied, elsewhere = [], {}, {}
    for name in [name for name in named or {} if ":" in name]:
        number, _, slot = name.partition(":")
        elsewhere.setdefault(number, {})[slot] = named.pop(name)
    for path in paths:
        sticks = reader.sticks(player, spec, path)
        unknown = set(named or {}).union(*elsewhere.values()) - set(sticks)
        if unknown:
            raise ValueError("this player's sticks are %s, not %s" % (", ".join(sticks), ", ".join(sorted(unknown))))
        where = {name: (prefix, (named or {}).get(name, (taken or {}).get(stick, stick)))
                 for name, (prefix, stick) in sticks.items()}
        tracks.append(setfolder.Tracks(folder, [s for s in where.values() if s[1]]))
        tracks[-1].copied = copied      # a track two of them played is copied once
        tracks[-1].others = {}
        for number, others in elsewhere.items():
            find = setfolder.Tracks(folder, [(sticks[slot][0], stick) for slot, stick in others.items()])
            find.copied = copied
            tracks[-1].others[int(number)] = find
    os.makedirs(folder, exist_ok=True)
    try:
        lines = reader.read(player, spec, paths, folder, tracks)
        with open(os.path.join(folder, setfolder.LOG), "w", encoding="utf-8", newline="\n") as f:
            write = setfolder.writer(f)
            for line in sorted(lines, key=lambda line: line["t"]):
                write(line)
    except BaseException:
        # Half a set would be taken for a recording, and the next try refused.
        for name in (setfolder.LOG, setfolder.MASTER):
            if os.path.exists(os.path.join(folder, name)):
                os.remove(os.path.join(folder, name))
        raise


def main():
    ap = argparse.ArgumentParser(usage=__doc__.split("usage: ")[1].splitlines()[0])
    ap.add_argument("set", nargs="+")
    ap.add_argument("--log", default="")
    ap.add_argument("--stick", action="append", default=[], metavar="<name>=<stick>")
    ap.add_argument("--effects", choices=("recorded", "daw", "similar", "none"), default="recorded")
    a = ap.parse_args()
    given, folder = a.set, ""
    problem = "" if all(re.match(r"(\d:)?\w+=", stick) for stick in a.stick) else (
        "--stick is given as <name>=<stick or its image>, of another player as <number>:<name>=<stick>")
    temp = tempfile.mkdtemp(prefix="recset-")
    try:
        if len(given) > 1 and not is_stick(given[-1]):
            *given, folder = given
        paths, taken = [], {}
        for n, path in enumerate(given):
            if not path.upper().endswith(".SET"):
                to = os.path.join(temp, str(n))
                taken[to], path = path, take(path, a.log, to)
            paths.append(path)
        folder = folder or os.path.splitext(os.path.basename(paths[0]))[0]
        problem = problem or setfolder.folder_problem(folder)
        if not problem:
            convert(paths, folder, dict(stick.split("=", 1) for stick in a.stick), taken)
    except (OSError, ValueError, wave.Error) as e:
        problem = str(e)
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    if problem:
        sys.exit("recset: " + problem)
    print("the set is in %s" % folder)
    setfolder.export(folder, a.effects)


if __name__ == "__main__":
    # A name with letters the console or a file does not take must not end this halfway.
    sys.stdout.reconfigure(errors="backslashreplace")
    main()
