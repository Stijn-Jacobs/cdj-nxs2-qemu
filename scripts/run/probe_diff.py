#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare two probe reports of the same tracks on two sticks: a reference
stick (say one rekordbox or baken wrote) and the stick under test (one another
tool wrote). Prints each answer that differs, and exits 1 when any does.

A title that scrolls has no signature, and is compared on being shown only.
An answer on which a report's own runs disagree is not compared: it says run
that stick again, not that the two sticks differ.

  usage: probe_diff.py <reference report.json> <report.json under test> [--json]
"""
import argparse
import json
import sys

ANSWERS = ("loaded", "played", "wave_present", "time_counted_down", "wave_detail", "wave_overview",
           "wave_overview_fills")
FIELDS = ("title", "key", "bpm")


def tracks(report):
    """{track number: summary}; a report of one track has no "tracks"."""
    if isinstance(report.get("tracks"), list):
        return {t["track"]: t["summary"] for t in report["tracks"]}
    return {1: report["summary"]}


def diff(ref, test):
    """[(what, reference, under test)] for every answer that differs, and
    [what] for those either report cannot answer, track by track; a track
    only one report has is not compared."""
    a, b = tracks(ref), tracks(test)
    out, unsure = [], []
    both = sorted(set(a) & set(b))
    for n in both:
        o, u = diff_summary(a[n], b[n])
        name = "" if both == [1] else "track %d: " % n
        out += [(name + w, x, y) for w, x, y in o]
        unsure += [name + w for w in u]
    return out, unsure


def diff_summary(a, b):
    out, unsure = [], []
    for k in ANSWERS:
        x, y = a.get(k), b.get(k)
        if "disagree" in (x, y):
            unsure.append(k)
        elif x != y:
            out.append((k, x, y))
    for k in FIELDS:
        x, y = a.get(k), b.get(k)
        if not x or not y:
            continue
        if "disagree" in (x["shown"], y["shown"]):
            unsure.append(k)
            continue
        if x["shown"] != y["shown"]:
            out.append((k + " shown", x["shown"], y["shown"]))
        elif x["shown"] and not {"disagree", None} & {x["sig"], y["sig"]} and x["sig"] != y["sig"]:
            out.append((k + " drawn differently", x.get("crop"), y.get("crop")))
    return out, unsure


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("reference")
    ap.add_argument("test")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    ref, test = (json.load(open(p)) for p in (a.reference, a.test))
    if ref["model"] != test["model"]:
        sys.exit("the reports are of two players (%s, %s)" % (ref["model"], test["model"]))
    out, unsure = diff(ref, test)
    if a.json:
        print(json.dumps({"model": ref["model"], "differ": [{"what": w, "reference": x, "test": y} for w, x, y in out],
                          "unsure": unsure}, indent=1))
    else:
        print("%s: %s against %s" % (ref["model"], test["stick"], ref["stick"]))
        for w, x, y in out:
            print("  %-26s reference %-10s under test %s" % (w, x, y))
        for w in unsure:
            print("  %-26s the runs of one stick disagree: run it again" % w)
        if not out and not unsure:
            print("  no difference")
    return 1 if out else 0


if __name__ == "__main__":
    sys.exit(main())
