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
sys.path[:0] = [HERE, os.path.dirname(os.path.dirname(HERE))]
from launcher import model  # noqa: E402
from recorder import players, setfolder  # noqa: E402

README = os.path.join(HERE, "README.md")
GROUPS = {"color_fx": "SOUND COLOR FX", "beat_fx": "BEAT FX"}


def table(head, rows):
    return ["| %s |" % " | ".join(head), "|" + "---|" * len(head)] + ["| %s |" % " | ".join(row) for row in rows]


def player_rows():
    for mid in players.ids():
        m, spec = model.load(mid), players.load(mid)
        yield (m.title, m.fw_version, spec["how"], "faders, EQ, effects and its sound" if spec.get("mixer") else "none")


def made_by(daw, mid, group, name):
    """The plugin of this DAW for an effect of a player, where it comes close."""
    spec = ((players.load(mid).get("mixer") or {}).get("own_effects") or {}).get(name)
    plugin = daw["plugins"].get(spec["block"]) if spec and spec["knobs"] == group else None
    return plugin["name"] if plugin else "as recorded"


def effect_rows(daws):
    for mid in players.ids():
        for group, kinds in players.effects(mid).items():
            for name, kind in kinds.items():
                yield [model.load(mid).title, GROUPS[group], name, kind] + [
                    made_by(daw, mid, group, name) for daw in daws]


def tables():
    daws = setfolder.daws()
    return {"players": table(("player", "firmware", "recording", "mixer in the set"), player_rows()),
            "effects": table(["player", "", "effect", "kind"] + [daw["title"] for daw in daws], effect_rows(daws)),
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
