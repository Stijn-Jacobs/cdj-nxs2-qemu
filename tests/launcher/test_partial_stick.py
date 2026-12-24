# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/partial_stick.py on synthetic exports: a database written here to
the DeviceSQL layout, with files beside it."""
import os
import struct

import pytest

from launcher import partial_stick

PAGE = 4096
TRACKS, ARTISTS, ALBUMS, ARTWORK = 0, 2, 3, 13


def text(s):
    """A DeviceSQL string: short ASCII, or long UTF-16."""
    if s.isascii() and len(s) < 126:
        return bytes([(len(s) + 1) << 1 | 1]) + s.encode()
    raw = s.encode("utf-16-le")
    return b"\x90" + struct.pack("<H", len(raw) + 4) + b"\0" + raw


def track_row(n, title, artist_id, album_id, audio, analysis, artwork_id):
    fixed = bytearray(0x5E)
    struct.pack_into("<H", fixed, 0, 0x24)
    struct.pack_into("<I", fixed, 0x1C, artwork_id)
    struct.pack_into("<III", fixed, 0x40, album_id, artist_id, n)
    strings, offsets = b"", []
    values = {partial_stick.ANALYZE_PATH: analysis, partial_stick.TITLE: title, partial_stick.FILE_PATH: audio}
    for i in range(21):
        offsets.append(0x5E + 42 + len(strings))
        strings += text(values.get(i, ""))
    return bytes(fixed) + struct.pack("<21H", *offsets) + strings


def artist_row(i, name, far=False):
    if far:
        return struct.pack("<HHIBBH", 0x64, 0, i, 3, 0, 12) + text(name)
    return struct.pack("<HHIBB", 0x60, 0, i, 3, 10) + text(name)


def album_row(i, name):
    return struct.pack("<HHIIIIBB", 0x80, 0, 0, 0, i, 0, 3, 22) + text(name)


def pages(kind, rows, first, deleted=()):
    """The table's pages from page number `first`."""
    out, at = [], 0
    while at < len(rows) or not out:
        page, offsets, used = bytearray(PAGE), [], 0
        while at < len(rows):
            groups = len(offsets) // 16 + 1
            if 0x28 + used + len(rows[at]) > PAGE - groups * 0x24:
                break
            offsets.append(used)
            page[0x28 + used:0x28 + used + len(rows[at])] = rows[at]
            used += len(rows[at]) + (-len(rows[at]) % 4)
            at += 1
        index = first + len(out)
        struct.pack_into("<III", page, 4, index, kind, index + 1)
        page[0x18:0x1B] = len(offsets).to_bytes(3, "little")
        page[0x1B] = 0x24
        start = at - len(offsets)
        for n, offset in enumerate(offsets):
            group, i = divmod(n, 16)
            base = PAGE - group * 0x24
            struct.pack_into("<H", page, base - 6 - 2 * i, offset)
            if start + n not in deleted:
                bits = struct.unpack_from("<H", page, base - 4)[0]
                struct.pack_into("<H", page, base - 4, bits | 1 << i)
        out.append(bytes(page))
    return out


def write_pdb(path, tables, deleted=()):
    """tables: {kind: [row bytes]}."""
    head = bytearray(PAGE)
    body, at = [], 1
    struct.pack_into("<II", head, 4, PAGE, len(tables))
    for i, (kind, rows) in enumerate(tables.items()):
        got = pages(kind, rows, at, deleted if kind == TRACKS else ())
        struct.pack_into("<IIII", head, 0x1C + 16 * i, kind, 0, at, at + len(got) - 1)
        body += got
        at += len(got)
    with open(path, "wb") as f:
        f.write(bytes(head) + b"".join(body))


def make_stick(root, titles, artists=None, deleted=(), size=10):
    """A stick with one track per title, each with audio, analysis and artwork."""
    artists = artists or ["Artist"] * len(titles)
    names = sorted(set(artists))
    rows = []
    for i, title in enumerate(titles):
        audio = "/Contents/%s/%s.mp3" % (artists[i], title)
        analysis = "/PIONEER/USBANLZ/P%03d/%08X/ANLZ0000.DAT" % (i % 100, i)
        rows.append(track_row(i + 1, title, names.index(artists[i]) + 1, 1, audio, analysis, i + 1))
        for path, data in ((audio, b"a" * size), (analysis, b"d"), (analysis[:-3] + "EXT", b"e"),
                           ("/PIONEER/Artwork/00001/a%d.jpg" % i, b"j"),
                           ("/PIONEER/Artwork/00001/a%d_m.jpg" % i, b"m")):
            full = str(root) + path
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as f:
                f.write(data)
    art = [struct.pack("<I", i + 1) + text("/PIONEER/Artwork/00001/a%d.jpg" % i) for i in range(len(titles))]
    os.makedirs(str(root) + "/PIONEER/rekordbox", exist_ok=True)
    with open(str(root) + "/PIONEER/MYSETTING.DAT", "wb") as f:
        f.write(b"set")
    write_pdb(str(root) + "/PIONEER/rekordbox/export.pdb",
              {TRACKS: rows, ARTISTS: [artist_row(i + 1, n, far=i == 0) for i, n in enumerate(names)],
               ALBUMS: [album_row(1, "Album")], ARTWORK: art}, deleted)
    return root


def files_of(folder):
    return sorted(os.path.relpath(os.path.join(d, f), folder).replace(os.sep, "/")
                  for d, _, fs in os.walk(folder) for f in fs)


def test_rows_pages_names_and_deleted_rows_are_read(tmp_path):
    titles = ["Track %03d" % i for i in range(200)] + ["Déjà vu", "夜に駆ける"]
    make_stick(tmp_path, titles, ["Zed"] * 201 + ["Beyoncé"], deleted=(3,))
    tracks = partial_stick.read_tracks(partial_stick.database(str(tmp_path)))
    assert [t["title"] for t in tracks] == titles[:3] + titles[4:]
    assert tracks[-1]["artist"] == "Beyoncé" and tracks[0]["artist"] == "Zed" and tracks[0]["album"] == "Album"
    assert tracks[0]["artwork"] == "/PIONEER/Artwork/00001/a0.jpg"
    assert tracks[-1]["audio"] == "/Contents/Beyoncé/夜に駆ける.mp3"


def test_copy_takes_the_database_and_the_first_tracks_of_each_order(tmp_path):
    stick, dest = tmp_path / "stick", tmp_path / "copy"
    titles = ["m%02d" % i for i in range(40)]
    titles[30] = "Álpha"                       # first by title only when accents are ignored
    titles[31] = "0 intro"                     # first by title, last with letters first
    artists = ["Mid"] * 40
    artists[33] = "Aaa"                        # first by artist
    make_stick(stick, titles, artists)
    before = files_of(stick)
    got = partial_stick.copy(str(stick), str(dest), rows=1)
    assert files_of(stick) == before
    assert got["tracks"] == 40 and 4 <= got["copied"] < 40
    copied = files_of(dest)
    for title, artist in (("Álpha", "Mid"), ("0 intro", "Mid"), (titles[33], "Aaa"), ("m00", "Mid")):
        assert "Contents/%s/%s.mp3" % (artist, title) in copied
    assert "PIONEER/rekordbox/export.pdb" in copied and "PIONEER/MYSETTING.DAT" in copied
    n = got["copied"]
    for end in (".DAT", ".EXT", "_m.jpg"):
        assert sum(f.endswith(end) and "MYSETTING" not in f for f in copied) == n


def test_the_budget_holds_and_a_track_too_large_is_passed_over(tmp_path):
    stick = tmp_path / "stick"
    make_stick(stick, ["a", "b", "c", "d", "e"], size=1000)
    database = os.path.getsize(partial_stick.database(str(stick))) + 3
    got = partial_stick.copy(str(stick), str(tmp_path / "copy"), 5, budget=database + 2 * 1004)
    assert got["copied"] == 2
    assert sum(os.path.getsize(os.path.join(str(tmp_path / "copy"), f))
               for f in files_of(tmp_path / "copy")) <= database + 2 * 1004
    with pytest.raises(ValueError, match="alone"):
        partial_stick.copy(str(stick), str(tmp_path / "c2"), 1, budget=100)


def test_a_very_large_database(tmp_path):
    stick = tmp_path / "stick"
    make_stick(stick, ["x"], size=1)
    rows = [track_row(i + 1, "Title %05d" % (20000 - i), 0, 0, "/Contents/%d.mp3" % i, "", 0) for i in range(12000)]
    write_pdb(partial_stick.database(str(stick)), {TRACKS: rows})
    for i in (0, 1, 11996, 11997, 11998, 11999):
        os.makedirs(str(stick / "Contents"), exist_ok=True)
        (stick / "Contents" / ("%d.mp3" % i)).write_bytes(b"a")
    got = partial_stick.copy(str(stick), str(tmp_path / "copy"), 1)
    assert got == {"tracks": 12000, "copied": 6}


def test_names_match_whatever_their_case_and_unicode_form(tmp_path):
    (tmp_path / "CONTENTS").mkdir()
    (tmp_path / "CONTENTS" / "Cafe\u0301.mp3").write_bytes(b"a")     # decomposed, as HFS+ keeps it
    assert os.path.isfile(partial_stick.find(str(tmp_path), "/Contents/Caf\u00e9.mp3"))
    assert partial_stick.find(str(tmp_path), "/Contents/no.mp3") is None
    assert partial_stick.find(str(tmp_path), "/../etc") is None


def test_no_database_or_not_one(tmp_path):
    with pytest.raises(ValueError, match="no PIONEER"):
        partial_stick.copy(str(tmp_path), str(tmp_path / "copy"), 1)
    (tmp_path / "PIONEER" / "rekordbox").mkdir(parents=True)
    (tmp_path / "PIONEER" / "rekordbox" / "export.pdb").write_bytes(b"nonsense" * 100)
    with pytest.raises(ValueError, match="not a rekordbox database"):
        partial_stick.copy(str(tmp_path), str(tmp_path / "copy"), 1)


def test_larger_than(tmp_path):
    (tmp_path / "a").write_bytes(b"x" * 100)
    assert partial_stick.larger_than(str(tmp_path), 99) and not partial_stick.larger_than(str(tmp_path), 100)
