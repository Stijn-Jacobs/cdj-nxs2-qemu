# SPDX-License-Identifier: GPL-2.0-or-later
"""A part of a large USB stick, enough to check it on a player.

A player lists the tracks from the rekordbox database and opens the audio and
analysis files of the track it loads only. So of a stick too large for the
check's image, everything in PIONEER but the analysis and artwork is copied,
plus the audio, analysis and artwork of the tracks the check can load: the
first rows of the track list under each order a player may show it in. The
stick is only read.

The database is export.pdb (DeviceSQL), laid out as Deep Symmetry's
djl-analysis describes it."""
import os
import shutil
import struct
import unicodedata

# What of the stick is copied at most: with make_usb_image's spare room this
# stays under the 2 GB a FAT16 image holds.
BUDGET = 1600 << 20
# Rows taken beyond the asked ones, for a list order off by a few places.
SPARE_ROWS = 3

TRACKS, ARTISTS, ALBUMS, PLAYLISTS, PLAYLIST_ENTRIES, ARTWORK = 0, 2, 3, 7, 8, 13
HEAP = 0x28
GROUP = 0x24        # sixteen row offsets, their presence bits and a spare word
# Indexes into a track row's string offsets, which start at TRACK_STRINGS.
TRACK_STRINGS, ANALYZE_PATH, TITLE, FILE_PATH = 0x5E, 14, 17, 20


def _string(page, at):
    """The DeviceSQL string at `at`."""
    kind = page[at]
    if kind & 1:
        return page[at + 1:at + (kind >> 1)].decode("ascii", "replace")
    length = struct.unpack_from("<H", page, at + 1)[0]
    text = page[at + 4:at + length]
    return text.decode("utf-16-le" if kind & 0x10 else "ascii", "replace")


def _rows(data, page_len, first, last):
    """(page, row offset) of each row present in the table's chain of pages."""
    index, seen = first, set()
    while index not in seen:
        seen.add(index)
        page = data[index * page_len:(index + 1) * page_len]
        if len(page) < page_len:
            raise ValueError("a table runs past the end of the database")
        offsets = int.from_bytes(page[0x18:0x1B], "little") & 0x1FFF
        if not page[0x1B] & 0x40:
            for n in range(offsets):
                group, i = divmod(n, 16)
                base = page_len - group * GROUP
                if struct.unpack_from("<H", page, base - 4)[0] >> i & 1:
                    yield page, HEAP + struct.unpack_from("<H", page, base - 6 - 2 * i)[0]
        if index == last:
            break
        index = struct.unpack_from("<I", page, 12)[0]


def _name(page, row, near):
    """An artist's or album's name: its offset is a byte, or a word after it
    when the row's subtype says far."""
    if struct.unpack_from("<H", page, row)[0] & 4:
        offset = struct.unpack_from("<H", page, row + near + 1)[0]
    else:
        offset = page[row + near]
    return _string(page, row + offset)


def _tables(pdb):
    """rows(kind) over the tables of an export.pdb. ValueError when the file is
    not such a database. `pdb` is its path or its bytes."""
    data = pdb
    if not isinstance(pdb, bytes):
        with open(pdb, "rb") as f:
            data = f.read()
    page_len, tables = struct.unpack_from("<2I", data, 4)
    if not 512 <= page_len <= 1 << 16:
        raise ValueError("not a rekordbox database: page length %d" % page_len)
    spans = {}
    for i in range(tables):
        kind, _, first, last = struct.unpack_from("<4I", data, 0x1C + 16 * i)
        spans[kind] = (first, last)

    def rows(kind):
        return _rows(data, page_len, *spans[kind]) if kind in spans else ()
    return rows


def read_tracks(pdb):
    """The tracks of an export.pdb, in the order of its rows: dicts with
    "id", "title", "artist", "album", "number", "audio", "analysis" and
    "artwork", the last three as paths on the stick ("" without one). `pdb` is
    the file's path or its bytes. ValueError when the file is not such a database."""
    try:
        rows = _tables(pdb)
        artists = {struct.unpack_from("<I", p, r + 4)[0]: _name(p, r, 9) for p, r in rows(ARTISTS)}
        albums = {struct.unpack_from("<I", p, r + 12)[0]: _name(p, r, 0x15) for p, r in rows(ALBUMS)}
        artwork = {struct.unpack_from("<I", p, r)[0]: _string(p, r + 4) for p, r in rows(ARTWORK)}
        out = []
        for page, row in rows(TRACKS):
            strings = struct.unpack_from("<21H", page, row + TRACK_STRINGS)
            out.append({
                "id": struct.unpack_from("<I", page, row + 0x48)[0],
                "title": _string(page, row + strings[TITLE]),
                "artist": artists.get(struct.unpack_from("<I", page, row + 0x44)[0], ""),
                "album": albums.get(struct.unpack_from("<I", page, row + 0x40)[0], ""),
                "number": struct.unpack_from("<I", page, row + 0x34)[0],
                "audio": _string(page, row + strings[FILE_PATH]),
                "analysis": _string(page, row + strings[ANALYZE_PATH]),
                "artwork": artwork.get(struct.unpack_from("<I", page, row + 0x1C)[0], ""),
            })
        return out
    except (struct.error, IndexError) as e:
        raise ValueError("not a rekordbox database: %s" % e)


def read_playlists(pdb):
    """The playlists of an export.pdb, folders left out: dicts with "name" (the
    folders it is in first, "Clubs / Friday") and "tracks", their ids in the
    playlist's order. ValueError when the file is not such a database."""
    try:
        rows = _tables(pdb)
        nodes = {}
        for page, row in rows(PLAYLISTS):
            parent, _, _, ident, folder = struct.unpack_from("<5I", page, row)
            nodes[ident] = (parent, folder, _string(page, row + 20))
        entries = {}
        for page, row in rows(PLAYLIST_ENTRIES):
            position, track, playlist = struct.unpack_from("<3I", page, row)
            entries.setdefault(playlist, []).append((position, track))
    except (struct.error, IndexError) as e:
        raise ValueError("not a rekordbox database: %s" % e)
    out = []
    for ident, (parent, folder, name) in nodes.items():
        if folder:
            continue
        seen = {ident}
        while parent in nodes and parent not in seen:
            seen.add(parent)
            name = "%s / %s" % (nodes[parent][2], name)
            parent = nodes[parent][0]
        out.append({"name": name, "tracks": [t for _, t in sorted(entries.get(ident, []))]})
    return out


def _plain(text):
    """text without case or accents."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


def _letters_first(text):
    """Letters ahead of digits and signs."""
    return (not text[:1].isalpha(), _plain(text))


def orders(tracks):
    """The orders a player may list the tracks in: by title under a few
    collations, by artist, by album, and as the database has them. Which one a
    player uses is not known for every player and alphabet, so the check copies
    the first rows of each."""
    by = [lambda t: t["title"].casefold(),
          lambda t: _plain(t["title"]),
          lambda t: _letters_first(t["title"]),
          lambda t: t["title"],
          lambda t: (_plain(t["artist"]), _plain(t["album"]), t["number"], _plain(t["title"])),
          lambda t: (not t["artist"], _letters_first(t["artist"]), _plain(t["album"]), t["number"]),
          lambda t: (_plain(t["album"]), t["number"], _plain(t["title"])),
          lambda t: (not t["album"], _letters_first(t["album"]), t["number"]),
          lambda t: t["id"]]
    return [sorted(tracks, key=key) for key in by] + [list(tracks)]


def candidates(tracks, rows):
    """The tracks to copy, the likeliest first: every order's first row, then
    every order's second, up to `rows` and a few spare."""
    lists = orders(tracks)
    out, taken = [], set()
    for row in range(min(rows + SPARE_ROWS, len(tracks))):
        for listed in lists:
            if id(listed[row]) not in taken:
                taken.add(id(listed[row]))
                out.append(listed[row])
    return out


def find(folder, path):
    """The file a database path ("/Contents/a/b.mp3") names under `folder`,
    whatever its case or Unicode form there (FAT, HFS+), or None."""
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return None
        here = os.path.join(folder, part)
        if not os.path.exists(here):
            want = unicodedata.normalize("NFC", part).casefold()
            try:
                names = os.listdir(folder)
            except OSError:
                return None
            here = next((os.path.join(folder, n) for n in names
                         if unicodedata.normalize("NFC", n).casefold() == want), None)
            if here is None:
                return None
        folder = here
    return folder


def database(stick):
    """The stick's export.pdb, or None."""
    return find(stick, "/PIONEER/rekordbox/export.pdb")


def larger_than(folder, budget=BUDGET):
    """True when the folder holds more than `budget` bytes."""
    total = 0
    for d, _, files in os.walk(folder):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(d, name))
            except OSError:
                pass
            if total > budget:
                return True
    return False


def _settings_files(stick):
    """(file, its path under the stick) of PIONEER without the per-track
    analysis and artwork."""
    pioneer = find(stick, "/PIONEER")
    for d, subdirs, files in os.walk(pioneer):
        if d == pioneer:
            subdirs[:] = [s for s in subdirs if s.casefold() not in ("usbanlz", "artwork")]
        for name in files:
            path = os.path.join(d, name)
            yield path, os.path.relpath(path, stick)


def _track_files(stick, track):
    """(file, its path under the stick) of one track: audio, the folder of its
    analysis, and its artwork in both sizes. None when the audio is missing."""
    audio = find(stick, track["audio"])
    if audio is None or not os.path.isfile(audio):
        return None
    out = [audio]
    analysis = track["analysis"] and find(stick, os.path.dirname(track["analysis"]))
    if analysis:
        out += [os.path.join(analysis, n) for n in os.listdir(analysis)]
    art = track["artwork"] and find(stick, track["artwork"])
    if art:
        stem, ext = os.path.splitext(art)
        out += [p for p in (art, stem + "_m" + ext) if os.path.isfile(p)]
    return [(p, os.path.relpath(p, stick)) for p in out if os.path.isfile(p)]


def copy(stick, dest, rows, budget=BUDGET):
    """Copy into `dest` what a check of the first `rows` rows of `stick` needs.
    Returns {"tracks": on the stick, "copied": how many of them have their
    files in dest}. ValueError when the stick has no database that can be read
    or the database alone does not fit."""
    pdb = database(stick)
    if pdb is None:
        raise ValueError("%s has no PIONEER/rekordbox/export.pdb, which names the tracks to copy" % stick)
    tracks = read_tracks(pdb)
    if not tracks:
        raise ValueError("the database of %s lists no tracks" % stick)
    files = dict(_settings_files(stick))
    used = sum(os.path.getsize(p) for p in files)
    if used > budget:
        raise ValueError("the database of %s alone is %d MB, more than the check can copy" % (stick, used >> 20))
    copied = 0
    for track in candidates(tracks, rows):
        more = _track_files(stick, track)
        if more is None:
            continue
        size = sum(os.path.getsize(p) for p, rel in more if p not in files)
        if used + size > budget:
            continue
        used += size
        files.update(more)
        copied += 1
    if not copied:
        raise ValueError("none of the first tracks of %s could be copied" % stick)
    for path, rel in files.items():
        target = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(path, target)
    return {"tracks": len(tracks), "copied": copied}
