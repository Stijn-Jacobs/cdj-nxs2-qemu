# SPDX-License-Identifier: GPL-2.0-or-later
"""club_check.py: rig profiles, and the plain-language report it makes from
probe reports. No firmware and no emulator: the reports are fixtures shaped
like probe.py's report.json."""
import copy
import json
import os
from types import SimpleNamespace

import pytest

from scripts.run import club_check
from helpers import path, run_script
from launcher import units

FIX = path("tests", "scripts", "fixtures", "club_check")


def fix(name):
    return os.path.join(FIX, name)


# the start of a disk image
DISK = b"\0" * 510 + b"\x55\xaa"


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
        assert os.path.isfile(units.profile(p["model"]))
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
    ok, why, m = club_check.probe_status("xdjrx2")
    assert ok and m.title == "XDJ-RX2" and not club_check.reads_fields("xdjrx2")
    ok, why, _ = club_check.probe_status("djs1000")      # a sampler, which loads no tracks
    assert not ok and "plays samples" in why
    ok, why, _ = club_check.probe_status("cdj800mk2")       # the probe cannot tell when it has loaded
    assert not ok and "loaded a track" in why


def test_player_without_field_map_says_what_is_not_read():
    rig = club_check.load_rig(players=["xdjrx2"])
    report = dict(club_check.read_reports([fix("intact")])["cdj2000nxs2"], model="xdjrx2")
    p = club_check.check(rig, {"xdjrx2": report})["players"][0]
    assert p["status"] == "checked" and "not read" in p["notes"][0]


def test_player_with_a_partial_field_map_names_the_fields_it_lacks():
    rig = club_check.load_rig(players=["cdj900", "xdj700"])
    report = club_check.read_reports([fix("intact")])["cdj2000nxs2"]
    cdj900, xdj700 = club_check.check(rig, {m: dict(report, model=m) for m in ("cdj900", "xdj700")})["players"]
    assert [n.split(":")[0] for n in cdj900["notes"]] == ["the key is not read on this player",
                                                          "the BPM is not read on this player"]
    assert xdj700["notes"] == []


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
    rig = club_check.load_rig(players=["cdj2000nxs2:1.86:2", "cdj800mk2:1.0:2"])
    result = club_check.check(rig, club_check.read_reports([fix("intact")]))
    nxs2, nxs = result["players"]
    assert nxs2["status"] == "checked" and "firmware 1.86" in nxs2["notes"][0]
    assert nxs["status"] == "pending" and nxs["tracks"] == []
    assert "cannot be checked yet" in nxs["notes"][0]
    assert (result["checked"], result["pending"]) == (1, 1)
    # A pending player does not make the stick fail.
    assert club_check.exit_code(result) == 0
    text = club_check.text_report(result)
    assert "CDJ-800MK2 x2, firmware 1.0: cannot be checked yet" in text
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
    result = club_check.check(club_check.load_rig(players=["cdj800mk2", "djs1000"]), {})
    assert result["checked"] == 0 and club_check.exit_code(result) == 4


# --- the command line --------------------------------------------------------

def test_cli_reports_json():
    r = run_script("scripts/run/club_check.py", "--reports", fix("no-analysis"), "nxs2", "cdj800mk2", "--json")
    assert r.returncode == 1, r.stderr
    out = json.loads(r.stdout)
    assert [p["status"] for p in out["players"]] == ["checked", "pending"]
    assert out["stick"] == "C:/sticks/my-usb.img"


def test_cli_dry_run_probes_each_checkable_model_once(tmp_path):
    stick = tmp_path / "stick.img"
    stick.write_bytes(DISK)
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


def test_a_listed_mixer_changes_no_players_short_name():
    models = [club_check._models().load(m) for m in club_check._models().list_models()]
    mixers = [m for m in models if m.is_mixer and m.listed]
    assert mixers
    for m in models:
        ends = [m.id[len(brand):] for brand in ("cdj", "xdj") if m.id.startswith(brand)]
        if m.listed and ends and not m.is_mixer:
            assert club_check.resolve_model(ends[0]) == m.id


def test_deck_name_unknown_or_ambiguous():
    with pytest.raises(club_check.RigError, match="no deck"):
        club_check.resolve_model("cdj9999")
    with pytest.raises(club_check.RigError, match="could be"):
        club_check.resolve_model("nxs")


def test_blue_only_player_is_not_warned_for_blue():
    s = {"wave_present": True, "wave_detail": "blue", "wave_overview": "blue", "wave_overview_fills": False}
    assert [f["level"] for f in club_check.wave_findings(s, "cdj2000nxs")] == ["ok"]
    assert [f["level"] for f in club_check.wave_findings(s, "cdj2000nxs2")] == ["warn"]


@pytest.mark.parametrize("model, detail", [("opusquad", "blue"), ("xdjaz", "colour"), ("xdjrx3", None)])
def test_either_colour_is_right_where_it_is_a_setting(model, detail):
    s = {"wave_present": True, "wave_detail": detail, "wave_overview": "blue", "wave_overview_fills": False}
    (f,) = club_check.wave_findings(s, model)
    assert f["level"] == "ok" and "setting of this player" in f["text"]
    # ... and a missing one is still named
    (f,) = club_check.wave_findings(dict(s, wave_overview="none"), model)
    assert f["code"] == "wave_none_overview"


def test_a_text_display_is_not_warned_for_a_missing_waveform():
    s = {"wave_present": False, "wave_detail": None, "wave_overview": None}
    assert [f["level"] for f in club_check.wave_findings(s, "cdj350")] == ["info"]
    assert [f["code"] for f in club_check.wave_findings(s, "cdj850")] == ["no_wave"]


def test_overview_drawn_while_playing_means_no_readable_analysis():
    s = {"wave_present": True, "wave_detail": "none", "wave_overview": "blue", "wave_overview_fills": True}
    (f,) = club_check.wave_findings(s, "cdj2000nxs")
    assert f["level"] == "warn" and "only as the track plays" in f["text"]
    # a player without a zoomed waveform, whose overview had only begun to fill
    s = {"wave_present": False, "wave_overview": "none", "wave_overview_fills": True}
    assert [f["code"] for f in club_check.wave_findings(s, "cdj850")] == ["wave_own"]


def test_one_overview_and_one_colour():
    s = {"wave_present": True, "wave_detail": None, "wave_overview": "blue", "wave_overview_fills": False}
    (f,) = club_check.wave_findings(s, "cdj850")
    assert f["level"] == "ok" and "one-colour display" in f["text"]
    (f,) = club_check.wave_findings(s, "cdj2000")
    assert f["level"] == "ok" and "blue waveforms only" in f["text"]


def test_analysis_without_the_zoomed_waveform_on_a_blue_player():
    s = {"wave_present": True, "wave_detail": "none", "wave_overview": "blue", "wave_overview_fills": False,
         "bpm": {"shown": True, "first_frame": [8, 6]}}
    assert [f["code"] for f in club_check.wave_findings(s, "xdj700")] == ["wave_none_detail"]
    # The deck may have waited on the track's cues: not called its own analysis.
    (f,) = club_check.text_field_findings(s)
    assert f["code"] == "bpm_late" and "analyses" not in f["text"]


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


# --- against a reference stick -----------------------------------------------

def report_of(name):
    return club_check.read_reports([fix(name)])["cdj2000nxs2"]


def with_tracks(report, *summaries):
    """The report with these per-track summaries, numbered from 1."""
    return dict(report, tracks=[{"track": i + 1, "summary": s, "runs": []} for i, s in enumerate(summaries)])


def titled(summary, sig):
    s = copy.deepcopy(summary)
    s["title"]["sig"] = sig
    return s


def compared(report, reference, model="cdj2000nxs2"):
    rig = club_check.load_rig(players=[model])
    result = club_check.check(rig, {model: report}, reference={model: reference})
    return result, result["players"][0]


def test_same_stick_against_itself_shows_no_difference():
    result, p = compared(report_of("intact"), report_of("intact"))
    assert codes(p["tracks"][0]) == ["plays", "wave_colour"]
    assert club_check.exit_code(result) == 0


def test_stick_without_colour_analysis_against_one_with_it():
    result, p = compared(report_of("no-analysis"), report_of("intact"))
    t = p["tracks"][0]
    # The stick's own BPM runs disagree: the stick's check says so, the
    # comparison does not count it as a difference.
    assert codes(t) == ["plays", "wave_blue", "bpm_late", "differs_wave_detail", "differs_wave_overview"]
    assert [f["level"] for f in t["findings"][3:]] == ["warn", "warn"]
    text = club_check.text_report(result)
    assert "the zoomed waveform is drawn in colour from the reference stick, in blue from yours" in text
    assert "Compared with: C:/sticks/my-usb.img" in text


def test_a_stick_that_shows_more_than_the_reference_is_a_note():
    _, p = compared(report_of("intact"), report_of("no-analysis"))
    fs = {f["code"]: f for f in p["tracks"][0]["findings"]}
    assert fs["differs_wave_detail"]["level"] == "info"
    # the reference's own runs disagreed on the BPM: not compared
    assert fs["reference_disagree"]["level"] == "unsure" and "BPM" in fs["reference_disagree"]["text"]


def test_missing_key_and_other_bpm_are_named_with_their_pictures():
    ref = report_of("intact")
    s = copy.deepcopy(ref["summary"])
    s["key"]["shown"] = False
    s["bpm"]["sig"] = "000000000000"
    _, p = compared(dict(ref, summary=s), ref)
    fs = {f["code"]: f for f in p["tracks"][0]["findings"]}
    assert fs["differs_key"]["level"] == "warn"
    assert fs["differs_key"]["text"] == "the key is shown with the reference stick but not with yours"
    assert fs["differs_bpm"]["text"].startswith("the BPM reads differently from the reference stick's")
    assert os.path.join(fix("intact"), "crops/x.png") in fs["differs_bpm"]["text"]


def test_a_track_that_does_not_load_is_compared_on_loading_only():
    ref = report_of("intact")
    s = dict(ref["summary"], loaded=False, played=False, wave_detail=None, wave_overview=None)
    _, p = compared(dict(ref, summary=s), ref)
    assert [c for c in codes(p["tracks"][0]) if c.startswith("differs")] == ["differs_loaded"]
    (f,) = [f for f in p["tracks"][0]["findings"] if f["code"] == "differs_loaded"]
    assert f["text"] == "loads on the reference stick but not on yours" and f["level"] == "warn"


def test_tracks_are_paired_by_title_when_the_sticks_sort_differently():
    base = report_of("intact")["summary"]
    blue = dict(base, wave_detail="blue", wave_overview="blue")
    ref = with_tracks(report_of("intact"), titled(base, "aaa"), titled(base, "bbb"), titled(base, "ccc"))
    mine = with_tracks(report_of("intact"), titled(base, "bbb"), titled(blue, "aaa"), titled(base, "ddd"))
    _, p = compared(mine, ref)
    t1, t2, t3 = p["tracks"]
    assert codes(t1) == ["plays", "wave_colour", "other_row"] and "track 2 of the reference" in t1["findings"][2]["text"]
    assert "other_row" in codes(t2) and "differs_wave_detail" in codes(t2)
    assert codes(t3)[-1] == "not_on_reference"


def test_rows_with_the_same_title_pair_row_for_row():
    # the three-tracks fixture draws one title on every row
    _, p = compared(report_of("three-tracks"), report_of("three-tracks"))
    assert not any(c.startswith(("differs", "other_row")) for t in p["tracks"] for c in codes(t))


def test_player_without_title_compares_row_for_row_and_says_so():
    rig = club_check.load_rig(players=["xdjrx2"])
    plain = {k: v for k, v in report_of("intact")["summary"].items() if k not in ("title", "key", "bpm")}
    mine = dict(report_of("intact"), model="xdjrx2", summary=dict(plain, played=False))
    ref = dict(report_of("intact"), model="xdjrx2", summary=plain)
    p = club_check.check(rig, {"xdjrx2": mine}, reference={"xdjrx2": ref})["players"][0]
    assert any("row for row" in n for n in p["notes"])
    assert "differs_played" in codes(p["tracks"][0])


def test_scrolling_title_is_compared_with_the_same_row():
    mine, ref = titled(report_of("intact")["summary"], None), titled(report_of("intact")["summary"], "cafe")
    _, p = compared(with_tracks(report_of("intact"), mine), with_tracks(report_of("intact"), ref))
    assert codes(p["tracks"][0]) == ["plays", "wave_colour"]
    assert any("scrolls" in n for n in p["notes"])


def test_no_reference_report_for_a_player_is_named():
    p = club_check.check(club_check.load_rig(players=["nxs2"]), {"cdj2000nxs2": report_of("intact")},
                         reference={})["players"][0]
    assert any("no report of the reference stick" in n for n in p["notes"])


def test_cli_against_reference_reports():
    r = run_script("scripts/run/club_check.py", "--reports", fix("no-analysis"), "--against-reports", fix("intact"),
                   "nxs2", "--json")
    assert r.returncode == 1, r.stderr
    out = json.loads(r.stdout)
    assert out["reference"] == "C:/sticks/my-usb.img"
    assert "differs_wave_detail" in codes(out["players"][0]["tracks"][0])


def test_cli_dry_run_against_probes_both_sticks_into_their_own_folders(tmp_path):
    for name in ("mine.img", "rekordbox.img"):
        (tmp_path / name).write_bytes(DISK)
    out = tmp_path / "out"
    r = run_script("scripts/run/club_check.py", str(tmp_path / "mine.img"), "nxs2",
                   "--against", str(tmp_path / "rekordbox.img"), "--dry-run", "--out", str(out))
    assert r.returncode == 0, r.stderr
    mine, ref = r.stdout.strip().splitlines()
    assert "mine.img" in mine and os.path.join(str(out), "stick", "cdj2000nxs2") in mine
    assert "rekordbox.img" in ref and os.path.join(str(out), "reference", "cdj2000nxs2") in ref
    both = run_script("scripts/run/club_check.py", str(tmp_path / "mine.img"), "nxs2", "--against",
                      str(tmp_path / "rekordbox.img"), "--against-reports", fix("intact"))
    assert both.returncode == 2
    missing = run_script("scripts/run/club_check.py", str(tmp_path / "mine.img"), "nxs2", "--against",
                         str(tmp_path / "no-such.img"), "--dry-run")
    assert missing.returncode == 2


# --- runs that measured nothing ----------------------------------------------

def unloaded(**run):
    """A report whose runs never got a track up."""
    r = report_of("intact")
    s = dict(r["summary"], loaded=False, played=None, wave_present=None, errors=[])
    return dict(r, summary=s, runs=[dict({"frames": 0, "screen_up": True}, **run)] * 2)


def test_load_steps_that_missed_are_no_answer_not_a_failure():
    result, p = compared_alone(unloaded(load_error="pixel 290,750 still not 2a7faa"))
    (f,) = p["tracks"][0]["findings"]
    assert f["code"] == "not_loaded" and f["level"] == "unsure" and "290,750" in f["text"]
    assert club_check.exit_code(result) == 3


def test_a_rig_deck_filmed_with_no_track_is_no_answer():
    r = report_of("intact")
    s = dict(r["summary"], played=False, errors=[])
    runs = [{"frames": 20, "screen_up": True, "verdict": "NOWAVE", "title_bar_loaded": False}] * 2
    _, p = compared_alone(dict(r, summary=s, runs=runs))
    assert codes(p["tracks"][0]) == ["not_loaded"]
    # a title on the screen: the track came up and did not play
    runs = [dict(x, verdict="STATIC", title_bar_loaded=True) for x in runs]
    _, p = compared_alone(dict(r, summary=s, runs=runs))
    assert codes(p["tracks"][0]) == ["no_play"]


def compared_alone(report):
    result = club_check.check(club_check.load_rig(players=["nxs2"]), {"cdj2000nxs2": report})
    return result, result["players"][0]


def test_a_track_without_an_answer_is_not_compared():
    _, p = compared(report_of("intact"), unloaded())
    assert codes(p["tracks"][0])[-1] == "reference_unanswered"
    assert p["level"] == "unsure"
    _, p = compared(unloaded(), report_of("intact"))
    assert codes(p["tracks"][0]) == ["not_loaded"]


def test_a_missing_reference_report_is_not_a_pass():
    result = club_check.check(club_check.load_rig(players=["nxs2"]), {"cdj2000nxs2": report_of("intact")},
                              reference={})
    assert club_check.exit_code(result) == 3


def test_linux_players_load_the_first_track_and_say_how_they_are_driven():
    assert club_check.first_track_only("xdjaz") and club_check.tracks_for("cdj3000", "1-4") == "1"
    p = club_check.check(club_check.load_rig(players=["cdj3000"]),
                         {"cdj3000": dict(report_of("intact"), model="cdj3000")})["players"][0]
    assert any("test stick" in n for n in p["notes"])


def test_stick_problems_are_said_in_words(tmp_path, monkeypatch):
    assert "no stick" in club_check.stick_problem(str(tmp_path / "nothing"))
    (tmp_path / "folder").mkdir()
    assert "is empty" in club_check.stick_problem(str(tmp_path / "folder"))
    (tmp_path / "folder" / "song.mp3").write_bytes(b"x")
    assert "no rekordbox export" in club_check.stick_problem(str(tmp_path / "folder"))
    (tmp_path / "folder" / "Pioneer" / "rekordbox").mkdir(parents=True)
    assert club_check.stick_problem(str(tmp_path / "folder")) is None
    from launcher import partial_stick
    monkeypatch.setattr(partial_stick, "larger_than", lambda folder: True)
    assert "export.pdb" in club_check.stick_problem(str(tmp_path / "folder"))
    (tmp_path / "folder" / "Pioneer" / "rekordbox" / "export.pdb").write_bytes(b"x")
    assert club_check.stick_problem(str(tmp_path / "folder")) is None
    for name, data, words in (("empty.img", b"", "empty file"), ("song.img", b"ID3" * 400, "not a disk image"),
                              ("ok.img", DISK, None)):
        (tmp_path / name).write_bytes(data)
        got = club_check.stick_problem(str(tmp_path / name))
        assert got is None if words is None else words in got


def test_cli_refuses_a_bad_reference_stick_or_report_folder(tmp_path):
    stick = tmp_path / "mine.img"
    stick.write_bytes(DISK)
    (tmp_path / "empty.img").write_bytes(b"")
    r = run_script("scripts/run/club_check.py", str(stick), "nxs2", "--against", str(tmp_path / "empty.img"))
    assert r.returncode == 2 and "empty file" in r.stderr
    r = run_script("scripts/run/club_check.py", "--reports", fix("intact"), "--against-reports",
                   str(tmp_path / "none"), "nxs2")
    assert r.returncode == 2 and "no probe report" in r.stderr


# --- a partly copied stick and the stick's filesystem ------------------------

def test_a_failure_on_a_partly_copied_stick_is_not_copied_not_a_fail():
    r = dict(report_of("refused"), partial={"tracks": 900, "copied": 8})
    result, p = compared_alone(r)
    assert [f["code"] for f in p["tracks"][0]["findings"]] == ["not_copied", "not_copied"]
    assert all(f["level"] == "unsure" for f in p["tracks"][0]["findings"])
    assert club_check.exit_code(result) == 3
    text = club_check.text_report(result)
    assert "not copied?" in text and "FAIL" not in text
    assert "a part of it was checked (its database and 8 of its 900 tracks)" in text
    # nor does it count against the stick in a comparison
    _, p = compared(r, report_of("intact"))
    assert not any(c.startswith("differs") for c in codes(p["tracks"][0]))


def test_a_partly_copied_stick_that_plays_plays():
    result, p = compared_alone(dict(report_of("intact"), partial={"tracks": 900, "copied": 8}))
    assert p["level"] == "ok" and club_check.exit_code(result) == 0


@pytest.mark.parametrize("oem, at, want", [(b"EXFAT   ", 0, "exfat"), (b"NTFS    ", 63, "ntfs"),
                                           (b"MSDOS5.0", 63, None)])
def test_a_disk_images_filesystem(tmp_path, oem, at, want):
    disk = bytearray(512 * 64)
    disk[510:512] = disk[512 * at + 510:512 * at + 512] = b"\x55\xaa"
    if at:
        disk[446 + 4] = 0x07
        disk[446 + 8:446 + 12] = at.to_bytes(4, "little")
    disk[512 * at + 3:512 * at + 11] = oem
    img = tmp_path / "stick.img"
    img.write_bytes(bytes(disk))
    assert club_check.stick_filesystem(str(img)) == want


def test_a_folder_that_is_no_drive_has_no_filesystem(tmp_path):
    assert club_check.stick_filesystem(str(tmp_path)) is None


def test_exfat_is_a_warning_on_players_that_do_not_read_it():
    assert club_check.reads_exfat("cdj3000") and not club_check.reads_exfat("cdj2000nxs2")
    rig = club_check.load_rig(players=["nxs2", "3000"])
    reports = {"cdj2000nxs2": report_of("intact"), "cdj3000": dict(report_of("intact"), model="cdj3000")}
    result = club_check.check(rig, reports, filesystem="exfat")
    nxs2, cdj3000 = result["players"]
    assert nxs2["level"] == "warn" and not cdj3000["stick_findings"]
    assert "formatted exFAT" in club_check.text_report(result)
    assert club_check.exit_code(result) == 1


def test_one_image_is_built_for_all_players_and_removed(tmp_path, monkeypatch):
    from launcher import probe
    built, asked = [], []

    def build(stick, out, rows=1):
        built.append(rows)
        img = os.path.join(out, "stick.img")
        open(img, "wb").close()
        return img
    monkeypatch.setattr(probe, "stick_image", build)
    monkeypatch.setattr(club_check, "subprocess",
                        SimpleNamespace(run=lambda argv, **kw: asked.append(argv), DEVNULL=None))
    club_check.run_probes(club_check.load_rig(players=["nxs2", "2000nxs"]), str(tmp_path), str(tmp_path / "out"),
                          1, 1, tracks="2-4")
    assert built == [4] and len(asked) == 2
    assert not (tmp_path / "out" / "stick.img").exists()
