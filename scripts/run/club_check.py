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
    --dry-run     print the probe commands a check would run, run nothing
    --json        print the result as JSON instead of the text report
    --list        the saved rigs and every deck name

A rig profile is JSON:
  {"name": "...", "about": "...", "mixer": "DJM-900NXS2" (optional, not checked),
   "players": [{"model": "<id in models/>", "firmware": "1.87", "count": 2,
                "checkable": true}]}
"checkable" states what the profile's author expects; the check itself decides
from the player's profile whether the probe can drive it (see probe_status).

The probe runs on the firmware that player's profile names (MODEL_FW_VERSION):
when the club runs another version the report says so, because the answer
may differ. Firmware is never included with the emulator: every check runs on
update files the user supplies.

Exit status: 0 nothing to look at on the players checked, 1 a problem or a
caveat on one of them, 3 a check has to be run again (its runs disagreed, or
it could not finish), 4 no player of the rig can be checked yet, 2 a usage
error.
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
EMU = os.path.dirname(os.path.dirname(HERE))
RIGS_DIR = os.path.join(HERE, "club_rigs")
if EMU not in sys.path:
    sys.path.insert(0, EMU)
from launcher import screen  # noqa: E402

# The probe's yes/no answers that its runs must agree on (probe.py AGREE).
AGREE = ("loaded", "played", "wave_present", "time_counted_down")
TEXT_FIELDS = ("title", "key", "bpm")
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
    clock; see reads_fields."""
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
    """True when the player's load steps are panel keys, which open the first
    track of the stick only (probe.deck_steps refuses any other row)."""
    from launcher import probe
    m = _models().load(model_id)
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
        # A bring-up player that is not listed does not take a short name.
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
                     probe=ok, pending_reason=why, reads=reads_fields(p["model"]))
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


FIELD_NAMES = {"title": "title", "key": "key", "bpm": "BPM"}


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
            if k == "bpm":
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
# blue in every run.


def wave_findings(summary, model_id=None):
    if summary.get("wave_present") is False:
        return [finding("warn", "no_wave", "no waveform drawn")]
    d, o = summary.get("wave_detail"), summary.get("wave_overview")
    if d is None and o is None:
        return [finding("info", "wave_unread", "a waveform is drawn; its colour cannot be read on this player yet")]
    if "disagree" in (d, o):
        return [finding("unsure", "wave_disagree", "the runs disagreed on the waveform, check again")]
    if summary.get("wave_overview_fills") is True and d == "none":
        return [finding("warn", "wave_own", "no zoomed waveform, and the overview is drawn only as the track "
                                            "plays: the stick has no analysis this player can read for the track")]
    if model_id is not None and model_id not in screen.players("colour") and d == o == "blue":
        return [finding("ok", "wave_blue_only", "waveform drawn (this player draws blue waveforms only)")]
    if d == o == "colour":
        return [finding("ok", "wave_colour", "colour waveform")]
    if d == o == "blue":
        return [finding("warn", "wave_blue", "waveform drawn in blue, not colour: the stick has no colour analysis "
                                             "for this player (or its saved player settings ask for blue)")]
    names = {"detail": "the zoomed waveform", "overview": "the overview strip"}
    out = []
    for part, cls in (("detail", d), ("overview", o)):
        if cls == "blue":
            out.append(finding("warn", "wave_blue_" + part, "%s is drawn in blue, not colour" % names[part]))
        elif cls in ("none", None):
            out.append(finding("warn", "wave_none_" + part, "%s is not drawn" % names[part]))
    return out


def judge_track(summary, runs, model_id=None):
    """The findings for one track: loading and playing first, then the
    waveform, then the text fields, then the player's own error lines."""
    out = []
    errors = summary.get("errors") or []
    if summary.get("loaded") is False:
        if errors:
            out.append(finding("fail", "no_load", "does not load: the player reported an error"))
        elif runs and all(not r.get("frames") for r in runs):
            out.append(finding("unsure", "no_picture", "the check could not finish (no picture from the player), "
                                                       "check again"))
        else:
            out.append(finding("fail", "no_load", "does not load"))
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


def worst(findings):
    return max((f["level"] for f in findings), key=LEVELS.index, default="ok")


def judge_player(entry, report):
    """One rig entry's result: its tracks and their findings, or why it was
    not checked."""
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
    if len(tracks_of(report)) == 1 and entry.get("tracks_asked", "1") != "1" and first_track_only(entry["model"]):
        p["notes"].append("only the first track of the stick can be loaded on this player: the other rows "
                          "were not checked")
    if report.get("_replaces"):
        p["notes"].append("two reports of this player were given: read the newer, %s" % report.get("_path"))
    tracks = []
    for n, summary, runs in tracks_of(report):
        fs = judge_track(summary, runs, entry["model"])
        title = summary.get("title") if isinstance(summary.get("title"), dict) else {}
        tracks.append({"track": n, "level": worst(fs), "findings": fs,
                       "title_picture": title.get("crop"), "runs": summary.get("runs")})
    p.update(status="checked", tracks=tracks, level=worst(f for t in tracks for f in t["findings"]),
             report=report.get("_path"))
    return p


def check(rig, reports, stick=None):
    """The whole result: the rig, the stick, and one judged entry per player."""
    players = [judge_player(e, reports.get(e["model"])) for e in rig["players"]]
    sticks = sorted({r.get("stick") for r in reports.values() if r.get("stick")})
    return {"rig": rig.get("name"), "about": rig.get("about"), "mixer": rig.get("mixer"),
            "stick": stick or (sticks[0] if len(sticks) == 1 else sticks or None),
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
        with open(path, encoding="utf-8") as f:
            try:
                rep = json.load(f)
            except ValueError:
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
    reports = {}
    checkable = [m for m in distinct_models(rig) if any(p["model"] == m and p["probe"] for p in rig["players"])]
    for model_id in checkable:
        dest = os.path.join(out, model_id)
        argv = probe_argv(model_id, stick, dest, runs, frames, tracks_for(model_id, tracks))
        if dry_run:
            print(" ".join('"%s"' % a if " " in str(a) else str(a) for a in argv))
            continue
        from launcher import chain
        os.makedirs(dest, exist_ok=True)
        sys.stderr.write("checking the stick on the %s\n" % model_id)
        subprocess.run(argv, env=chain.launcher_env(os.environ), stdout=subprocess.DEVNULL)
        path = os.path.join(dest, "report.json")
        if os.path.isfile(path):
            reports.update(read_reports([path]))
    return reports


# --- output ------------------------------------------------------------------

MARK = {"ok": "ok", "info": "note", "warn": "LOOK", "unsure": "AGAIN", "fail": "FAIL"}
HEADLINE = {"ok": "plays fine", "info": "plays fine", "warn": "plays, with something to look at",
            "unsure": "check again", "fail": "a problem", "pending": "cannot be checked yet"}


def text_report(result):
    lines = ["Club rig: %s" % result["rig"]] if result["rig"] != "your decks" else []
    if result.get("about"):
        lines.append("  %s" % result["about"])
    if result.get("stick"):
        lines.append("Stick: %s" % result["stick"])
    if result.get("mixer"):
        lines.append("Mixer: %s (the stick does not go into the mixer; not checked)" % result["mixer"])
    for p in result["players"]:
        lines.append("")
        lines.append("%s%s, firmware %s: %s" % (p["title"], " x%d" % p["count"] if p["count"] > 1 else "",
                                                 p["firmware"], HEADLINE[p["level"]]))
        for n in p["notes"]:
            lines.append("    %s" % n)
        for t in p["tracks"]:
            lines.append("  track %s" % t["track"])
            for f in t["findings"]:
                lines.append("    %-5s %s" % (MARK[f["level"]], f["text"]))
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
    if a.reports:
        reports = read_reports(a.reports)
    elif stick:
        if not os.path.exists(stick):
            sys.stderr.write("no stick image or folder at %s\n" % stick)
            return 2
        out = os.path.abspath(a.out or "club-check-%s" % time.strftime("%Y%m%d-%H%M%S"))
        reports = run_probes(rig, os.path.abspath(stick), out, a.runs, a.frames, a.dry_run, a.tracks)
        if a.dry_run:
            return 0
    else:
        sys.stderr.write("give a stick to check, or --reports DIR\n")
        return 2
    result = check(rig, reports, stick and os.path.abspath(stick))
    print(json.dumps(result, indent=1) if a.json else text_report(result))
    return exit_code(result)

if __name__ == "__main__":
    sys.exit(main())
