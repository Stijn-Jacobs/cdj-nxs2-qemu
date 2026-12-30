#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Will my USB stick play at the club? Check a stick against a club's players
(the decks you name, or a saved club rig) and say, per player and per track, in plain words, what
each player does with it: loads and plays, which waveform it draws, whether
the BPM is there at load, and which players cannot be checked yet.

Each player is checked by probe.sh (boot the player headless on its own
firmware, load the track, play it and read its screen), once per distinct
model in the rig: two decks of the same player on the same firmware behave
the same, so the count is only reported.

  usage: club_check.py <stick.img | stick folder> <deck> [<deck> ...] [options]
         club_check.py --reports DIR|report.json [--reports ...] <deck> [<deck> ...]
         club_check.py <stick> --rig <saved rig>        club_check.py --list
    <deck>        a player to check: its id (cdj2000nxs2) or a short name
                  (nxs2, 2000nxs, 3000, xdj1000mk2); deck:firmware names the
                  club's firmware version (2000nxs:1.44), which the report
                  compares with the one the emulator runs
    --rig         a saved club rig in club_rigs/ (by name or path) instead
                  of naming the decks
    --reports     read an existing probe report (report.json, or searched for under
                  a folder; repeatable) instead of running the players
    --out DIR     where the probe reports go   --runs N (2)   --frames N (20)
    --tracks T    the rows of the track list to check: 1 (default), 1-4, 1,3
    --against S   check a reference stick S too (one rekordbox wrote, say) and
                  say per track where the stick shows something other than
                  the reference does
    --against-reports DIR|report.json
                  the reference stick's earlier probe reports instead
    --dry-run     print the probe commands a check would run, run nothing
    --json        print the result as JSON instead of the text report
    --list        the saved rigs and every deck name

A rig profile is JSON:
  {"name": "...", "about": "...", "mixer": "DJM-900NXS2" (optional, not checked),
   "players": [{"model": "<id in players/>", "firmware": "1.87", "count": 2,
                "checkable": true}]}
"checkable" states what the profile's author expects; the check itself decides
from the player's profile whether the probe can drive it (see probe_status).

Against a reference stick, the tracks of the two sticks are paired by the
title the player draws (two export tools may sort the same songs into
different rows), or by row on a player whose title is not read. With --out,
the stick's reports go to DIR/stick and the reference's to DIR/reference.

A folder or drive too large to copy whole is checked from a partial copy (its
database and the first tracks, launcher/partial_stick.py); the report says so,
and a failure on it reads as "not copied?" rather than as the stick's fault.

The probe runs on the firmware that player's profile names (MODEL_FW_VERSION):
when the club runs another version the report says so, because the answer
may differ. Firmware is never included with the emulator: every check runs on
update files the user supplies.

Exit status: 0 nothing to look at on the players checked, 1 a problem or a
caveat on one of them, 3 a check gave no clear answer (its runs disagreed, no
track came up, or it could not finish), 4 no player of the rig can be checked yet, 2 a usage
error.
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path[: not sys.flags.safe_path] = [str(Path(__file__).resolve().parents[2])]
from launcher import screen, units
from scripts.run import probe_diff

RIGS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "club_rigs")

# The probe's yes/no answers that its runs must agree on (probe.py AGREE).
AGREE = ("loaded", "played", "wave_present", "time_counted_down")
TEXT_FIELDS = ("title", "key", "bpm")
FIELD_NAMES = {"title": "title", "key": "key", "bpm": "BPM"}
# Finding levels, least to most in need of attention. "unsure" ranks below
# "fail": a check to run again says nothing about the stick, a failure does.
LEVELS = ("ok", "info", "warn", "unsure", "fail")


class RigError(Exception):
    pass


# --- players -----------------------------------------------------------------

def _models():
    from launcher import model as cdj_model
    return cdj_model


def probe_status(model_id):
    """(can the probe check it today, why not in plain words, the player's
    profile or None). launcher/probe.py says which players it can drive, from
    the player's profile, its screen.json and its check.json. A player whose
    screen.json has no "fields" is still checked for loading, playing and the
    clock; see reads_fields. A player can be drivable and still give no answer
    for a particular stick: see no_answer."""
    cdj_model = _models()
    try:
        m = cdj_model.load(model_id)
    except cdj_model.ModelError as e:
        return False, "no such player in this emulator (%s)" % e, None
    from launcher import probe
    ok, why = probe.can_probe(m)
    if not ok:
        return False, why.replace("the probe", "the checker"), m
    return True, "", m


def first_track_only(model_id):
    """True when the player can be made to load the first track of the stick
    only: a Linux player's load steps are touches on the first rows, and a
    deck whose steps are panel keys has no way down the list
    (probe.deck_steps refuses any other row)."""
    from launcher import probe
    m = _models().load(model_id)
    if m.launch == "vm":
        return True
    if m.launch != "deck":
        return False
    try:
        probe.deck_steps(2, m.load_steps)
    except SystemExit:
        return True
    return False


def reads_fields(model_id):
    """True when the player's screen.json maps its text fields and waveform
    parts (screen.json "fields"), so the report can say what is drawn."""
    return model_id in screen.players("fields")


def unread_notes(model_id):
    """What the check cannot read on a player whose fields are mapped, with
    the reason (screen.json "unread")."""
    unread = (screen.load(model_id) or {}).get("unread", {})
    return ["the %s is not read on this player: %s" % (FIELD_NAMES[k], unread[k]) for k in TEXT_FIELDS if k in unread]


# --- rigs --------------------------------------------------------------------

def list_rigs():
    return sorted(f[:-5] for f in os.listdir(RIGS_DIR) if f.endswith(".json"))


def resolve_model(name):
    """A deck name as a person types it -> the model id: the id itself, or
    with cdj/xdj in front ("nxs2", "2000nxs", "3000", "1000mk2"), dashes and
    spaces ignored ("CDJ-2000NXS2"). Raises RigError naming the decks when it
    matches none or more than one."""
    known = sorted(_models().list_models())
    key = "".join(c for c in name.lower() if c.isalnum())
    if key in known:
        return key
    hits = [m for m in known if m in ("cdj" + key, "xdj" + key)]
    if not hits:
        hits = [m for m in known if m.endswith(key)]
    if len(hits) > 1:
        # A mixer reads no stick, and a bring-up player that is not listed does
        # not take a short name.
        hits = [m for m in hits if not _models().load(m).is_mixer] or hits
        hits = [m for m in hits if _models().load(m).listed] or hits
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise RigError("'%s' could be %s: name one" % (name, " or ".join(hits)))
    raise RigError("no deck '%s'; the decks: %s" % (name, " ".join(known)))


def parse_player(spec):
    """'deck[:firmware[:count]]' -> a rig entry."""
    parts = spec.split(":")
    if not parts[0] or len(parts) > 3:
        raise RigError("a deck is name[:firmware], not '%s'" % spec)
    entry = {"model": resolve_model(parts[0].strip()), "count": 1}
    if len(parts) > 1 and parts[1]:
        entry["firmware"] = parts[1]
    if len(parts) > 2:
        try:
            entry["count"] = int(parts[2])
        except ValueError:
            raise RigError("count '%s' in %s is not a number" % (parts[2], spec))
    return entry


def load_rig(name_or_path=None, players=None):
    """A rig profile by club_rigs/ name or path, or one made from --player
    specs; validated, each entry filled in with its player's title, the
    firmware the check runs on, and whether it can be checked."""
    if players:
        rig = {"name": "your decks", "players": [parse_player(p) for p in players]}
    else:
        path = name_or_path
        if not os.path.isfile(path):
            path = os.path.join(RIGS_DIR, name_or_path + ("" if name_or_path.endswith(".json") else ".json"))
        if not os.path.isfile(path):
            raise RigError("no rig '%s'; the profiles: %s" % (name_or_path, ", ".join(list_rigs())))
        with open(path, encoding="utf-8") as f:
            try:
                rig = json.load(f)
            except ValueError as e:
                raise RigError("%s is not JSON: %s" % (path, e))
        rig.setdefault("name", os.path.basename(path)[:-5])
    return validate_rig(rig)


def validate_rig(rig):
    if not isinstance(rig.get("players"), list) or not rig["players"]:
        raise RigError("rig '%s' lists no players" % rig.get("name"))
    cdj_model = _models()
    known = set(cdj_model.list_models())
    out = []
    for i, p in enumerate(rig["players"]):
        if not isinstance(p, dict) or not p.get("model"):
            raise RigError("rig '%s', player %d: no model" % (rig.get("name"), i + 1))
        if p["model"] not in known:
            raise RigError("rig '%s': '%s' is not a player of this emulator; known: %s"
                           % (rig.get("name"), p["model"], " ".join(sorted(known))))
        count = p.get("count", 1)
        if not isinstance(count, int) or count < 1:
            raise RigError("rig '%s', %s: count must be a whole number of at least 1" % (rig.get("name"), p["model"]))
        ok, why, m = probe_status(p["model"])
        entry = dict(p, count=count, title=m.title if m else p["model"],
                     firmware=str(p.get("firmware") or (m.fw_version if m else "")),
                     checked_firmware=m.fw_version if m else None,
                     probe=ok, pending_reason=why, reads=reads_fields(p["model"]),
                     touch_driven=bool(m) and m.launch == "vm")
        out.append(entry)
    return dict(rig, players=out)


def distinct_models(rig):
    """Each model once, in the rig's order; the probe runs once per model."""
    seen = []
    for p in rig["players"]:
        if p["model"] not in seen:
            seen.append(p["model"])
    return seen


# --- reading a probe report --------------------------------------------------

def tracks_of(report):
    """[(track number, summary, runs)]. The probe loads track 1 only today and
    puts its answers in the report's summary; a report that walks the stick
    is expected to carry "tracks": [{"track": n, "summary": {...}, "runs":
    [...]}], one per track, which is read the same way."""
    if isinstance(report.get("tracks"), list):
        return [(t.get("track", i + 1), t.get("summary", {}), t.get("runs", []))
                for i, t in enumerate(report["tracks"])]
    return [(1, report.get("summary", {}), report.get("runs", []))]


def field_timing(field):
    """When a text field showed, over the runs: 'at_load' (from the first
    frame in every run), 'late' (in no run at load, in some later), 'never',
    'disagree' (at load in some runs, not in others), 'gone' (at load but
    not on the last frame) or None when the report has no first_frame."""
    ff = field.get("first_frame")
    if ff is None or ff == []:
        return None
    if not isinstance(ff, list):
        ff = [ff]
    at_load = [x == 0 for x in ff]
    if all(at_load):
        return "at_load" if field.get("shown") is True else "gone"
    if any(at_load):
        return "disagree"
    if all(x is None for x in ff):
        return "never"
    return "late"


def finding(level, code, text):
    return {"level": level, "code": code, "text": text}


def text_field_findings(summary):
    out = []
    for k in TEXT_FIELDS:
        f = summary.get(k)
        if not isinstance(f, dict):
            continue
        name = FIELD_NAMES[k]
        t = field_timing(f)
        if t == "at_load":
            continue
        if t == "disagree" or t == "gone" or (t is None and f.get("shown") == "disagree"):
            out.append(finding("unsure", k + "_disagree", "the runs disagreed on whether the %s is shown, "
                                                          "check again" % name))
        elif t in ("late", "never"):
            if k == "bpm" and t == "late" and summary.get("wave_detail") == "none" != summary.get("wave_overview"):
                # The stick has some analysis, and with no zoomed waveform to go by the
                # wait may be the deck's own, stepping through the track's cues.
                out.append(finding("warn", "bpm_late", "BPM not shown when the track loads (only later)"))
            elif k == "bpm":
                out.append(finding("warn", "bpm_late", "BPM not shown until the player analyses the track itself"))
            else:
                out.append(finding("warn", k + "_" + t, "%s not shown when the track loads" % name.capitalize()
                                   + (" (only later)" if t == "late" else "")))
        elif t is None and f.get("shown") is False:
            out.append(finding("warn", k + "_never", "%s not shown" % name.capitalize()))
    return out


# Players that draw colour waveforms have "colour" in their screen.json, when
# the stick has the analysis for them. The CDJ-2000NXS draws blue only: on a
# stick with colour analysis that the CDJ-2000NXS2 draws in colour, it drew
# blue in every run. A player whose glass has one colour has "lit" there, one
# that draws blue or colour as it is set "colour_setting".


def wave_findings(summary, model_id=None):
    if model_id in screen.players("text"):
        return [finding("info", "wave_none", "this player's display shows no waveform")]
    d, o = summary.get("wave_detail"), summary.get("wave_overview")
    if summary.get("wave_overview_fills") is True and d in (None, "none"):
        return [finding("warn", "wave_own", "the waveform is drawn only as the track plays: the stick has no "
                                            "analysis this player can read for the track")]
    if summary.get("wave_present") is False:
        return [finding("warn", "no_wave", "no waveform drawn")]
    if d is None and o is None:
        return [finding("info", "wave_unread", "a waveform is drawn; its colour could not be read")]
    if "disagree" in (d, o):
        return [finding("unsure", "wave_disagree", "the runs disagreed on the waveform, check again")]
    colours = model_id is None or model_id in screen.players("colour")
    if model_id in screen.players("colour_setting") and "none" not in (d, o):
        return [finding("ok", "wave_drawn", "waveform drawn (blue or colour is a setting of this player)")]
    if not colours and "none" not in (d, o):
        one = "has a one-colour display" if model_id in screen.players("lit") else "draws blue waveforms only"
        return [finding("ok", "wave_blue_only", "waveform drawn (this player %s)" % one)]
    if d == o == "colour":
        return [finding("ok", "wave_colour", "colour waveform")]
    if d == o == "blue":
        return [finding("warn", "wave_blue", "waveform drawn in blue, not colour: the stick has no colour analysis "
                                             "for this player (or its saved player settings ask for blue)")]
    names = {"detail": "the zoomed waveform", "overview": "the overview strip"}
    out = []
    for part, cls in (("detail", d), ("overview", o)):
        if cls == "blue" and colours:
            out.append(finding("warn", "wave_blue_" + part, "%s is drawn in blue, not colour" % names[part]))
        elif cls == "none":
            out.append(finding("warn", "wave_none_" + part, "%s is not drawn" % names[part]))
    return out


def no_answer(summary, runs):
    """(code, words) when the runs measured nothing about the stick, else
    None: no picture from the player, or no track came up on it. The latter is
    not the stick's fault to report: the check's own key presses or touches
    may not have found their way, and a player that logged no error gives no
    way to tell that from a stick it cannot read."""
    if summary.get("errors") or not runs:
        return None
    empty = summary.get("loaded") is False and all(not r.get("frames") for r in runs)
    if empty and not any(r.get("screen_up") for r in runs):
        return "no_picture", "the check could not finish (no picture from the player), check again"
    # A rig deck is filmed whether or not anything loaded: no title and no
    # moving playhead is a player with no track.
    idle = summary.get("played") is False and all(r.get("verdict") == "NOWAVE" or r.get("title_bar_loaded") is False
                                                   for r in runs)
    if not empty and not idle:
        return None
    detail = next((r["load_error"] for r in runs if r.get("load_error")), None)
    return "not_loaded", ("the check could not get a track up on this player, so nothing is known about your "
                          "stick here; a stick the player cannot read looks the same, so try the stick on a "
                          "real one" + (" (detail: %s)" % detail if detail else ""))


def judge_track(summary, runs, model_id=None):
    """The findings for one track: loading and playing first, then the
    waveform, then the text fields, then the player's own error lines."""
    out = []
    errors = summary.get("errors") or []
    unanswered = no_answer(summary, runs)
    if unanswered:
        out.append(finding("unsure", *unanswered))
    elif summary.get("loaded") is False:
        out.append(finding("fail", "no_load", "does not load: the player reported an error" if errors
                                              else "does not load"))
    elif summary.get("agree") is False:
        which = [k for k in AGREE if summary.get(k) == "disagree"]
        out.append(finding("unsure", "runs_disagree", "the runs disagreed (on %s), check again"
                           % ", ".join(w.replace("_", " ") for w in which)))
    elif summary.get("played") is False:
        out.append(finding("fail", "no_play", "loads, but does not play: the playhead did not move"))
    elif summary.get("played") is True:
        out.append(finding("ok", "plays", "loads and plays"))
        out += wave_findings(summary, model_id)
        if summary.get("time_counted_down") is False:
            out.append(finding("info", "clock_still", "the remaining time did not count down"))
        out += text_field_findings(summary)
    for e in errors:
        out.append(finding("fail" if summary.get("loaded") is False else "warn", "player_error",
                           "the player reported: %s" % e))
    return out


def not_copied(findings):
    """The findings of a track on a partly copied stick, where the player may
    have tried a track whose files were left out: what would read as a failure
    or as the player's error is no answer about the stick."""
    out = []
    for f in findings:
        if f["level"] == "fail" or f["code"] == "player_error":
            f = finding("unsure", "not_copied", "%s; not copied? only a part of your stick was, so copy that "
                                                "playlist to a folder of its own and check it" % f["text"])
        out.append(f)
    return out


def unsettled(report, summary, runs):
    """True when the runs of a track say nothing to compare a stick by."""
    return bool(no_answer(summary, runs)) or bool(
        report.get("partial") and (summary.get("errors") or False in (summary.get("loaded"), summary.get("played"))))


def worst(findings):
    return max((f["level"] for f in findings), key=LEVELS.index, default="ok")


# --- against a reference stick -----------------------------------------------

# probe_diff's answers in words. A yes/no answer reads "<words> on the
# reference stick but not on yours"; True is the better answer for each but
# wave_overview_fills, where the player had to draw the overview itself.
YES_NO_WORDS = {"loaded": "loads", "played": "plays", "wave_present": "a waveform is drawn",
                "time_counted_down": "the remaining time counts down",
                "wave_overview_fills": "the overview strip is drawn only as the track plays"}
WORSE_WHEN_TRUE = ("wave_overview_fills",)
WAVE_PARTS = {"wave_detail": "the zoomed waveform", "wave_overview": "the overview strip"}
# A waveform's classes, worst first, and how each reads.
WAVE_RANK = (None, "none", "blue", "colour")
WAVE_WORDS = {None: "not read", "none": "not drawn", "blue": "in blue", "colour": "in colour"}


def title_sig(summary):
    """The title's picture signature when it is shown and the runs agree on
    it, else None."""
    t = summary.get("title")
    if isinstance(t, dict) and t.get("shown") is True and t.get("sig") not in (None, "disagree"):
        return t["sig"]
    return None


def pair_tracks(tracks, ref_tracks):
    """Each checked track with the reference stick's track of the same song:
    [(number, summary, reference number or None)]. The same title picture
    is the same song, the same row first when two rows draw it; on a player
    whose title is not read, the same row."""
    ref_titles = [(n, title_sig(s)) for n, s, _ in ref_tracks]
    rows = {n for n, _ in ref_titles}
    out = []
    for n, s, _ in tracks:
        sig = title_sig(s)
        if sig and any(t for _, t in ref_titles):
            same = [m for m, t in ref_titles if t == sig]
            out.append((n, s, n if n in same else (same[0] if same else None)))
        else:
            out.append((n, s, n if n in rows else None))
    return out


def picture(report, crop):
    if not crop or os.path.isabs(crop) or not report.get("_path"):
        return crop
    return os.path.join(os.path.dirname(report["_path"]), crop)


def compare_track(summary, ref, report, ref_report):
    """Findings for where one track shows something other than the same
    track of the reference stick does: 'warn' where the reference shows more,
    'info' where the stick does. Answers the reference's own runs disagreed
    on are not compared, and say so."""
    differ, unsure = probe_diff.diff_summary(ref, summary)
    out = []
    # A track that does not load (or play) from one stick shows nothing else
    # to compare.
    for gate in ("loaded", "played"):
        if any(d[0] == gate for d in differ):
            differ = [d for d in differ if d[0] == gate]
            break
    for what, x, y in differ:
        if what in YES_NO_WORDS:
            better = x is not (what in WORSE_WHEN_TRUE)
            words = YES_NO_WORDS[what]
            out.append(finding("warn" if better else "info", "differs_" + what,
                               "%s on the reference stick but not on yours" % words if x is True
                               else "%s on yours but not on the reference stick" % words))
        elif what in WAVE_PARTS:
            worse = WAVE_RANK.index(y) < WAVE_RANK.index(x)
            out.append(finding("warn" if worse else "info", "differs_" + what,
                               "%s is drawn %s from the reference stick, %s from yours"
                               % (WAVE_PARTS[what], WAVE_WORDS[x], WAVE_WORDS[y])))
        elif what.endswith(" shown"):
            k = what.split()[0]
            name = "the " + FIELD_NAMES[k]
            out.append(finding("warn" if x else "info", "differs_" + k,
                               "%s is shown with the reference stick but not with yours" % name if x
                               else "%s is shown with yours but not with the reference stick" % name))
        else:
            k = what.split()[0]
            out.append(finding("warn", "differs_" + k,
                               "the %s reads differently from the reference stick's: compare the pictures %s and %s"
                               % (FIELD_NAMES[k], picture(ref_report, x), picture(report, y))))
    for k in unsure:
        theirs = ref.get(k)
        if theirs == "disagree" or (isinstance(theirs, dict) and theirs.get("shown") == "disagree"):
            name = FIELD_NAMES.get(k) or YES_NO_WORDS.get(k) or WAVE_PARTS.get(k)
            out.append(finding("unsure", "reference_disagree", "the reference stick's runs disagreed on %s, "
                                                               "so it is not compared: check that stick again" % name))
    return out


def compare_tracks(report, ref_report):
    """{track number: comparison findings} for each checked track."""
    ref_tracks = tracks_of(ref_report)
    ref_summary = {n: s for n, s, _ in ref_tracks}
    unanswered = {n for n, s, runs in ref_tracks if unsettled(ref_report, s, runs)}
    tracks = tracks_of(report)
    mine_unanswered = {n for n, s, runs in tracks if unsettled(report, s, runs)}
    out = {}
    for n, s, rn in pair_tracks(tracks, ref_tracks):
        if n in mine_unanswered:
            out[n] = []
            continue
        if rn in unanswered:
            out[n] = [finding("unsure", "reference_unanswered", "the check got no answer for this track from "
                                                                "the reference stick, so it is not compared")]
            continue
        if rn is None:
            out[n] = [finding("info", "not_on_reference", "this song is not among the reference stick's tracks "
                                                          "checked, so it is not compared")]
            continue
        fs = [] if rn == n else [finding("info", "other_row", "compared with track %d of the reference stick, "
                                                               "the same song" % rn)]
        out[n] = fs + compare_track(s, ref_summary[rn], report, ref_report)
    return out


def judge_player(entry, report, reference=None, filesystem=None):
    """One rig entry's result: its tracks and their findings, or why it was
    not checked. reference: {model: report} of a reference stick to compare
    with, or None; filesystem: stick_filesystem's answer for the stick."""
    p = {k: entry[k] for k in ("model", "title", "count", "firmware", "checked_firmware")}
    p["notes"] = []
    if not entry["probe"]:
        p.update(status="pending", level="pending", tracks=[],
                 notes=["this player cannot be checked yet: %s" % entry["pending_reason"]])
        return p
    if report is None:
        p.update(status="no_report", level="unsure", tracks=[], notes=["no report for this player: run the check"])
        return p
    if entry["firmware"] != entry["checked_firmware"]:
        p["notes"].append("the club's players run firmware %s; this check ran %s, the version the emulator runs "
                          "for this player, so the result may differ" % (entry["firmware"], entry["checked_firmware"]))
    if not entry["reads"]:
        p["notes"].append("this player's screen is read for loading, playing and the clock only: the waveform's "
                          "colour and the title, key and BPM are not read, so the check cannot say what is drawn")
    p["notes"] += unread_notes(entry["model"])
    if entry["touch_driven"]:
        p["notes"].append("the check finds its way through this player's menus with touches made for the "
                          "emulator's own test stick: on other music they may miss, and the answer is then "
                          "'no clear answer', not a fault of your stick")
    if len(tracks_of(report)) == 1 and entry.get("tracks_asked", "1") != "1" and first_track_only(entry["model"]):
        p["notes"].append("only the first track of the stick can be loaded on this player: the other rows "
                          "were not checked")
    if report.get("_replaces"):
        p["notes"].append("two reports of this player were given: read the newer, %s" % report.get("_path"))
    compared = {}
    not_compared = False
    if reference is not None:
        ref_report = reference.get(entry["model"])
        if ref_report is None:
            p["notes"].append("no report of the reference stick for this player, so it is not compared")
            not_compared = True
        else:
            compared = compare_tracks(report, ref_report)
            if not entry["reads"]:
                p["notes"].append("the title is not read on this player, so the reference stick's tracks are "
                                  "compared row for row: make sure both sticks list the songs in the same order")
            elif any((s.get("title") or {}).get("shown") and not title_sig(s) for _, s, _ in tracks_of(report)):
                p["notes"].append("a title too long for this player's screen scrolls and cannot be matched: such a "
                                  "track is compared with the same row of the reference stick")
    tracks = []
    for n, summary, runs in tracks_of(report):
        fs = judge_track(summary, runs, entry["model"])
        if report.get("partial"):
            fs = not_copied(fs)
        fs += compared.get(n, [])
        title = summary.get("title") if isinstance(summary.get("title"), dict) else {}
        tracks.append({"track": n, "level": worst(fs), "findings": fs,
                       "title_picture": title.get("crop"), "runs": summary.get("runs")})
    of_stick = filesystem_findings(filesystem, entry["model"])
    level = worst(of_stick + [f for t in tracks for f in t["findings"]])
    if not_compared:
        level = max(level, "unsure", key=LEVELS.index)
    p.update(status="checked", tracks=tracks, level=level, stick_findings=of_stick, report=report.get("_path"))
    return p


def stick_of(reports, stick=None):
    sticks = sorted({r.get("stick") for r in reports.values() if r.get("stick")})
    return stick or (sticks[0] if len(sticks) == 1 else sticks or None)


def check(rig, reports, stick=None, reference=None, reference_stick=None, filesystem=None):
    """The whole result: the rig, the stick, and one judged entry per player;
    compared with a reference stick's reports when reference is given."""
    players = [judge_player(e, reports.get(e["model"]), reference, filesystem) for e in rig["players"]]
    return {"rig": rig.get("name"), "about": rig.get("about"), "mixer": rig.get("mixer"),
            "stick": stick_of(reports, stick),
            "reference": None if reference is None else stick_of(reference, reference_stick),
            "partial": next((r["partial"] for r in reports.values() if r.get("partial")), None),
            "players": players,
            "checked": sum(p["status"] == "checked" for p in players),
            "pending": sum(p["status"] == "pending" for p in players)}


def exit_code(result):
    if not result["checked"] and result["pending"] == len(result["players"]):
        return 4
    levels = {p["level"] for p in result["players"]}
    if "fail" in levels or "warn" in levels:
        return 1
    if "unsure" in levels:
        return 3
    return 0


# --- the sticks --------------------------------------------------------------

def stick_problem(path):
    """Why a stick cannot be checked, in plain words, or None. A folder needs
    the rekordbox export the check loads its tracks from, and one too large to
    copy whole the database that names them; a file has to start as a disk
    image does."""
    if not os.path.exists(path):
        return "no stick image or folder at %s" % path
    try:
        if os.path.isdir(path):
            if not os.listdir(path):
                return "the folder %s is empty" % path
            if not _has_export(path):
                return ("the folder %s has no rekordbox export (PIONEER/rekordbox): export to it first, or give "
                        "a stick image" % path)
            from launcher import partial_stick
            if partial_stick.larger_than(path) and not partial_stick.database(path):
                return ("%s is too large to copy whole and has no PIONEER/rekordbox/export.pdb to pick tracks "
                        "by: export to it with rekordbox first" % path)
            return None
        with open(path, "rb") as f:
            start = f.read(512)
    except OSError as e:
        return "cannot read %s: %s" % (path, e.strerror or e)
    if not start:
        return "%s is an empty file" % path
    # A FAT or partitioned disk ends its first sector with 55 AA.
    if start[510:512] != b"\x55\xaa":
        return "%s is not a disk image: give a stick image or the folder of the stick" % path
    return None


def _has_export(folder):
    """True when the folder holds PIONEER/rekordbox, in any case (FAT)."""
    for part in ("pioneer", "rekordbox"):
        names = [n for n in os.listdir(folder) if n.lower() == part]
        if not names:
            return False
        folder = os.path.join(folder, names[0])
    return os.path.isdir(folder)


def stick_filesystem(path):
    """"exfat" or "ntfs" when the stick (a disk image, or the drive it is in)
    is formatted so, else None: not every player reads those, and the check
    cannot see it, since it boots its own FAT copy of a drive. A folder that
    is not a drive's root says nothing about the stick."""
    try:
        if os.path.isfile(path):
            return _image_filesystem(path)
        return _known_filesystem(_drive_filesystem(os.path.abspath(path)))
    except (OSError, ValueError):
        return None


def _known_filesystem(name):
    name = (name or "").lower()
    return "exfat" if name == "exfat" else "ntfs" if name in ("ntfs", "ntfs3") else None


def _image_filesystem(path):
    """From the boot sector, of the whole image or of its partitions."""
    with open(path, "rb") as f:
        first = f.read(512)
        sectors = [first]
        for i in range(4):
            entry = first[446 + 16 * i:462 + 16 * i]
            if len(entry) == 16 and entry[4]:
                f.seek(int.from_bytes(entry[8:12], "little") * 512)
                sectors.append(f.read(512))
    for sector in sectors:
        found = _known_filesystem(sector[3:11].decode("ascii", "replace").strip())
        if found:
            return found
    return None


def _drive_filesystem(path):
    """The filesystem of the drive whose root `path` is, else None."""
    if sys.platform == "win32":
        import ctypes
        drive, rest = os.path.splitdrive(path)
        name = ctypes.create_unicode_buffer(32)
        if rest not in ("\\", "/") or not ctypes.windll.kernel32.GetVolumeInformationW(
                drive + "\\", None, 0, None, None, None, name, len(name)):
            return None
        return name.value
    if os.path.isfile("/proc/mounts"):
        with open("/proc/mounts") as f:
            for line in f:
                fields = line.split()
                if fields[1].replace("\\040", " ") == path:
                    return fields[2]
        return None
    for line in subprocess.run(["mount"], capture_output=True, text=True).stdout.splitlines():
        if " on %s (" % path in line:
            return line.rsplit(" (", 1)[1].split(",")[0]
    return None


def reads_exfat(model_id):
    """True for a player on rekordbox's list of those that read exFAT
    (players/<id>/media.json)."""
    try:
        with open(os.path.join(units.folder(model_id), "media.json"), encoding="utf-8") as f:
            return bool(json.load(f).get("exfat"))
    except FileNotFoundError:
        return False


def filesystem_findings(filesystem, model_id):
    if filesystem == "exfat" and not reads_exfat(model_id):
        return [finding("warn", "exfat", "your stick is formatted exFAT, and this player is not on rekordbox's "
                                         "list of players that read it: it may not see the stick at all, so "
                                         "format it as FAT32")]
    if filesystem == "ntfs":
        return [finding("warn", "ntfs", "your stick is formatted NTFS, which Pioneer's manuals say players do not "
                                        "read: format it as FAT32")]
    return []


# --- getting reports ---------------------------------------------------------

def read_reports(paths):
    """{model: report} from report.json files and folders searched for them.
    Two reports of one player: the newer is used, and the other is named."""
    found = []
    for p in paths:
        if os.path.isfile(p):
            found.append(p)
        else:
            found += glob.glob(os.path.join(p, "**", "report.json"), recursive=True)
    reports = {}
    for path in sorted(found, key=os.path.getmtime):
        try:
            with open(path, encoding="utf-8") as f:
                rep = json.load(f)
        except (OSError, ValueError) as e:
            sys.stderr.write("skipped %s: %s\n" % (path, e))
            continue
        if not isinstance(rep, dict) or "model" not in rep:
            continue
        rep["_path"] = path
        if rep["model"] in reports:
            rep["_replaces"] = reports[rep["model"]]["_path"]
        reports[rep["model"]] = rep
    return reports


def tracks_for(model_id, tracks):
    """The rows to check on this player: all of them, or the first only when
    that is all the player can be made to load."""
    return "1" if first_track_only(model_id) else tracks


def probe_argv(model_id, stick, out, runs, frames, tracks="1"):
    from launcher import chain
    return chain.script_argv("probe", [model_id, stick, "--runs", runs, "--frames", frames, "--tracks", tracks,
                                       "--out", out, "--report", "json"])


def run_probes(rig, stick, out, runs, frames, dry_run=False, tracks="1"):
    """Probe each checkable model of the rig once, one after the other (one
    emulator at a time), and return {model: report}. probe.sh exits 3 when its
    runs disagree, which still leaves a report to read."""
    from launcher import chain, probe
    reports = {}
    checkable = [m for m in distinct_models(rig) if any(p["model"] == m and p["probe"] for p in rig["players"])]
    # A folder or drive is made into one image for all the players, removed
    # when they are done: it can be 2 GB.
    built = None
    if os.path.isdir(stick) and checkable and not dry_run:
        os.makedirs(out, exist_ok=True)
        built = stick = probe.stick_image(stick, out, max(probe.parse_tracks(tracks)))
    try:
        for model_id in checkable:
            dest = os.path.join(out, model_id)
            argv = probe_argv(model_id, stick, dest, runs, frames, tracks_for(model_id, tracks))
            if dry_run:
                print(" ".join('"%s"' % a if " " in str(a) else str(a) for a in argv))
                continue
            os.makedirs(dest, exist_ok=True)
            sys.stderr.write("checking the stick on the %s\n" % model_id)
            subprocess.run(argv, env=chain.launcher_env(os.environ), stdout=subprocess.DEVNULL)
            path = os.path.join(dest, "report.json")
            if os.path.isfile(path):
                reports.update(read_reports([path]))
    finally:
        if built:
            chain.remove(built)
    return reports


# --- output ------------------------------------------------------------------

MARK = {"ok": "ok", "info": "note", "warn": "LOOK", "unsure": "UNSURE", "fail": "FAIL"}
HEADLINE = {"ok": "plays fine", "info": "plays fine", "warn": "plays, with something to look at",
            "unsure": "no clear answer", "fail": "a problem", "pending": "cannot be checked yet"}


def text_report(result):
    lines = ["Club rig: %s" % result["rig"]] if result["rig"] != "your decks" else []
    if result.get("about"):
        lines.append("  %s" % result["about"])
    if result.get("stick"):
        lines.append("Stick: %s" % result["stick"])
    if result.get("partial"):
        lines.append("Too large to copy whole: a part of it was checked (its database and %d of its %d tracks)"
                     % (result["partial"]["copied"], result["partial"]["tracks"]))
    if result.get("reference"):
        lines.append("Compared with: %s" % result["reference"])
    if result.get("mixer"):
        lines.append("Mixer: %s (the stick does not go into the mixer; not checked)" % result["mixer"])
    for p in result["players"]:
        lines.append("")
        lines.append("%s%s, firmware %s: %s" % (p["title"], " x%d" % p["count"] if p["count"] > 1 else "",
                                                 p["firmware"], HEADLINE[p["level"]]))
        for n in p["notes"]:
            lines.append("    %s" % n)
        for f in p.get("stick_findings", ()):
            lines.append("    %-6s %s" % (MARK[f["level"]], f["text"]))
        for t in p["tracks"]:
            lines.append("  track %s" % t["track"])
            for f in t["findings"]:
                lines.append("    %-6s %s" % (MARK[f["level"]], f["text"]))
    lines.append("")
    total = len(result["players"])
    lines.append("%d of %d player%s checked%s." % (
        result["checked"], total, "" if total == 1 else "s",
        "; %d cannot be checked yet" % result["pending"] if result["pending"] else ""))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="club_check.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("args", nargs="*", help="the stick, then the decks")
    ap.add_argument("--rig")
    ap.add_argument("--player", action="append", help=argparse.SUPPRESS)
    ap.add_argument("--reports", action="append")
    ap.add_argument("--out")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--frames", type=int, default=20)
    ap.add_argument("--tracks", default="1")
    ap.add_argument("--against")
    ap.add_argument("--against-reports", action="append")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args(argv)
    if a.list:
        print("decks: %s" % " ".join(sorted(_models().list_models())))
        print("saved rigs (--rig):")
        for name in list_rigs():
            rig = load_rig(name)
            print("  %-18s %s: %s" % (name, rig["name"], ", ".join(
                "%dx %s %s%s" % (p["count"], p["title"], p["firmware"], "" if p["probe"] else " (pending)")
                for p in rig["players"])))
        return 0
    # The stick is the first argument unless reports stand in for it; the rest
    # are decks.
    pos = list(a.args)
    stick = None if a.reports else (pos.pop(0) if pos else None)
    decks = pos + (a.player or [])
    if a.rig and decks:
        sys.stderr.write("name the decks or give --rig, not both\n")
        return 2
    if not a.rig and not decks:
        sys.stderr.write("name the decks to check, e.g.: club_check.py stick.img nxs2 2000nxs:1.44\n")
        return 2
    try:
        rig = load_rig(a.rig) if a.rig else load_rig(players=decks)
    except RigError as e:
        sys.stderr.write("%s\n" % e)
        return 2
    for entry in rig["players"]:
        entry["tracks_asked"] = a.tracks
    if a.against and a.against_reports:
        sys.stderr.write("give the reference stick or its reports, not both\n")
        return 2
    if not a.reports and not stick:
        sys.stderr.write("give a stick to check, or --reports DIR\n")
        return 2
    from launcher import probe
    try:
        probe.parse_tracks(a.tracks)
    except argparse.ArgumentTypeError as e:
        sys.stderr.write("%s\n" % e)
        return 2
    for s in (stick, a.against):
        problem = s and stick_problem(s)
        if problem:
            sys.stderr.write("%s\n" % problem)
            return 2
    # Earlier reports are read before anything runs, so a mistyped folder does
    # not show up as a check that found nothing.
    for given in (a.reports, a.against_reports):
        if given and not read_reports(given):
            sys.stderr.write("no probe report under %s\n" % ", ".join(given))
            return 2
    out = os.path.abspath(a.out or "club-check-%s" % time.strftime("%Y%m%d-%H%M%S"))
    # Against a reference stick, each stick's reports get a folder of their own.
    runs = [(stick, "stick"), (a.against, "reference")] if a.against else [(stick, "")]
    probed = {}
    for s, sub in runs:
        if s:
            try:
                probed[sub] = run_probes(rig, os.path.abspath(s), os.path.join(out, sub), a.runs, a.frames,
                                         a.dry_run, a.tracks)
            except SystemExit as e:
                # no image could be made of the folder or drive
                sys.stderr.write("%s\n" % e)
                return 2
    if a.dry_run and probed:
        return 0
    reports = read_reports(a.reports) if a.reports else probed[runs[0][1]]
    reference = None
    if a.against_reports:
        reference = read_reports(a.against_reports)
    elif a.against:
        reference = probed["reference"]
    result = check(rig, reports, stick and os.path.abspath(stick), reference, a.against and os.path.abspath(a.against),
                   stick and stick_filesystem(stick))
    print(json.dumps(result, indent=1) if a.json else text_report(result))
    return exit_code(result)

if __name__ == "__main__":
    sys.exit(main())
