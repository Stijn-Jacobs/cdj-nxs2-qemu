# SPDX-License-Identifier: GPL-2.0-or-later
"""stick_check.py on made-up sticks: audio files with only the headers it
reads, and a rekordbox database written by test_partial_stick's helpers."""
import json
import os
import struct

import pytest

from scripts.run import club_check, stick_check
from helpers import path, run_script
from launcher import partial_stick
from test_partial_stick import TRACKS, files_of, text, track_row, write_pdb


def wav(rate=44100, bits=16, first=b""):
    body = first + b"fmt " + struct.pack("<IHHIIHH", 16, 1, 2, rate, rate * bits // 4, bits // 4, bits) + b"data\0\0\0\0"
    return b"RIFF" + struct.pack("<I", len(body) + 4) + b"WAVE" + body


def aiff(rate=44100, bits=16):
    shift = 63 - rate.bit_length() + 1
    comm = struct.pack(">HIHHQ", 2, 0, bits, 16383 + 63 - shift, rate << shift)
    return b"FORM" + struct.pack(">I", 30) + b"AIFFCOMM" + struct.pack(">I", 18) + comm


def flac(rate=44100, bits=16):
    return b"fLaC\0\0\0\x22" + bytes(10) + (rate << 44 | 1 << 41 | (bits - 1) << 36).to_bytes(8, "big") + bytes(16)


def box(kind, body):
    return struct.pack(">I", len(body) + 8) + kind + body


def mp4(codec, rate=44100, bits=16, before=b""):
    cookie = b""
    if codec == b"alac":
        cookie = box(b"alac", bytes(4) + struct.pack(">IBBBBBBHIII", 4096, 0, bits, 40, 10, 14, 2, 255, 0, 0, rate))
    body = box(b"stsd", struct.pack(">II", 0, 1) + box(codec, bytes(28) + cookie))
    for kind in (b"stbl", b"minf", b"mdia", b"trak", b"moov"):
        body = box(kind, body)
    return box(b"ftyp", b"M4A \0\0\0\0") + before + body


@pytest.mark.parametrize("name, data, want", [
    ("a.wav", wav(96000, 24), ("wav", 96000, 24)),
    ("a.WAV", wav(48000, 32, first=b"LIST\x03\0\0\0abc\0"), ("wav", 48000, 32)),
    ("a.aif", aiff(88200, 24), ("aiff", 88200, 24)),
    ("a.flac", flac(96000, 24), ("flac", 96000, 24)),
    ("a.m4a", mp4(b"alac", 96000, 24), ("alac", 96000, 24)),
    ("a.m4a", mp4(b"mp4a", before=box(b"mdat", bytes(99))), ("aac", None, None)),
    ("a.mp3", b"ID3", ("mp3", None, None)),
    # A file that is not what its name says is left alone.
    ("a.wav", b"fLaC" + bytes(40), ("wav", None, None)),
    ("a.wav", wav()[:20], ("wav", None, None)),
    ("a.m4a", b"\0\0\0\x03ftyp", (None, None, None)),
    ("a.flac", b"", ("flac", None, None)),
    ("a.txt", b"x", (None, None, None)),
])
def test_what_an_audio_file_is(tmp_path, name, data, want):
    (tmp_path / name).write_bytes(data)
    assert stick_check.read_format(str(tmp_path / name)) == want


def make_stick(root, tracks, playlists=(), libraries=("export.pdb",)):
    """tracks: {file name: data, or None for a file that is not there}, their
    ids counted from 1; playlists: (id, parent, name, track ids or None for a
    folder)."""
    (root / "Contents").mkdir(parents=True)
    (root / "PIONEER" / "rekordbox").mkdir(parents=True)
    rows = []
    for i, (name, data) in enumerate(tracks.items(), start=1):
        rows.append(track_row(i, os.path.splitext(name)[0], 0, 0, "/Contents/" + name, "", 0))
        if data is not None:
            (root / "Contents" / name).write_bytes(data)
    tree = [struct.pack("<5I", parent, 0, 0, i, ids is None) + text(name) for i, parent, name, ids in playlists]
    entries = [struct.pack("<3I", n, t, i) for i, _, _, ids in playlists for n, t in enumerate(ids or (), start=1)]
    # Out of order, as an edited playlist's rows are.
    write_pdb(str(root / "PIONEER" / "rekordbox" / "export.pdb"),
              {TRACKS: rows, partial_stick.PLAYLISTS: tree, partial_stick.PLAYLIST_ENTRIES: entries[::-1]})
    for name in ("export.pdb", "exportLibrary.db"):
        file = root / "PIONEER" / "rekordbox" / name
        if name not in libraries:
            file.unlink(missing_ok=True)
        elif not file.exists():
            file.write_bytes(b"sealed")
    return str(root)


def check(stick, *decks, **kw):
    return stick_check.check(club_check.load_rig(players=list(decks)), stick_check.read_stick(stick), **kw)


def codes(findings):
    return [f["code"] for f in findings]


def test_playlists_are_read_in_order_with_their_folders(tmp_path):
    stick = make_stick(tmp_path / "s", {"a.mp3": b"x", "b.mp3": b"x"},
                       [(1, 0, "Clubs", None), (2, 1, "Friday", [2, 1, 2]), (3, 0, "Vrijdag é", [])])
    assert partial_stick.read_playlists(partial_stick.database(stick)) == [
        {"name": "Clubs / Friday", "tracks": [2, 1, 2]}, {"name": "Vrijdag é", "tracks": []}]


def test_formats_are_judged_per_player_and_name_their_playlists(tmp_path):
    stick = make_stick(tmp_path / "s", {"one.flac": flac(), "two.wav": wav(96000, 24), "three.mp3": b"x",
                                        "four.m4a": mp4(b"alac")},
                       [(1, 0, "Friday", [1, 3, 2]), (2, 0, "Warm-up", [3])])
    old, nxs2, xz = check(stick, "900nxs", "nxs2", "xz")["players"]
    assert not nxs2["findings"]
    assert {f["text"]: f["tracks"] for f in old["findings"]} == {
        "1 track: FLAC, which this player does not play": ["one"],
        "1 track: Apple Lossless, which this player does not play": ["four"],
        "1 track: WAV at 96 kHz; this player plays it up to 48 kHz": ["two"]}
    assert old["findings"][0]["playlists"] == ["Friday (1 of 3)"]
    assert {t for f in xz["findings"] for t in f["tracks"]} == {"two", "four"}


def test_bits_are_judged_only_where_the_manual_gives_them(tmp_path):
    stick = make_stick(tmp_path / "s", {"float.wav": wav(44100, 32)})
    nxs2, mk2 = check(stick, "nxs2", "1000mk2")["players"]
    assert nxs2["level"] == "fail" and "32 bits" in nxs2["findings"][0]["text"]
    assert not mk2["findings"]


def test_files_that_are_missing_or_empty_and_tracks_a_playlist_lost(tmp_path):
    stick = make_stick(tmp_path / "s", {"here.mp3": b"x", "gone.mp3": None, "empty.mp3": b""}, [(1, 0, "Set", [1, 2, 9])])
    result = check(stick, "nxs2")
    assert codes(result["findings"]) == ["missing", "empty", "playlist_lost"]
    assert result["findings"][0]["tracks"] == ["gone"] and "1 track " in result["findings"][2]["text"]
    assert result["players"][0]["level"] == "ok" and stick_check.exit_code(result) == 1


@pytest.mark.parametrize("libraries, new, old", [
    (("export.pdb",), ["no_onelibrary"], []),
    (("exportLibrary.db",), [], ["no_device_library"]),
    (("export.pdb", "exportLibrary.db"), ["onelibrary_unread"], []),
])
def test_which_library_each_player_reads(tmp_path, libraries, new, old):
    result = check(make_stick(tmp_path / "s", {"a.mp3": b"x"}, libraries=libraries), "3000x", "nxs2")
    assert [codes(p["findings"]) for p in result["players"]] == [new, old]
    assert result["tracks"] == 1


def test_a_database_that_cannot_be_read_leaves_the_files(tmp_path):
    stick = make_stick(tmp_path / "s", {"a.flac": flac(), "._a.flac": b"mac"})
    with open(partial_stick.database(stick), "wb") as f:
        f.write(b"nonsense" * 100)
    result = check(stick, "2000nxs")
    assert codes(result["findings"]) == ["unreadable"] and result["tracks"] == 1
    assert result["players"][0]["findings"][0]["tracks"] == ["a.flac"]


def test_an_unlisted_player_is_not_known_rather_than_fine(tmp_path):
    result = check(make_stick(tmp_path / "s", {"a.flac": flac()}), "cdj400")
    assert codes(result["players"][0]["findings"]) == ["no_formats"] and stick_check.exit_code(result) == 3


def test_exfat_is_said_as_the_club_check_says_it(tmp_path):
    result = check(make_stick(tmp_path / "s", {"a.mp3": b"x"}), "nxs2", "3000", filesystem="exfat")
    assert [codes(p["findings"]) for p in result["players"]] == [["exfat"], []]


def test_the_stick_is_left_as_it_was(tmp_path):
    stick = make_stick(tmp_path / "s", {"a.flac": flac(), "b.mp3": None}, [(1, 0, "Set", [1])])

    def state():
        return [(f, os.stat(os.path.join(stick, f)).st_mtime_ns, open(os.path.join(stick, f), "rb").read())
                for f in files_of(stick)]
    before = state()
    p = run_script("scripts/run/stick_check.py", stick, "900nxs")
    assert p.returncode == 1 and "FLAC, which this player does not play" in p.stdout
    assert state() == before


def test_cli(tmp_path):
    stick = make_stick(tmp_path / "s", {"%d.flac" % i: flac() for i in range(8)})
    p = run_script("scripts/run/stick_check.py", stick, "2000nxs")
    assert "and 3 more" in p.stdout
    assert "and 3 more" not in run_script("scripts/run/stick_check.py", stick, "2000nxs", "--all").stdout
    p = run_script("scripts/run/stick_check.py", stick, "--rig", "nxs2-pair", "--json")
    assert p.returncode == 0 and len(json.loads(p.stdout)["players"]) == 1
    (tmp_path / "no").mkdir()
    for args in ((stick,), (stick, "nxs2", "--rig", "nxs2-pair"), (stick, "nosuchdeck"), (tmp_path / "no", "nxs2"),
                 (tmp_path / "stick.img", "nxs2")):
        assert run_script("scripts/run/stick_check.py", *args).returncode == 2


@pytest.mark.parametrize("model", [m for m in sorted(os.listdir(path("players")))
                                   if os.path.isfile(path("players", m, "media.json"))])
def test_media_rules_are_well_formed(model):
    rules = stick_check.media(model)
    assert set(rules) <= {"exfat", "library", "bits", "formats"}
    assert rules["library"] in ("device", "onelibrary") if "library" in rules else True
    assert {"mp3", "aac", "wav", "aiff"} <= set(rules["formats"]) <= set(stick_check.NAMES)
    assert set(rules["formats"].values()) <= {48000, 96000}
