#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build a rekordbox collection.xml from a plain folder of music, for baken's
`expressport --generate-analysis` to write a USB export from (baken:
github.com/M-Igashi/baken, MIT).

baken's own XML parser only needs TrackID, Name, Location and enough of Kind
plus the file extension to resolve a file type; TotalTime/BitRate/SampleRate/
AverageBpm can be left at 0 and baken fills them in from the decoded audio
when it generates analysis itself. What it does not do is detect a beat grid
from the audio -- a <TEMPO> child is copied straight onto the ANLZ beat-grid
tag, so a BPM known up front belongs here. This reads a BPM tag when the file
has one, with bpm_estimate.py measuring the first beat, and has it measure
the tempo as well otherwise; a track
with neither loads with no beat grid rather than failing.

Location must match baken's own decoder (a rekordbox "file://localhost" URL,
POSIX slashes, percent-encoded, ':' and '/' left bare) -- reimplemented here
rather than shelling out to baken for it, since this script has no other
reason to depend on it at run time.

make_test_stick.py writes its synthetic tracks through the same track_xml()
and document(), with the grid, key and cue points it knows exactly.

usage: python collection_xml.py <music_dir> <collection.xml> [--playlist NAME]
"""
import argparse
import os
import sys
import xml.sax.saxutils as sax
from pathlib import Path

if __package__ in (None, ""):
    sys.path[: not sys.flags.safe_path] = [str(Path(__file__).resolve().parents[2])]
from scripts.media import bpm_estimate

try:
    import mutagen
except ImportError:
    mutagen = None

KIND_BY_EXT = {
    ".mp3": "MP3 File",
    ".flac": "FLAC File",
    ".wav": "WAV File",
    ".aiff": "AIFF File",
    ".aif": "AIFF File",
}
# .m4a/.aac need the container's codec to tell AAC from ALAC; see kind_for().
CONTAINER_EXT = {".m4a", ".aac", ".mp4"}
AUDIO_EXT = set(KIND_BY_EXT) | CONTAINER_EXT


def encode_location(path):
    posix = path.replace("\\", "/")
    if not posix.startswith("/"):
        posix = "/" + posix
    unreserved = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~/:"
    out = ["file://localhost"]
    for byte in posix.encode("utf-8"):
        c = chr(byte)
        if byte < 128 and c in unreserved:
            out.append(c)
        else:
            out.append("%%%02X" % byte)
    return "".join(out)


def kind_for(path, ext, audio):
    if ext not in CONTAINER_EXT:
        return KIND_BY_EXT[ext]
    codec = getattr(getattr(audio, "info", None), "codec", "") if audio else ""
    return "ALAC File" if codec == "alac" else "M4A File"


def read_tags(path):
    """Best-effort tag read; every field defaults to empty/zero, which baken
    accepts and fills in from the audio itself where it can."""
    tags = {"title": "", "artist": "", "album": "", "genre": "", "bpm": 0.0,
            "duration": 0, "bitrate": 0, "sample_rate": 0}
    audio = None
    if mutagen is None:
        return tags, audio
    try:
        audio = mutagen.File(path, easy=True)
    except Exception:
        return tags, None
    if audio is None:
        return tags, None
    if audio.tags:
        for key in ("title", "artist", "album", "genre", "bpm"):
            values = audio.tags.get(key)
            if values:
                tags[key] = values[0]
    try:
        tags["bpm"] = float(tags["bpm"]) if tags["bpm"] else 0.0
    except ValueError:
        tags["bpm"] = 0.0
    info = getattr(audio, "info", None)
    if info is not None:
        tags["duration"] = int(getattr(info, "length", 0) or 0)
        tags["bitrate"] = int(getattr(info, "bitrate", 0) or 0) // 1000
        tags["sample_rate"] = int(getattr(info, "sample_rate", 0) or 0)
    return tags, audio


OCTAVE_TOLERANCE = 0.06   # how near 2x or 1/2 the estimate must sit to the tag


def tag_octave(path, bpm, estimated, notes):
    """The tag's BPM, doubled or halved when the audio says it is an octave
    off. Taggers often write half time for fast tracks (103 for a 206 BPM
    hardstyle edit), and the deck would then show and grid it at half speed.
    The tag stays the source of the value, and the estimate only picks the
    octave. Without numpy or a decoder, or with no clear beat or none that
    settles the octave, the tag is kept."""
    if not estimated or not estimated.octave:
        return bpm
    for factor in (2.0, 0.5):
        if abs(estimated[0] / (bpm * factor) - 1.0) <= OCTAVE_TOLERANCE:
            notes.append("%s: BPM tag %g is an octave off the audio (~%.0f); using %g"
                         % (os.path.basename(path), bpm, estimated[0], bpm * factor))
            return bpm * factor
    return bpm


def tag_rounding(bpm):
    """How far from the true tempo rounding alone can put a tag: half of the
    last decimal it gives, of which a grid holds two."""
    return next((0.5 / 10 ** digits for digits in (0, 1) if round(bpm, digits) == bpm), 0.005)


def tagged_tempo(path, tag, notes):
    """(bpm, first_beat_seconds) for a track with a BPM tag: the tag, put in
    the right octave, with what its rounding hides and the first beat measured
    from the audio. Where that shows no steady beat at the tag's tempo, the
    tag alone, from the start of the track."""
    samples = bpm_estimate.decode(path)
    if samples is None:
        return tag, 0.0
    bpm = tag_octave(path, tag, bpm_estimate.measure(samples), notes)
    # A doubled tag has its rounding doubled with it.
    return bpm_estimate.measure_tagged(samples, bpm, tag_rounding(tag) * bpm / tag) or (bpm, 0.0)


def resolve_tempo(path, tags, notes):
    """(bpm, first_beat_seconds) for a track nothing is known about up front:
    the BPM tag (checked against the audio), else the estimate, else
    None -- no beat grid, with the reason added to notes."""
    if tags["bpm"] > 0:
        return tagged_tempo(path, tags["bpm"], notes)
    estimated = bpm_estimate.estimate(path)
    if estimated:
        if not estimated.steady:
            notes.append("%s: the tempo changes or drifts, and a beat grid has only one: %.2f BPM, "
                         "right for part of the track at most" % (os.path.basename(path), estimated.bpm))
        return estimated.bpm, estimated.offset
    notes.append("%s: no beat grid: no BPM tag, and %s"
                 % (os.path.basename(path), bpm_estimate.problem(path)))
    return None


MEMORY_CUE = -1   # a <POSITION_MARK>'s Num for a memory cue; hot cues are 0 (A) to 7 (H)


def position_mark_xml(start, num=MEMORY_CUE):
    """One cue point as rekordbox's <POSITION_MARK>: Type 0 (a cue, not a
    loop), Start in seconds. baken copies it onto the stick's cue list."""
    return '      <POSITION_MARK Name="" Type="0" Start="%.3f" Num="%d"/>\n' % (start, num)


def track_xml(track_id, path, tags, audio, notes, tempo=None, key="", marks=(), rating=None):
    """One <TRACK>. tempo is (bpm, first_beat_seconds) when the caller knows
    it exactly (make_test_stick.py does), or None to take it from the tags or
    the audio as resolve_tempo() does. key is rekordbox's Tonality ("Am",
    "F#m", ...); marks are (start_seconds, num) cue points; rating is the
    star count 0..5 (rekordbox's Rating 0, 51, 102, 153, 204, 255), None
    leaves the attribute out."""
    ext = os.path.splitext(path)[1].lower()
    name = tags["title"] or os.path.splitext(os.path.basename(path))[0]
    if tempo is None:
        tempo = resolve_tempo(path, tags, notes)

    attrs = {
        "TrackID": str(track_id),
        "Name": name,
        "Artist": tags["artist"],
        "Album": tags["album"],
        "Genre": tags["genre"],
        "Kind": kind_for(path, ext, audio),
        "Size": str(os.path.getsize(path)),
        "TotalTime": str(tags["duration"]),
        "AverageBpm": "%.2f" % (tempo[0] if tempo else 0.0),
        "BitRate": str(tags["bitrate"]),
        "SampleRate": str(tags["sample_rate"]),
        "Location": encode_location(os.path.abspath(path)),
        "Tonality": key,
    }
    if rating is not None:
        attrs["Rating"] = str(51 * int(rating))
    line = "    <TRACK " + " ".join(
        '%s="%s"' % (k, sax.escape(v)) for k, v in attrs.items())
    children = []
    if tempo is not None:
        bpm, offset = tempo
        children.append('      <TEMPO Inizio="%.3f" Bpm="%.2f" Metro="4/4" Battito="1"/>\n'
                        % (offset, bpm))
    children.extend(position_mark_xml(start, num) for start, num in marks)
    if not children:
        return line + "/>\n"
    return line + ">\n" + "".join(children) + "    </TRACK>\n"


def build(music_dir, playlist_name):
    """(xml_text, notes, track count): notes lists every track that ends up
    with no beat grid or a doubtful one and why, for the caller to show."""
    files = sorted(
        os.path.join(music_dir, n) for n in os.listdir(music_dir)
        if os.path.splitext(n)[1].lower() in AUDIO_EXT
    )
    if not files:
        raise SystemExit("no audio files (%s) found in %s" % (", ".join(sorted(AUDIO_EXT)), music_dir))

    notes = []
    tracks = []
    for i, path in enumerate(files, start=1):
        tags, audio = read_tags(path)
        tracks.append(track_xml(i, path, tags, audio, notes))
    return document(tracks, playlist_name), notes, len(tracks)


def document(tracks, playlist_name, product="collection_xml.py"):
    """The whole collection.xml around the <TRACK> entries in `tracks`
    (TrackIDs 1..n), with one playlist that holds all of them in order."""
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n',
           '<DJ_PLAYLISTS Version="1.0.0">\n',
           '  <PRODUCT Name="cdj-nxs2-re %s" Version="1" Company="none"/>\n' % sax.escape(product),
           '  <COLLECTION Entries="%d">\n' % len(tracks)]
    out.extend(tracks)
    out.append('  </COLLECTION>\n')
    out.append('  <PLAYLISTS>\n')
    out.append('    <NODE Type="0" Name="ROOT" Count="1">\n')
    out.append('      <NODE Name="%s" Type="1" KeyType="0" Entries="%d">\n'
                % (sax.escape(playlist_name), len(tracks)))
    for i in range(1, len(tracks) + 1):
        out.append('        <TRACK Key="%d"/>\n' % i)
    out.append('      </NODE>\n')
    out.append('    </NODE>\n')
    out.append('  </PLAYLISTS>\n')
    out.append('</DJ_PLAYLISTS>\n')
    return "".join(out)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("music_dir")
    ap.add_argument("collection_xml")
    ap.add_argument("--playlist", default="All Tracks")
    args = ap.parse_args(argv)

    if mutagen is None:
        sys.exit("no mutagen: python -m pip install mutagen (see requirements.txt)")
    xml_text, notes, n = build(args.music_dir, args.playlist)
    with open(args.collection_xml, "w", encoding="utf-8") as f:
        f.write(xml_text)
    for note in notes:
        print("note: %s" % note)
    print("wrote %s (%d tracks, playlist %r)" % (args.collection_xml, n, args.playlist))


if __name__ == "__main__":
    main(sys.argv[1:])
