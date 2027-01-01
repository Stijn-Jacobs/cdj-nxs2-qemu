#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Write the tables of this mod's README.md from the players' and the DAWs' files.

  python3 mods/set_recorder/tables.py           rewrite them
  python3 mods/set_recorder/tables.py --check   exit 1 when they are out of date
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "daw"), os.path.dirname(os.path.dirname(HERE))]
import effects  # noqa: E402
from launcher import layout, model, mods  # noqa: E402
from recorder import players, setfolder  # noqa: E402

README = os.path.join(HERE, "README.md")
GROUPS = {"color_fx": "SOUND COLOR FX", "beat_fx": "BEAT FX"}


def table(head, rows):
    return ["| %s |" % " | ".join(head), "|" + "---|" * len(head)] + ["| %s |" % " | ".join(row) for row in rows]


def player_rows():
    for mid in players.ids():
        m, spec = model.load(mid), players.load(mid)
        options = ["[`%s`](../%s/README.md)" % (row.key, row.key) for row in mods.load(layout.Layout(), mid)
                   if row.part_of == os.path.basename(HERE)]
        yield (m.title, m.fw_version, spec["how"], "faders, EQ, effects and its sound" if spec.get("mixer")
               else "trims and faders, with " + " and ".join(options) if options else "none")


def made_by(daw, mid, group, name):
    """What this DAW makes an effect of a player with, where it comes close."""
    spec = effects.own(players.load(mid).get("mixer") or {}, daw).get((group, name))
    if not spec:
        return "as recorded"
    used = [part["block"] for part in effects.parts(spec)]
    if all("side" in part["laws"] for part in effects.parts(spec)) and daw.get("one_row"):
        used = used[:1]         # one device for both sides
    names = " and ".join((["clips"] if "slows" in spec.get("sweep", {}) else []) + [
        "clips" if block == effects.REPEAT else "%s%s" % (
            "%d " % used.count(block) if used.count(block) > 1 and block != "volume" else "", daw["plugins"][block]["name"])
        for block in dict.fromkeys(used)])
    return names + (", similar" if spec.get("alike") == "similar" else "")


def checked(mid, group, name):
    """How it is known that an effect made by a DAW sounds like the player's."""
    spec = ((players.load(mid).get("mixer") or {}).get("own_effects") or {}).get(group, {}).get(name)
    if not spec:
        return ""
    found = spec.get("compared")            # true, or how far apart they were
    return "by calculation" if not found else "compared" if found is True else "compared: " + found


def effect_rows(daws):
    for mid in players.ids():
        for group, kinds in players.effects(mid).items():
            for name, kind in kinds.items():
                yield [model.load(mid).title, GROUPS[group], name, kind] + [
                    made_by(daw, mid, group, name) for daw in daws] + [checked(mid, group, name)]


def tables():
    daws = setfolder.daws()
    return {"players": table(("player", "firmware", "recording", "mixer in the set"), player_rows()),
            "effects": table(["player", "", "effect", "kind"] + [daw["title"] for daw in daws] + ["checked"], effect_rows(daws)),
            "daws": table(("DAW", "file", "written by", "by recset.py"),
                          ((daw["title"], "`%s`" % daw["file"], "`daw/%s`" % daw["writer"],
                            "yes" if daw["by_itself"] else "no") for daw in daws))}


def main():
    with open(README, encoding="utf-8") as f:
        text = new = f.read()
    for name, lines in tables().items():
        start, end = "<!-- %s:start -->\n" % name, "<!-- %s:end -->" % name
        new = re.sub(re.escape(start) + ".*?" + re.escape(end), lambda _: start + "\n".join(lines) + "\n" + end, new,
                     flags=re.DOTALL)
    if new == text:
        return 0
    if "--check" in sys.argv[1:]:
        print("mods/set_recorder/README.md is out of date: python3 mods/set_recorder/tables.py", file=sys.stderr)
        return 1
    with open(README, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)
    return 0


if __name__ == "__main__":
    sys.exit(main())
