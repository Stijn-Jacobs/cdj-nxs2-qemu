#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Write the table of docs/models.md from the profiles.

  python3 scripts/dev/model_table.py           rewrite it
  python3 scripts/dev/model_table.py --check   exit 1 when it is out of date

Every profile has a row, under the heading of its MODEL_KIND, but one that says
MODEL_LISTED=hidden.
"""
import os
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path[: not sys.flags.safe_path] = [str(Path(__file__).resolve().parents[2])]
from launcher import model, units

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PAGE = os.path.join(EMU, "docs", "models.md")
START, END = "<!-- profiles:start -->", "<!-- profiles:end -->"


def update(m):
    """The update a profile is for: its version, its file or files, and whether
    a key of the user's own opens it."""
    if not m.upd:
        return ""
    names = m.upd[0]
    if len(m.upd) > 1:
        names = os.path.commonprefix(m.upd) + "*" + os.path.splitext(names)[1]
    return "v%s, %s`%s`%s" % (m.fw_version, "%d files " % len(m.upd) if len(m.upd) > 1 else "", names,
                              " (your own key)" if m.key != "none" else "")


def table():
    shown = [m for m in map(model.load, model.list_models()) if not m.hidden]
    by_id = {m.id: m for m in shown}
    out = []
    for heading, ids in model.group_by_kind(shown):
        out += ["### " + heading, "", "| unit | name | chip family | update | state |", "|---|---|---|---|---|"]
        for m in map(by_id.get, ids):
            out.append("| [`%s`](../%s) | %s | %s | %s | %s |" % (m.id, units.name(m.id), m.title, m.family or "",
                                                           update(m), m.progress))
        out.append("")
    return "\n".join(out)


def main():
    with open(PAGE, encoding="utf-8") as f:
        text = f.read()
    start, end = text.index(START) + len(START), text.index(END)
    new = text[:start] + "\n" + table() + text[end:]
    if new == text:
        return 0
    if "--check" in sys.argv[1:]:
        print("docs/models.md is out of date: python3 scripts/dev/model_table.py", file=sys.stderr)
        return 1
    with open(PAGE, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)
    return 0


if __name__ == "__main__":
    sys.exit(main())
