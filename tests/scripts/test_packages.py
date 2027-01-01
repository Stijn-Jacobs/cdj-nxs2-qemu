# SPDX-License-Identifier: GPL-2.0-or-later
"""The Python under emulator/ is imported by full name from the emulator
folder (from scripts.run import cdj_monsock), and nothing changes sys.path.

The tools a user starts by path (python3 scripts/run/stick_check.py) are the
exception. Python puts such a file's own folder on the path, so each has one
statement, run only when it is started that way, that puts the emulator folder
there instead: a sibling then cannot be imported by its bare name, which would
load it a second time as a module of its own."""
import ast
import os
import re
import subprocess
import sys

import pytest

from helpers import ROOT, path

# The packages: modules in them are imported by full name only.
PACKAGES = ("app", "launcher", "midi", "scripts/dev", "scripts/dev/debug", "scripts/dev/debug/cdj850",
            "scripts/dev/test", "scripts/firmware", "scripts/media", "scripts/net", "scripts/packaging",
            "scripts/run", "scripts/web")
# What a user starts by path, each with the START statement.
STARTED_BY_PATH = (
    "midi/bridge.py", "midi/learn.py", "midi/led_replay.py", "scripts/dev/debug/usbip_fakehost.py",
    "scripts/dev/model_table.py", "scripts/dev/test/dsp_native_replay.py", "scripts/dev/test/mod_check.py",
    "scripts/media/collection_xml.py", "scripts/media/make_test_stick.py",
    "scripts/net/on_air_mixer.py", "scripts/net/osc_relay.py", "scripts/net/tempo_master.py",
    "scripts/net/usb_hid_port.py", "scripts/net/usbip_server.py",
    "scripts/run/club_check.py", "scripts/run/midi_relay.py", "scripts/run/panel_key.py",
    "scripts/run/score_playhead.py", "scripts/run/stick_check.py")
# What the pages describe, and only the launcher or a script starts.
DESCRIBED = ("launcher/booth_hub.py", "launcher/deck_panel.py", "launcher/mixer_panel.py", "launcher/mixer_relay.py",
             "scripts/packaging/package.py", "scripts/run/play_deck.py", "scripts/run/snapshot_deck.py")
START = ('if __package__ in (None, ""):\n'
         '    sys.path[: not sys.flags.safe_path] = [str(Path(__file__).resolve().parents[%d])]\n')
# The folders that are not done yet, with their statements that change
# sys.path. Numbers only go down; a folder at none leaves the list.
LEFT = {
    "launcher": 4,
    "linux": 1,
    "mods/set_recorder": 2,
    "mods/set_recorder/daw": 3,
    "mods/set_recorder/recorder": 1,
    "modtools": 12,
    "scripts/net": 1,
    "scripts/web": 1,
    "tests": 3,
    "tests/daw": 1,
    "tests/launcher": 1,
    "tests/mods": 1,
}
# The pages for users: the root's, docs/, and those of the controllers and mods.
USER_PAGES = ("README.md", "docs/", "midi/", "mods/")


def _files(ending):
    for top, dirs, names in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in ("__pycache__", "node_modules"))
        for name in sorted(names):
            if name.endswith(ending):
                yield os.path.relpath(os.path.join(top, name), ROOT).replace(os.sep, "/")


def _read(rel):
    with open(path(*rel.split("/")), encoding="utf-8") as fh:
        return fh.read()


SOURCES = {rel: _read(rel) for rel in _files(".py")}
TREES = {rel: ast.parse(text, rel) for rel, text in SOURCES.items()}


def _is_path(node):
    if isinstance(node, ast.Subscript):
        node = node.value
    return isinstance(node, ast.Attribute) and node.attr == "path" and getattr(node.value, "id", "") == "sys"


def _changes(tree):
    """The statements of a file that change sys.path."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if _is_path(node.func.value) or node.func.attr == "syspath_prepend":
                yield node
        elif isinstance(node, ast.Assign) and any(map(_is_path, node.targets)):
            yield node
        elif isinstance(node, ast.AugAssign) and _is_path(node.target):
            yield node


def _start(rel):
    return START % rel.count("/")


def _imports(tree):
    """(line, module) of every absolute import in a file."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom) and not node.level:
            yield node.lineno, node.module


def _in(rel, folders):
    return os.path.dirname(rel) in folders


def test_no_file_changes_the_import_path():
    found = {}
    for rel, tree in TREES.items():
        n = len(list(_changes(tree)))
        if rel in STARTED_BY_PATH:
            assert SOURCES[rel].count(_start(rel)) == 1, "%s has to start with:\n%s" % (rel, _start(rel))
            n -= 1
        if n:
            folder = os.path.dirname(rel)
            found[folder] = found.get(folder, 0) + n
    assert found == LEFT


def test_modules_of_a_package_are_imported_by_full_name():
    bare = {os.path.basename(rel)[:-len(".py")]: rel for rel in SOURCES if _in(rel, PACKAGES)}
    bare.pop("__init__", None)
    bare.pop("firmware")    # launcher/firmware.py: the name of a package of its own as well
    wrong = ["%s:%d imports %s, which is %s" % (rel, line, name, bare[name.split(".")[0]])
             for rel, tree in TREES.items() for line, name in _imports(tree)
             if name.split(".")[0] in bare and (_in(rel, PACKAGES) or os.path.dirname(rel) + "/" + name + ".py" not in SOURCES)]
    assert not wrong, "\n".join(wrong)


def test_no_program_starts_a_module_by_its_path():
    """host.module() names what the launcher starts. The path of a file works
    only for the tools with the START statement, and only while they have it."""
    files = {rel.rsplit("/", 1)[1]: rel for rel in SOURCES if _in(rel, PACKAGES)}
    for own in ("__init__.py", "__main__.py", "firmware.py", "layout.py"):      # names of a player's own files too
        files.pop(own)
    wrong = []
    for rel, tree in TREES.items():
        for node in ast.walk(tree):
            if rel.startswith("tests/") or not (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "join" and node.args):
                continue
            last = getattr(node.args[-1], "value", None)
            if isinstance(last, str) and last in files:
                wrong.append("%s:%d names %s" % (rel, node.lineno, files[last]))
    assert not wrong, "\n".join(wrong)


def test_a_package_has_its_init_file():
    folders = {"/".join(p.split("/")[:n]) for p in PACKAGES for n in range(1, p.count("/") + 2)}
    assert not [f for f in sorted(folders) if f + "/__init__.py" not in SOURCES]


def _is_program(rel):
    return any("__name__" in ast.dump(node.test) for node in TREES[rel].body if isinstance(node, ast.If))


def _names(line, rel):
    folder, name = os.path.split(rel)
    return re.search(r"(?<![\w/])%s/(%s|(?!\w))" % (re.escape(folder), re.escape(name)), line) and \
        re.search(r"(?<!\w)" + re.escape(name), line)


def test_the_tools_started_by_path_are_those_the_pages_for_users_name():
    """Named by its path, or by its name on a line that names its folder. A
    tool that imports none of our modules needs no statement."""
    lines = [line for rel in _files(".md") if rel.startswith(USER_PAGES) for line in _read(rel).split("\n")]
    ours = {rel.split("/")[0].removesuffix(".py") for rel in SOURCES}
    named = {rel for rel in SOURCES
             if _in(rel, PACKAGES) and _is_program(rel) and any(_names(line, rel) for line in lines)
             and any(name.split(".")[0] in ours for _, name in _imports(TREES[rel]))}
    assert named == set(STARTED_BY_PATH + DESCRIBED)


def _run(argv, cwd):
    """With what PYTHONPATH says about other people's packages, and nothing of ours on it."""
    others = [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p and not os.path.abspath(p).startswith(ROOT)]
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(others))
    return subprocess.run([sys.executable] + argv, cwd=cwd, env=env, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=120)


def test_a_module_is_run_as_a_program_from_any_folder(tmp_path):
    from launcher import host
    for flags in ([], ["-I"]):
        r = _run(flags + host.module("launcher") + ["--help"], tmp_path)
        assert r.returncode == 0 and r.stdout, r.stdout + r.stderr
    r = _run([ROOT], tmp_path)
    assert r.returncode == 2 and "python3 <this folder> <module>" in r.stderr


def test_the_programs_of_the_packages_import_without_the_launchers_environment(tmp_path):
    """Every program of a package, imported by full name on a Python of its
    own that knows only the emulator folder."""
    names = [rel[:-len(".py")].replace("/", ".") for rel in SOURCES
             if _in(rel, PACKAGES) and _is_program(rel)]
    code = "import importlib, sys\nsys.path[0] = %r\nfor n in %r: importlib.import_module(n)" % (ROOT, names)
    r = _run(["-c", code], tmp_path)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("rel", STARTED_BY_PATH)
def test_a_tool_starts_by_its_path_from_any_folder(tmp_path, rel):
    ask = "--check" if rel == "scripts/dev/model_table.py" else "--help"     # it has no other option, and writes a page
    for flags in ([], ["-P"]):
        r = _run(flags + [path(*rel.split("/")), ask], tmp_path)
        assert r.returncode == 0 and (ask == "--check" or os.path.basename(rel) in r.stdout), r.stdout + r.stderr
