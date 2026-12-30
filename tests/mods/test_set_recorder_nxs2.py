# SPDX-License-Identifier: GPL-2.0-or-later
"""mods/set_recorder/recorder/deck_log.py and lay.py: a deck's own set log as a set
folder, and the logs of linked decks on one clock."""
import json
import struct
import types

import pytest

import recset

from recorder import deck_log, lay, players

LOG = players.load("cdj2000nxs2")["log"]

BEGAN = 0xFFFFFE00          # the player's clock goes round during the log
FULL = LOG["full_speed"]


def tick(ms):
    return BEGAN + ms & 0xFFFFFFFF


def head(player=2):
    return b"\0CDJSET1" + b"CDJ-2000NXS2".ljust(16, b"\0") + struct.pack("<II", player, tick(0))


def state(ms, position, speed=FULL, code=3, flags=0, pitch=FULL, loop=(0, 0), link=0):
    return struct.pack("<BBBBIiIIIII", 1, code, flags, link, tick(ms), position, speed, 12800, pitch, *loop)


def load(ms, number, path=""):
    out = struct.pack("<BBBBIII", 2, 2, 3, 1, tick(ms), number, 200).ljust(32, b"\0")
    for n in range(0, len(path), 14):
        piece = path[n:n + 14]
        out += (struct.pack("<BBBB", 3, 0, n // 14, len(piece)) + piece.encode("utf-16-le")).ljust(32, b"\0")
    return out


def end(ms):
    return struct.pack("<BBBBI", 4, 0, 0, 0, tick(ms)).ljust(32, b"\0")


def lines(data):
    found = deck_log.Deck(deck_log.rows(data), LOG,
                          lambda path, number, seconds, source: {"file": path or number, "duration": seconds})
    return [(round(x["t"], 3), x["event"], x["value"]) for x in found.lines]


def named(data, *events):
    return [x for x in lines(data) if x[1] in events]


def test_a_track_loaded_played_and_stopped():
    data = (head() + load(100, 7, "B:/Contents/A longer name.mp3") + state(200, 0, 0, 5) + state(1000, 0)
            + state(1100, 100) + state(1200, 200, 0, 5) + end(1500))
    assert lines(data)[0] == (0, "set", {"version": 1, "clock": "deck", "player": "CDJ-2000NXS2"})
    assert named(data, "load", "play", "stop", "jump") == [
        (0.1, "load", {"file": "B:/Contents/A longer name.mp3", "duration": 200}), (1.0, "play", 0.0),
        (1.2, "stop", 0.2)]


def test_a_jump_a_loop_and_a_cue_say_where_from_and_why():
    data = (head() + state(0, 1000) + state(100, 5000) + state(200, 5100, code=4, loop=(4600, 5100))
            + state(210, 4610, code=4, loop=(4600, 5100)) + state(300, 1000, code=7) + end(400))
    assert [x[2]["why"] for x in named(data, "jump")] == ["?", "loop", "cue"]
    assert named(data, "jump")[0][2] == {"from": 1.1, "to": 5.0, "why": "?"}
    assert [x[2] for x in named(data, "loop")] == [{"in": 4.6, "out": 5.1}, None]


def test_a_fast_scratch_is_no_jump_in_a_log_that_tells_of_moves_at_once():
    scratch = state(0, 1000) + state(10, 1060) + state(20, 1000) + state(30, 1300) + end(100)
    old, new = head(), bytearray(head())
    new[25] = 5
    assert [x[2]["to"] for x in named(old + scratch, "jump")] == [1.06, 1.0, 1.3]
    assert [x[2]["to"] for x in named(bytes(new) + scratch, "jump")] == [1.3]


def test_a_deck_the_brake_runs_down_plays_until_it_stands():
    """It says paused from the press on. One that stops at once says so with the set tempo as its speed."""
    brake = b"".join(state(1000 + 100 * n, 1000 + 95 * n - 5 * n * n, FULL * (9 - n) // 10, 5) for n in range(10))
    data = head() + state(0, 0) + brake + state(2100, 1450, 0, 5) + state(3000, 1450, FULL, 5) + end(3100)
    assert named(data, "play", "stop", "jump") == [(0.0, "play", 0.0), (1.9, "stop", 1.45)]
    data = head() + state(0, 0) + state(1000, 1000, FULL, 5) + state(1100, 1000, FULL, 5) + end(1200)
    assert named(data, "play", "stop", "jump") == [(0.0, "play", 0.0), (1.0, "stop", 1.0)]


def test_the_speed_between_two_records_is_no_jump():
    fast = FULL * 108 // 100
    data = head() + state(0, 0, fast, pitch=fast) + state(1000, 1080, fast, pitch=fast, flags=1) + end(1100)
    assert not named(data, "jump")
    assert named(data, "rate", "keylock") == [(0, "rate", 1.08), (0, "keylock", False), (1.0, "keylock", True)]


def test_on_air_is_told_when_a_mixer_ever_said_it():
    data = head() + b"".join(state(100 * n, 100 * n, link=link) for n, link in enumerate((0x84, 0xCC, 0xCC, 0xC4)))
    assert named(data, "on_air") == [(0.0, "on_air", False), (0.1, "on_air", True), (0.3, "on_air", False)]
    assert not named(head() + state(0, 0, link=0xF4) + state(100, 100, link=0xE4), "on_air")


def test_a_log_that_was_cut_off_stops_the_track_at_its_last_record():
    data = head() + state(0, 0) + state(500, 500) + b"\1\3\0"
    assert lines(data)[-1] == (0.5, "stop", 0.5)


def test_reverse_play_goes_back():
    data = head() + state(0, 9000, flags=2) + state(1000, 8000, flags=2) + end(1500)
    assert not named(data, "jump")
    assert lines(data)[-1] == (1.5, "stop", 7.5)


def test_what_the_others_sent_is_kept_apart_from_the_deck_s_own_lines():
    heard = (struct.pack("<BBBBI", 5, 3, 1, 2, tick(50)).ljust(32, b"\0")
             + struct.pack("<BBBBIIII", 5, 3, 2, 3, tick(60), 417, 0x10303, 99).ljust(32, b"\0")
             + struct.pack("<BBBBIIII", 5, 4, 2, 0, tick(70), 0xFFFFFFFF, 0, 0).ljust(32, b"\0"))
    data = head() + state(0, 0) + heard + end(100)
    assert lines(data) == lines(head() + state(0, 0) + end(100))
    assert [(x["t"], x["value"]) for x in deck_log.Deck(deck_log.rows(data), LOG, None).heard] == [
        (0.05, {"player": 3, "what": "beat", "beat": 2}),
        (0.06, {"player": 3, "what": "status", "playing": True, "track": 99, "beat_number": 417}),
        (0.07, {"player": 4, "what": "status", "playing": False, "track": 0})]


def test_two_players_logs_are_laid_together_by_the_beats_they_heard():
    beats = [[n % 4 + 1, 0.05 + n * 0.5] for n in range(400)]
    value = {"file": "a", "duration": 200, "beats": beats}
    sent = head(1) + load(0, 7, "B:/a") + b"".join(state(1000 + 100 * n, 100 * n) for n in range(300)) + end(31000)
    late = 7300             # player 2 was started this much later
    rows, told = head(2) + load(0, 7, "B:/a"), 0
    for n in range(20, 60):
        at = 1000 + 50 + 500 * n - late + n % 3     # up to 2 ms on the way
        rows += struct.pack("<BBBBI", 5, 1, 1, n % 4 + 1, tick(at)).ljust(32, b"\0")
        rows += struct.pack("<BBBBIIII", 5, 1, 2, 3, tick(at + 37 * n % 200), n + 1, 0x10302, 7).ljust(32, b"\0")
    decks = [deck_log.Deck(deck_log.rows(data), LOG, lambda *_: value) for data in (sent, rows + end(30000))]
    seconds, spread, count = lay.heard_late(*decks)
    assert abs(seconds + late / 1000 - 0.001) < 0.0011 and spread <= 0.001 and count == 40
    assert lay.lay_together(decks) == []
    assert decks[1].lines[1]["event"] == "load" and abs(decks[1].lines[1]["t"] - late / 1000) < 0.003


def others(player, sent, arrived, rows, first=0, trip=4, lost=0):
    """Records of a linked player as they stand in the log of another."""
    return (struct.pack("<BBBBIIIIII", 7, player, len(rows) // 32, bool(lost), arrived & 0xFFFFFFFF, sent & 0xFFFFFFFF,
                        trip, first, 77, lost).ljust(32, b"\0") + rows)


AHEAD = 0x12345             # how far the linked player's clock is before this one's


def linked(ms, record):
    """One of the records above, of a player whose clock is AHEAD."""
    at = 28 if record[0] == 0 else 4
    return record[:at] + struct.pack("<I", tick(ms) + AHEAD & 0xFFFFFFFF) + record[at + 4:]


def read(tmp_path, data, **named):
    log = tmp_path / "stick" / "CDJ-SET" / "0001.SET"
    log.parent.mkdir(parents=True)
    log.write_bytes(data)
    recset.convert([str(log)], str(tmp_path / "set"), named)
    return [json.loads(line) for line in (tmp_path / "set" / "set.jsonl").read_text("utf-8").splitlines()]


def test_one_log_has_the_records_of_a_linked_player_on_its_own_clock(tmp_path):
    first = (linked(1000, head(3)) + load(0, 7, "B:/a.mp3").replace(struct.pack("<I", tick(0)),
                                                                     struct.pack("<I", tick(1000) + AHEAD & 0xFFFFFFFF))
             + linked(1000, state(0, 5000)))
    again = linked(2000, head(3)) + linked(2000, load(0, 7)) + linked(2000, state(0, 6000))
    data = (head(1) + state(0, 0) + others(3, tick(1010) + AHEAD, tick(1012), first)
            + others(3, tick(2010) + AHEAD, tick(2052), again, 4, trip=80)
            + state(100, 100)
            + others(3, tick(2510) + AHEAD, tick(2512), linked(2500, state(0, 6500, 0, 5)), 7) + end(3000))
    rows = [x for x in read(tmp_path, data) if x["deck"] == 3]
    assert [(x["event"], x["value"]) for x in rows if x["event"] in ("play", "stop", "jump")] == [
        ("play", 5.0), ("stop", 6.5)]
    assert len([x for x in rows if x["event"] == "load"]) == 1
    assert [x["t"] for x in rows if x["event"] in ("load", "play", "stop")] == [1.0, 1.0, 2.5]


def test_what_a_linked_player_lost_is_said(tmp_path, capsys):
    rows = linked(0, head(3)) + linked(1000, state(0, 0))
    data = (head(1) + state(0, 0) + others(3, tick(1010) + AHEAD, tick(1012), rows)
            + others(3, tick(9010) + AHEAD, tick(9012), linked(9000, state(0, 8000)), 300, lost=298) + end(9500))
    read(tmp_path, data)
    assert "player 3: records are missing between 1.0 and 9.0 s" in capsys.readouterr().out


def test_a_linked_player_no_log_has_anything_of_is_named(tmp_path, capsys):
    heard = b"".join(struct.pack("<BBBBI", 5, player, 1, 1, tick(50)).ljust(32, b"\0") for player in (3, 4, 33))
    rows = linked(0, head(3)) + linked(10, state(0, 0))
    read(tmp_path, head(1) + state(0, 0) + heard + others(3, tick(30) + AHEAD, tick(32), rows) + end(100))
    said = capsys.readouterr().out
    assert "player 4 was linked" in said and "player 3 was" not in said and "player 33" not in said


def test_a_track_of_a_linked_player_needs_that_player_s_stick(tmp_path, capsys):
    rows = linked(0, head(3)) + linked(10, load(0, 7)) + linked(20, state(0, 0))
    said = read(tmp_path, head(1) + state(0, 0) + others(3, tick(30) + AHEAD, tick(32), rows) + end(100))
    assert next(x for x in said if x["event"] == "load")["value"]["file"] == "track 7 of player 2"
    assert "--stick 2:" in capsys.readouterr().out
    with pytest.raises(ValueError, match="sticks are"):
        recset.convert([str(tmp_path / "stick" / "CDJ-SET" / "0001.SET")], str(tmp_path / "b"), {"2:disc": "E:"})


def test_a_log_thrown_away_on_the_player_is_passed_over(tmp_path, capsys):
    folder = tmp_path / "stick" / "CDJ-SET"
    folder.mkdir(parents=True)
    (folder / "0001.SET").write_bytes(head() + state(0, 0) + end(100))
    (folder / "0002.SET").write_bytes(head() + state(0, 0) + b"\4\6" + end(100)[2:])
    assert recset.take(str(tmp_path / "stick"), "", str(tmp_path / "to")).endswith("0001.SET")
    assert "0002.SET was thrown away" in capsys.readouterr().out
    (folder / "0001.SET").unlink()
    with pytest.raises(ValueError, match="thrown away"):
        recset.take(str(tmp_path / "stick"), "", str(tmp_path / "to2"))


def test_a_player_that_heard_nothing_keeps_its_own_clock():
    decks = [deck_log.Deck(deck_log.rows(head(n) + state(0, 0) + end(100)), LOG, None) for n in (1, 2)]
    assert lay.lay_together(decks) == decks[1:]


def test_the_set_folder_and_a_file_that_is_none(tmp_path):
    log = tmp_path / "stick" / "CDJ-SET" / "0001.SET"
    log.parent.mkdir(parents=True)
    log.write_bytes(head(3) + load(0, 7, "B:/gone.mp3") + state(10, 0) + end(100))
    recset.convert([str(log)], str(tmp_path / "set"))
    rows = [json.loads(line) for line in (tmp_path / "set" / "set.jsonl").read_text("utf-8").splitlines()]
    assert rows[1]["value"]["file"] == "B:/gone.mp3" and {row["deck"] for row in rows} == {0, 3}
    with pytest.raises(ValueError):
        deck_log.rows(b"RIFF" + bytes(60))


def test_a_player_of_the_same_kind_needs_only_its_record_file(tmp_path, monkeypatch):
    """Another name in the log, another drive letter, another speed at 100 %, other states."""
    other = types.SimpleNamespace(id="other", title="OTHER")
    log = {"reader": "deck_log", "folder": "/A/SETS", "sticks": {"usb": "D:"}, "full_speed": 1000,
           "states": {"playing": [9], "looping": 8, "cue": []}}
    known = recset.kinds()
    monkeypatch.setattr(recset, "kinds", lambda: known + [(other, {"log": log}, deck_log)])
    path = tmp_path / "A" / "SETS" / "0001.SET"
    path.parent.mkdir(parents=True)
    path.write_bytes(head(1).replace(b"CDJ-2000NXS2", b"OTHER".ljust(12, b"\0"))
                     + state(0, 0, 1000, 9, pitch=1000) + state(500, 500, 0, 3, pitch=1000) + end(900))
    recset.convert([str(path)], str(tmp_path / "set"))
    rows = [json.loads(line) for line in (tmp_path / "set" / "set.jsonl").read_text("utf-8").splitlines()]
    assert rows[0]["value"]["player"] == "OTHER"
    assert [(row["event"], row["value"]) for row in rows if row["event"] in ("rate", "play", "stop")] == [
        ("rate", 1.0), ("play", 0.0), ("stop", 0.5)]
    assert deck_log.sticks(other, {"log": log}, str(path)) == {"usb": ("D:", str(tmp_path))}


def test_a_log_of_a_player_nobody_knows_is_refused(tmp_path):
    log = tmp_path / "0001.SET"
    log.write_bytes(head().replace(b"CDJ-2000NXS2", b"CDJ-9999".ljust(12, b"\0")) + end(1))
    with pytest.raises(ValueError, match="CDJ-9999"):
        recset.kind_of([str(log)])
