# SPDX-License-Identifier: GPL-2.0-or-later
"""club_check.py: rig profiles, and the plain-language report it makes from
probe reports. No firmware and no emulator: the reports are fixtures shaped
like probe.py's report.json."""
import json
import os

import pytest

import club_check
from helpers import path, run_script

FIX = path("tests", "scripts", "fixtures", "club_check")


def fix(name):
    return os.path.join(FIX, name)


def codes(track):
    return [f["code"] for f in track["findings"]]


def judged(report_name, rig="nxs2-pair"):
    result = club_check.check(club_check.load_rig(rig), club_check.read_reports([fix(report_name)]))
    return result, result["players"][0]


# --- rig profiles ------------------------------------------------------------

@pytest.mark.parametrize("name", club_check.list_rigs())
def test_canned_rig_is_valid_and_honest_about_what_it_can_check(name):
    with open(os.path.join(club_check.RIGS_DIR, name + ".json"), encoding="utf-8") as f:
        raw = json.load(f)
    rig = club_check.load_rig(name)
    assert rig["name"] and rig["players"]
    for declared, p in zip(raw["players"], rig["players"]):
        assert os.path.isfile(path("models", p["model"] + ".conf"))
        assert p["count"] >= 1 and p["firmware"]
        # The profile's "checkable" must say what the checker decides.
        assert declared["checkable"] == p["probe"], (name, p["model"], p["pending_reason"])


def test_canned_rigs_exist_and_every_player_the_probe_drives_is_checkable():
    assert len(club_check.list_rigs()) >= 3
    for n in club_check.list_rigs():
        for p in club_check.load_rig(n)["players"]:
            assert p["probe"] == probe_can(p["model"]), (n, p["model"])


def probe_can(model_id):
    from launcher import model as cdj_model, probe
    return probe.can_probe(cdj_model.load(model_id))[0]


def test_probe_status_follows_the_probe_not_the_field_map():
    assert club_check.probe_status("cdj2000nxs2")[0] is True and club_check.reads_fields("cdj2000nxs2")
    assert club_check.probe_status("cdj2000nxs")[0] is True
    # a deck the probe drives with no field map is checked, for loading, playing and the clock
    ok, why, m = club_check.probe_status("cdj900")
    assert ok and m.title == "CDJ-900" and not club_check.reads_fields("cdj900")
    ok, why, _ = club_check.probe_status("xdjrx")        # a Linux VM with no saved start to load a track with
    assert not ok and "saved start" in why
    ok, why, _ = club_check.probe_status("cdj400")       # the probe cannot tell when it has loaded
    assert not ok and "loaded a track" in why


def test_player_without_field_map_says_what_is_not_read():
    rig = club_check.load_rig(players=["cdj900"])
    report = dict(club_check.read_reports([fix("intact")])["cdj2000nxs2"], model="cdj900")
    p = club_check.check(rig, {"cdj900": report})["players"][0]
    assert p["status"] == "checked" and "not read" in p["notes"][0]


def test_unknown_model_and_bad_count_are_refused(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"name": "x", "players": [{"model": "cdj9999"}]}))
    with pytest.raises(club_check.RigError, match="cdj9999"):
        club_check.load_rig(str(bad))
    bad.write_text(json.dumps({"name": "x", "players": [{"model": "cdj2000nxs2", "count": 0}]}))
    with pytest.raises(club_check.RigError, match="count"):
        club_check.load_rig(str(bad))
    bad.write_text(json.dumps({"name": "x", "players": []}))
    with pytest.raises(club_check.RigError, match="no players"):
        club_check.load_rig(str(bad))
    with pytest.raises(club_check.RigError, match="no rig"):
        club_check.load_rig("no-such-rig")


def test_player_specs_make_a_rig():
    rig = club_check.load_rig(players=["cdj2000nxs2:1.87:2", "cdj2000nxs:1.44", "cdj3000"])
    assert [(p["model"], p["firmware"], p["count"]) for p in rig["players"]] == [
        ("cdj2000nxs2", "1.87", 2), ("cdj2000nxs", "1.44", 1), ("cdj3000", "3.64", 1)]
    with pytest.raises(club_check.RigError):
        club_check.parse_player("cdj2000nxs2:1.87:two")


# --- judging reports ---------------------------------------------------------

def test_intact_stick_plays_fine():
    result, p = judged("intact")
    assert p["status"] == "checked" and p["level"] == "ok"
    assert codes(p["tracks"][0]) == ["plays", "wave_colour"]
    assert club_check.exit_code(result) == 0


def test_stick_without_analysis_plays_blue_and_bpm_late():
    result, p = judged("no-analysis")
    t = p["tracks"][0]
    # The probe's runs disagree on whether the BPM was on the last frame, but
    # neither showed it at load: that is one answer, not a disagreement.
    assert codes(t) == ["plays", "wave_blue", "bpm_late"]
    assert p["level"] == "warn" and club_check.exit_code(result) == 1
    text = club_check.text_report(result)
    assert "waveform drawn in blue, not colour: the stick has no colour analysis for this player" in text
    assert "BPM not shown until the player analyses the track itself" in text


def test_disagreeing_runs_say_check_again_and_nothing_else():
    result, p = judged("disagree")
    (f,) = p["tracks"][0]["findings"]
    assert f["code"] == "runs_disagree" and "played" in f["text"] and "check again" in f["text"]
    assert p["level"] == "unsure" and club_check.exit_code(result) == 3


def test_no_frames_is_not_a_refusal():
    _, p = judged("no-frames")
    assert codes(p["tracks"][0]) == ["no_picture"]
    assert p["level"] == "unsure"


def test_logged_error_is_a_refusal():
    result, p = judged("refused")
    assert codes(p["tracks"][0]) == ["no_load", "player_error"]
    assert "E-8305" in p["tracks"][0]["findings"][1]["text"]
    assert p["level"] == "fail" and club_check.exit_code(result) == 1


def test_per_track_reports_are_read_per_track():
    _, p = judged("three-tracks")
    assert [t["track"] for t in p["tracks"]] == [1, 2, 3]
    assert [t["level"] for t in p["tracks"]] == ["ok", "warn", "fail"]
    assert codes(p["tracks"][1]) == ["plays", "wave_blue", "bpm_late"]
    assert codes(p["tracks"][2]) == ["no_play"]
    assert p["level"] == "fail"


@pytest.mark.parametrize("ff,shown,want", [
    ([0, 0], True, "at_load"), ([None, 4], "disagree", "late"), ([None, None], False, "never"),
    ([0, None], "disagree", "disagree"), ([0, 0], False, "gone"), ([], True, None)])
def test_field_timing(ff, shown, want):
    assert club_check.field_timing({"first_frame": ff, "shown": shown}) == want


def test_mixed_rig_reports_pending_players_and_firmware_mismatch():
    rig = club_check.load_rig(players=["cdj2000nxs2:1.86:2", "cdj400:1.0:2"])
    result = club_check.check(rig, club_check.read_reports([fix("intact")]))
    nxs2, nxs = result["players"]
    assert nxs2["status"] == "checked" and "firmware 1.86" in nxs2["notes"][0]
    assert nxs["status"] == "pending" and nxs["tracks"] == []
    assert "cannot be checked yet" in nxs["notes"][0]
    assert (result["checked"], result["pending"]) == (1, 1)
    # A pending player does not make the stick fail.
    assert club_check.exit_code(result) == 0
    text = club_check.text_report(result)
    assert "CDJ-400 x2, firmware 1.0: cannot be checked yet" in text
    assert "1 of 2 players checked; 1 cannot be checked yet." in text


def test_checkable_player_without_a_report(tmp_path):
    result = club_check.check(club_check.load_rig("nxs2-pair"), club_check.read_reports([str(tmp_path)]))
    assert result["players"][0]["status"] == "no_report"
    assert club_check.exit_code(result) == 3


def test_newer_report_of_one_player_wins(tmp_path):
    for name, t in (("intact", 1000), ("no-analysis", 2000)):
        d = tmp_path / name
        d.mkdir()
        dst = d / "report.json"
        dst.write_text(open(os.path.join(fix(name), "report.json")).read())
        os.utime(dst, (t, t))
    reps = club_check.read_reports([str(tmp_path)])
    assert reps["cdj2000nxs2"]["summary"]["wave_overview"] == "blue"
    assert reps["cdj2000nxs2"]["_replaces"].endswith(os.path.join("intact", "report.json"))
    p = club_check.check(club_check.load_rig("nxs2-pair"), reps)["players"][0]
    assert "two reports" in p["notes"][0]


def test_rig_with_nothing_checkable_is_not_a_pass():
    result = club_check.check(club_check.load_rig(players=["cdj400", "xdjrx"]), {})
    assert result["checked"] == 0 and club_check.exit_code(result) == 4


# --- the command line --------------------------------------------------------

def test_cli_reports_json():
    r = run_script("scripts/run/club_check.py", "--reports", fix("no-analysis"), "nxs2", "cdj400", "--json")
    assert r.returncode == 1, r.stderr
    out = json.loads(r.stdout)
    assert [p["status"] for p in out["players"]] == ["checked", "pending"]
    assert out["stick"] == "C:/sticks/my-usb.img"


def test_cli_dry_run_probes_each_checkable_model_once(tmp_path):
    stick = tmp_path / "stick.img"
    stick.write_bytes(b"\0" * 512)
    r = run_script("scripts/run/club_check.py", str(stick), "nxs2", "CDJ-2000NXS2:1.87", "2000nxs",
                   "--dry-run", "--out", str(tmp_path / "out"))
    assert r.returncode == 0, r.stderr
    lines = r.stdout.strip().splitlines()
    # one probe per distinct player: the two NXS2 entries share one
    assert len(lines) == 2
    assert "cdj2000nxs2" in lines[0] and "--report json" in lines[0]
    assert " cdj2000nxs " in lines[1]
    assert not (tmp_path / "out").exists()


def test_cli_list_and_usage_errors():
    r = run_script("scripts/run/club_check.py", "--list")
    assert r.returncode == 0 and "nxs2-pair" in r.stdout and "cdj400" in r.stdout
    # a stick with no decks, a deck that does not exist, decks and --rig together
    assert run_script("scripts/run/club_check.py", "x.img").returncode == 2
    assert run_script("scripts/run/club_check.py", "x.img", "cdj9999").returncode == 2
    assert run_script("scripts/run/club_check.py", "x.img", "nxs2", "--rig", "nxs2-pair").returncode == 2
    assert run_script("scripts/run/club_check.py", "x.img", "--rig", "no-such-rig").returncode == 2


@pytest.mark.parametrize("typed, model", [
    ("cdj2000nxs2", "cdj2000nxs2"), ("nxs2", "cdj2000nxs2"), ("CDJ-2000NXS2", "cdj2000nxs2"),
    ("2000nxs", "cdj2000nxs"), ("3000", "cdj3000"), ("3000x", "cdj3000x"), ("1000mk2", "xdj1000mk2"),
    ("XDJ-AZ", "xdjaz"),
])
def test_deck_short_names(typed, model):
    assert club_check.resolve_model(typed) == model


def test_deck_name_unknown_or_ambiguous():
    with pytest.raises(club_check.RigError, match="no deck"):
        club_check.resolve_model("cdj9999")
    with pytest.raises(club_check.RigError, match="could be"):
        club_check.resolve_model("nxs")


def test_blue_only_player_is_not_warned_for_blue():
    s = {"wave_present": True, "wave_detail": "blue", "wave_overview": "blue", "wave_overview_fills": False}
    assert [f["level"] for f in club_check.wave_findings(s, "cdj2000nxs")] == ["ok"]
    assert [f["level"] for f in club_check.wave_findings(s, "cdj2000nxs2")] == ["warn"]


def test_overview_drawn_while_playing_means_no_readable_analysis():
    s = {"wave_present": True, "wave_detail": "none", "wave_overview": "blue", "wave_overview_fills": True}
    (f,) = club_check.wave_findings(s, "cdj2000nxs")
    assert f["level"] == "warn" and "only as the track plays" in f["text"]


def test_panel_key_deck_is_asked_for_its_first_track_only():
    # the XDJ-700 loads by panel keys, which open the first track only
    assert club_check.first_track_only("xdj700")
    assert club_check.tracks_for("xdj700", "1-4") == "1"
    assert club_check.tracks_for("cdj2000nxs", "1-4") == "1-4"
    rig = club_check.load_rig(players=["xdj700"])
    rig["players"][0]["tracks_asked"] = "1-4"
    report = dict(club_check.read_reports([fix("intact")])["cdj2000nxs2"], model="xdj700")
    p = club_check.check(rig, {"xdj700": report})["players"][0]
    assert any("first track" in n for n in p["notes"])
