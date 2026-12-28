#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""What on my USB stick will not play on the club's players? Reads the stick
and says per player which tracks, formats, playlists or formatting it cannot
use, and why. It needs no firmware, starts no player and takes seconds;
club_check.py is the thorough one, which plays the stick on the players
themselves.

  usage: stick_check.py <stick folder or drive> <deck> [<deck> ...] [options]
         stick_check.py <stick> --rig <saved rig>
    <deck>   a player by its id or a short name (nxs2, 2000nxs, 3000)
    --rig    a saved club rig (club_check.py --list names them)
    --all    name every track instead of the first few
    --json   print the result as JSON

The stick is only read. What a player can use comes from its maker: the rules
are in players/<id>/media.json, and a rule without a published source is not
there, so a player or a file this knows nothing about is left alone rather
than guessed at. The sources:

  formats, library, exFAT
      rekordbox's FAQ, "Which music file formats are supported by the DJ
      equipment?" and "Which DJ equipment supports exFAT?" (July 2026),
      https://rekordbox.com/en/support/faq/v7/, "The CDJ-3000X can browse
      tracks and playlists on a USB storage device only if OneLibrary has been
      exported", .../faq/trouble-shooting-7/, and the device overview of the
      rekordbox 7.3.0 notice.
  bits
      "Playable music file formats" in the operating instructions of the
      CDJ-900, CDJ-900NXS, CDJ-2000NXS2 and XDJ-RX2.

Exit status: 0 nothing found, 1 something found, 3 nothing found but a player's
formats are not known, 2 a usage error or a stick that cannot be read.
"""
import argparse
import json
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import club_check  # noqa: E402  (puts the emulator folder on sys.path)
from club_check import finding  # noqa: E402
from launcher import partial_stick, screen, units  # noqa: E402

EXTENSIONS = {".mp3": "mp3", ".aac": "aac", ".m4a": "mp4", ".mp4": "mp4", ".wav": "wav", ".aif": "aiff",
              ".aiff": "aiff", ".flac": "flac", ".fla": "flac"}
NAMES = {"mp3": "MP3", "aac": "AAC", "wav": "WAV", "aiff": "AIFF", "flac": "FLAC", "alac": "Apple Lossless"}
ONELIBRARY = "/PIONEER/rekordbox/exportLibrary.db"
SHOWN = 5


# --- the audio files ---------------------------------------------------------

def _wav(f):
    """(rate, bits) of a WAV file, from its fmt chunk."""
    if f.read(4) != b"RIFF" or f.read(8)[4:] != b"WAVE":
        return None, None
    while True:
        head = f.read(8)
        if len(head) < 8:
            return None, None
        size = struct.unpack("<I", head[4:])[0]
        if head[:4] == b"fmt ":
            _, _, rate, _, _, bits = struct.unpack("<HHIIHH", f.read(16))
            return rate, bits
        f.seek(size + (size & 1), 1)


def _aiff(f):
    """(rate, bits) of an AIFF file, from its COMM chunk; the rate is an
    80-bit float there."""
    if f.read(4) != b"FORM" or f.read(8)[4:] not in (b"AIFF", b"AIFC"):
        return None, None
    while True:
        head = f.read(8)
        if len(head) < 8:
            return None, None
        size = struct.unpack(">I", head[4:])[0]
        if head[:4] == b"COMM":
            _, _, bits, exponent, mantissa = struct.unpack(">HIHHQ", f.read(18))
            shift = 16383 + 63 - exponent
            return (mantissa >> shift if 0 <= shift < 64 else None), bits
        f.seek(size + (size & 1), 1)


def _flac(f):
    """(rate, bits) of a FLAC file, from its STREAMINFO block."""
    head = f.read(26)
    if head[:4] != b"fLaC" or len(head) < 26:
        return None, None
    packed = int.from_bytes(head[18:26], "big")
    return packed >> 44, (packed >> 36 & 31) + 1


def _boxes(f, end):
    """(kind, end) of each MP4 box up to `end`, the file at its contents."""
    while f.tell() + 8 <= end:
        start = f.tell()
        size, kind = struct.unpack(">I4s", f.read(8))
        if size == 1:
            size = struct.unpack(">Q", f.read(8))[0]
        stop = start + size if size else end
        if stop < f.tell() or stop > end:
            return
        yield kind, stop
        f.seek(stop)


def _mp4(f):
    """(kind, rate, bits) of an MP4 file: "alac" with the rate and depth of its
    decoder settings, or "aac". Its video, if any, is passed over."""
    def find(end, path):
        for kind, stop in _boxes(f, end):
            if kind != path[0]:
                continue
            if len(path) > 1:
                got = find(stop, path[1:])
                if got:
                    return got
                continue
            f.seek(8, 1)
            for entry, _ in _boxes(f, stop):
                if entry == b"mp4a":
                    return "aac", None, None
                if entry == b"alac":
                    f.seek(28, 1)
                    cookie = f.read(36)
                    if len(cookie) < 36 or cookie[4:8] != b"alac":
                        return "alac", None, None
                    return "alac", struct.unpack(">I", cookie[32:36])[0], cookie[17]
        return None

    end = f.seek(0, 2)
    f.seek(0)
    return find(end, (b"moov", b"trak", b"mdia", b"minf", b"stbl", b"stsd")) or (None, None, None)


def read_format(path):
    """(kind, rate, bits) of an audio file: a key of NAMES, the sampling rate
    in Hz and the bits per sample, each None when the file does not say."""
    kind = EXTENSIONS.get(os.path.splitext(path)[1].lower())
    reader = {"wav": _wav, "aiff": _aiff, "flac": _flac}.get(kind)
    try:
        if kind == "mp4":
            with open(path, "rb") as f:
                return _mp4(f)
        if reader:
            with open(path, "rb") as f:
                return (kind,) + reader(f)
    except (OSError, struct.error):
        return (None if kind == "mp4" else kind), None, None
    return kind, None, None


# --- the stick ---------------------------------------------------------------

def _audio_files(stick):
    """The audio files of a stick whose database cannot be read, as tracks."""
    for folder, subdirs, files in os.walk(stick):
        subdirs[:] = sorted(d for d in subdirs if not d.startswith((".", "$")) and d.lower() != "pioneer")
        for name in sorted(files):
            if os.path.splitext(name)[1].lower() in EXTENSIONS and not name.startswith("."):
                yield {"id": None, "title": name, "artist": "", "path": os.path.join(folder, name)}


def read_stick(stick):
    """{"tracks", "playlists", "device", "onelibrary", "unreadable"}: each track
    with its "path" (None when the file is not there), "kind", "rate", "bits"
    and "size"; the playlists; and which of the two rekordbox libraries the
    stick has. ValueError when it holds neither a library nor audio."""
    pdb = partial_stick.database(stick)
    out = {"device": pdb is not None, "onelibrary": partial_stick.find(stick, ONELIBRARY) is not None,
           "playlists": [], "unreadable": None}
    tracks = None
    if pdb:
        try:
            tracks = [t for t in partial_stick.read_tracks(pdb) if t["audio"] and ".." not in t["audio"].split("/")]
            out["playlists"] = partial_stick.read_playlists(pdb)
        except ValueError as e:
            tracks, out["unreadable"] = None, str(e)
    if tracks is None:
        tracks = list(_audio_files(stick))
        if not tracks and not pdb and not out["onelibrary"]:
            raise ValueError("%s has no rekordbox library and no music on it" % stick)
    for t in tracks:
        if "path" not in t:
            t["path"] = partial_stick.find(stick, t["audio"])
        t["kind"], t["rate"], t["bits"], t["size"] = None, None, None, None
        if t["path"]:
            t["kind"], t["rate"], t["bits"] = read_format(t["path"])
            t["size"] = os.path.getsize(t["path"])
    if pdb and not os.path.isfile(pdb):
        raise ValueError("%s went away during the check" % stick)
    out["tracks"] = tracks
    return out


# --- the players -------------------------------------------------------------

def media(model_id):
    """players/<id>/media.json, {} for a player without one."""
    try:
        with open(os.path.join(units.folder(model_id), "media.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def _khz(rate):
    return "%g kHz" % (rate / 1000.0)


def will_not_play(track, rules):
    """Why a player with these rules cannot play the track, or None."""
    formats, kind = rules.get("formats"), track["kind"]
    if not formats or kind is None:
        return None
    if kind not in formats:
        return "%s, which this player does not play" % NAMES[kind]
    if track["rate"] and track["rate"] > formats[kind]:
        return "%s at %s; this player plays it up to %s" % (NAMES[kind], _khz(track["rate"]), _khz(formats[kind]))
    if track["bits"] and track["bits"] > rules.get("bits", track["bits"]):
        return "%s with %d bits per sample; this player plays up to %d" % (NAMES[kind], track["bits"], rules["bits"])
    return None


def track_name(track):
    return " - ".join(x for x in (track["artist"], track["title"]) if x)


def _tracks(n):
    return "1 track" if n == 1 else "%d tracks" % n


def _group(code, why, tracks):
    return dict(finding("fail", code, "%s: %s" % (_tracks(len(tracks)), why)), tracks=[track_name(t) for t in tracks])


def stick_findings(stick):
    """What is wrong on every player."""
    out = []
    missing = [t for t in stick["tracks"] if not t["path"]]
    empty = [t for t in stick["tracks"] if t["size"] == 0]
    if missing:
        out.append(_group("missing", "in the stick's library, but the music file is not on the stick", missing))
    if empty:
        out.append(_group("empty", "the music file is empty (0 bytes)", empty))
    if stick["unreadable"]:
        out.append(finding("warn", "unreadable", "the stick's Device Library (export.pdb) could not be read, so only "
                                                 "its music files were checked: export the stick again"))
    known = {t["id"] for t in stick["tracks"]}
    for p in stick["playlists"]:
        lost = sum(i not in known for i in p["tracks"])
        if lost:
            out.append(finding("warn", "playlist_lost", "playlist \"%s\" lists %s the stick's library does not have"
                               % (p["name"], _tracks(lost))))
    return out


def library_findings(stick, rules):
    """Whether the player finds the stick's tracks and playlists at all."""
    needs = rules.get("library")
    if needs == "onelibrary" and stick["device"] and not stick["onelibrary"]:
        return [finding("fail", "no_onelibrary", "this player shows the tracks and playlists of a OneLibrary only, and "
                                                 "the stick has just the older Device Library: in rekordbox, right-click "
                                                 "OneLibrary under the stick and choose Convert from Device Library")]
    if needs == "device" and stick["onelibrary"] and not stick["device"]:
        return [finding("fail", "no_device_library", "this player shows the tracks and playlists of a Device Library "
                                                     "only, and the stick has just a OneLibrary: export it again "
                                                     "with rekordbox 7.3.0 or later, which writes both")]
    if needs == "onelibrary" and stick["device"]:
        return [finding("info", "onelibrary_unread", "this player reads the stick's OneLibrary, which this check "
                                                     "cannot: its music files were checked, its playlists not")]
    return []


def judge(model_id, stick, filesystem=None):
    """The findings for one player. A finding about tracks names them in
    "tracks", and the playlists they are in follow in "playlists"."""
    rules = media(model_id)
    out = club_check.filesystem_findings(filesystem, model_id) + library_findings(stick, rules)
    reasons = {}
    for t in stick["tracks"]:
        why = will_not_play(t, rules)
        if why:
            reasons.setdefault(why, []).append(t)
    for why, tracks in sorted(reasons.items(), key=lambda r: -len(r[1])):
        out.append(_group("format", why, tracks))
        if rules.get("library") != "onelibrary":
            ids = {t["id"] for t in tracks}
            counts = [(p["name"], sum(i in ids for i in p["tracks"]), len(p["tracks"])) for p in stick["playlists"]]
            out[-1]["playlists"] = ["%s (%d of %d)" % c for c in counts if c[1]]
    if not rules.get("formats"):
        out.append(finding("unsure", "no_formats", "the maker's list of formats does not cover this player, so the "
                                                   "music files were not checked for it"))
    return out


def check(rig, stick, filesystem=None):
    players, seen = [], set()
    for p in rig["players"]:
        if p["model"] not in seen:
            seen.add(p["model"])
            fs = judge(p["model"], stick, filesystem)
            players.append({"model": p["model"], "title": p["title"], "level": club_check.worst(fs), "findings": fs})
    fs = stick_findings(stick)
    return {"tracks": len(stick["tracks"]), "playlists": len(stick["playlists"]), "level": club_check.worst(fs),
            "findings": fs, "players": players}


def exit_code(result):
    levels = {result["level"]} | {p["level"] for p in result["players"]}
    if levels & {"fail", "warn"}:
        return 1
    return 3 if "unsure" in levels else 0


# --- output ------------------------------------------------------------------

HEADLINE = {"ok": "nothing found", "info": "nothing found", "warn": "something to look at", "unsure": "not known",
            "fail": "a problem"}


def _some(names, everything):
    if everything or len(names) <= SHOWN:
        return names
    return names[:SHOWN] + ["and %d more (--all names them)" % (len(names) - SHOWN)]


def _lines(findings, everything):
    for f in findings:
        yield "    %-6s %s" % (club_check.MARK[f["level"]], f["text"])
        for name in _some(f.get("tracks", []), everything):
            yield "             %s" % name
        if f.get("playlists"):
            yield "           in playlists: %s" % ", ".join(_some(f["playlists"], everything))


def text_report(result, everything=False):
    lines = ["Stick: %s, %s, %d playlist%s" % (result["stick"], _tracks(result["tracks"]), result["playlists"],
                                                "" if result["playlists"] == 1 else "s")]
    if result["findings"]:
        lines += ["", "On every player: %s" % HEADLINE[result["level"]]]
        lines += _lines(result["findings"], everything)
    for p in result["players"]:
        lines += ["", "%s: %s" % (p["title"], HEADLINE[p["level"]])]
        lines += _lines(p["findings"], everything)
    lines += ["", "This reads the files only. To see a player load and play them, run club_check.py."]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="stick_check.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("stick", help="the stick's drive or folder")
    ap.add_argument("decks", nargs="*", help="the players to check for")
    ap.add_argument("--rig", help="a saved club rig instead of naming the players")
    ap.add_argument("--all", action="store_true", help="name every track")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if bool(a.rig) == bool(a.decks):
        sys.stderr.write("name the players or give --rig\n")
        return 2
    if not os.path.isdir(a.stick):
        sys.stderr.write("%s is not a folder or drive: give the stick itself, not an image of it\n" % a.stick)
        return 2
    try:
        rig = club_check.load_rig(a.rig, a.decks)
        stick = read_stick(a.stick)
    except (club_check.RigError, OSError, ValueError) as e:
        sys.stderr.write("%s\n" % e)
        return 2
    result = dict(check(rig, stick, club_check.stick_filesystem(a.stick)), stick=a.stick)
    if a.json:
        print(json.dumps(result, indent=1))
    else:
        print(text_report(result, a.all))
    return exit_code(result)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    sys.exit(main())
