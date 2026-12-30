# SPDX-License-Identifier: GPL-2.0-or-later
"""The patch page in web/patch/ as a site of its own: everything it loads is
a file the build puts beside it, under a relative address, and nothing comes
from another site."""
import glob
import json
import os
import re
import subprocess
import sys

import pytest

from helpers import path
from launcher import host, model as cdj_model

PAGE = path("web", "patch")
ENTRY = ("index.html", "page.js", "worker.js")
LOADS = re.compile(r"""(?:from\s+|import\(\s*|new URL\(\s*|href=|src=|url\()['"]([^'"#]+)['"]""")
ELSEWHERE = re.compile(r"""https?://[^\s'"<>)]+""")
# The only addresses on another site: links the visitor follows, never fetched.
# The last is the name of SVG in a drawn mark, which is no address at all.
LINKS = ("https://github.com/Stijn-Jacobs/cdj-nxs2-qemu", "http://www.w3.org/2000/svg")


def loaded(start):
    """Every file reachable from the page's entry files, as paths under web/."""
    seen, todo = set(), [os.path.join(PAGE, name) for name in start]
    while todo:
        name = os.path.normpath(todo.pop())
        if name in seen:
            continue
        seen.add(name)
        if not name.endswith((".html", ".js", ".css")):
            continue
        with open(name, encoding="utf-8") as fh:
            text = fh.read()
        for ref in LOADS.findall(text):
            if not ref.startswith(("http:", "https:", "data:")):
                assert not ref.startswith("/"), "%s loads %s from the site root" % (name, ref)
                todo.append(os.path.join(os.path.dirname(name), ref))
    return seen


def built_files():
    """What build_patch_site.sh copies, as paths under web/."""
    with open(path("scripts", "web", "build_patch_site.sh"), encoding="utf-8") as fh:
        script = fh.read()
    shared = re.search(r'^SHARED="([^"]+)"', script, re.M).group(1).split()
    own = re.search(r"web/patch/\{([^}]+)\}", script).group(1).split(",")
    return {os.path.normpath(path("web", name)) for name in shared} | {os.path.normpath(os.path.join(PAGE, name)) for name in own}


def test_everything_the_page_loads_is_in_the_build():
    files = {name for name in loaded(ENTRY) if not name.endswith((".woff", ".webp"))}
    missing = sorted(name for name in files if not os.path.exists(name))
    assert not missing
    assert files <= built_files(), sorted(files - built_files())


def test_nothing_comes_from_another_site():
    for name in sorted(loaded(ENTRY)):
        if name.endswith((".html", ".js", ".css")):
            with open(name, encoding="utf-8") as fh:
                for url in ELSEWHERE.findall(fh.read()):
                    assert url.startswith(LINKS), "%s names %s" % (name, url)


def test_pictures_and_download_pages_are_what_the_rows_name():
    with open(path("web", "mods.json"), encoding="utf-8") as fh:
        players = json.load(fh)["players"]
    for player in players.values():
        page = player["update"]["page"]
        assert page is None or page.startswith(("https://support.pioneerdj.com/", "https://support.alphatheta.com/"))
        for row in player["mods"]:
            for theme in ("light", "dark") if row["picture"] else ():
                assert os.path.exists(path("docs", "img", row["picture"][theme])), row["id"]


def test_every_player_says_whether_it_has_a_drawn_face():
    with open(path("web", "mods.json"), encoding="utf-8") as fh:
        for model, player in json.load(fh)["players"].items():
            assert player["face"] == os.path.exists(os.path.join(PAGE, "faces", model + ".webp")), model


def test_the_emulator_page_and_the_profile_name_the_same_download_page():
    if not os.path.exists(path("web", "models.json")):
        pytest.skip("this tree has no emulator page")
    with open(path("web", "models.json"), encoding="utf-8") as fh:
        for player in json.load(fh)["players"]:
            if "firmware_page" in player:
                assert player["firmware_page"] == cdj_model.load(player["id"]).fw_page, player["id"]


def test_no_code_names_a_mod_or_a_player():
    """What is particular to one mod or one player is in its mod.conf, its
    profile and its registries."""
    names = [os.path.basename(d) for d in glob.glob(path("mods", "*"))] + cdj_model.list_models()
    quoted = re.compile(r"""['"`](%s)['"`]|^\s*(%s):""" % (("|".join(map(re.escape, names)),) * 2), re.M)
    code = glob.glob(path("web", "patch", "*.js")) + glob.glob(path("web", "patch", "*.html"))
    code += [path("web", name) for name in ("mods.js", "patch_update.js", "update.js", "validate.js", "livemem.js",
                                            "deckshell.js", "app.js", "firmware.js")]
    code.append(path("scripts", "web", "export_mods.py"))
    # the emulator page's own files are not in every tree
    for source in filter(os.path.exists, code):
        with open(source, encoding="utf-8") as fh:
            assert not quoted.search(fh.read()), source


def test_the_players_are_in_the_built_page_before_any_script_has_run(tmp_path):
    with open(os.path.join(PAGE, "index.html"), encoding="utf-8") as fh:
        (tmp_path / "index.html").write_text(fh.read(), encoding="utf-8")
    subprocess.run([sys.executable, *host.module("scripts.web.export_mods"),
                    str(tmp_path / "mods.json"), str(tmp_path / "index.html")],
                   check=True, capture_output=True, timeout=120)
    players = json.loads((tmp_path / "mods.json").read_text(encoding="utf-8"))["players"].values()
    page = (tmp_path / "index.html").read_text(encoding="utf-8")
    offered = [p["model"] for p in players if any(not row["open"] and not row["withheld"] for row in p["mods"])]
    assert re.findall(r'name="player" value="([^"]+)"', page) == offered
    assert re.search(r'id="elsewhere">No other player has mods yet\. \S', page) and "%s" not in page


def test_a_picture_of_a_mod_says_its_size_so_that_the_page_keeps_room_for_it():
    with open(path("web", "mods.json"), encoding="utf-8") as fh:
        found = [row["picture"] for player in json.load(fh)["players"].values() for row in player["mods"] if row["picture"]]
    assert found and all(p["width"] > 100 and p["height"] > 100 for p in found)


def test_the_page_asks_for_no_version():
    with open(os.path.join(PAGE, "index.html"), encoding="utf-8") as fh:
        assert "<label for=\"version\"" not in fh.read()


@pytest.mark.skipif(os.name == "nt", reason="the site is built with bash and python3")
def test_the_built_page_asks_for_every_file_under_one_version(tmp_path):
    env = dict(os.environ, GPL_TEXT=path("web", "THIRD-PARTY.txt"))
    subprocess.run(["bash", path("scripts", "web", "build_patch_site.sh"), str(tmp_path)], check=True, capture_output=True, timeout=300, env=env)
    versions, asked = set(), set()
    for name in glob.glob(str(tmp_path / "*.js")) + glob.glob(str(tmp_path / "patch" / "*.*")):
        with open(name, encoding="utf-8") as fh:
            text = fh.read()
        for ref in LOADS.findall(text) + re.findall(r"loadMods\('([^']+)'", text):
            file, _, version = ref.partition("?v=")
            if file.endswith((".js", ".css", ".json")):
                assert version, "%s asks for %s without a version" % (os.path.basename(name), ref)
                assert os.path.exists(os.path.join(os.path.dirname(name), file)), ref
                versions.add(version)
                asked.add(os.path.basename(file))
    assert len(versions) == 1 and {"page.js", "worker.js", "work.js", "patch.css", "mods.json", "mods.js"} <= asked
