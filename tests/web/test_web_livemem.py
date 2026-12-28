# SPDX-License-Identifier: GPL-2.0-or-later
"""web/livemem.js and web/deckshell.js, the memory way of the patch page, run
in Node against modtools/livemem.py: from the same update file they plan the
same writes, and over the pretend player of test_livemem.py they send the same
reports, byte for byte and in the same order, say the same and stop at the
same refusals. The player's answers are recorded from the Python's run and
played back to the JavaScript."""
import base64
import json
import os
import subprocess

import pytest

import install_mod
import livemem
import routines
import test_livemem as pretend
from helpers import path
from test_web_update import UPDATES, players
from webnode import NODE, needs_node

MODEL = "cdj2000nxs2"
HELPER = path("modtools", "memory", "main_livepatch.bin")


def node(tmp, jobs):
    (tmp / "jobs.json").write_text(json.dumps(jobs))
    run = subprocess.run([NODE, path("web", "test_livemem.mjs"), str(tmp / "jobs.json")],
                         capture_output=True, text=True, timeout=600)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def plan_json(p):
    return {"model": p.model, "version": p.version, "names": list(p.names), "helper": p.helper, "entry": p.entry,
            "handler": p.handler, "usb": list(p.live.usb), "ram": list(p.live.ram), "readable": list(p.live.readable),
            "ntasks": p.live.ntasks, "tasks": p.tasks, "room": list(p.room),
            "routines": [list(item) for item in sorted(p.routines.items())],
            "sites": [[at, old, new] for at, (old, new) in sorted(p.sites.items())],
            "spans": [list(span) for span in p.spans]}


class Recorder:
    """A port that notes every report sent and what was read back after it."""

    def __init__(self, deck):
        self.deck, self.patience, self.talk = deck, deck.patience, []

    def write(self, report):
        self.talk.append({"out": report.hex(), "in": []})
        self.deck.write(report)

    def read(self, timeout):
        data = self.deck.read(timeout)
        if data and self.talk:
            self.talk[-1]["in"].append(data.hex())
        return data


def python_step(deck, op):
    """One run of the tool on the deck: {op, talk, said, result | error}."""
    port, said = Recorder(deck), []
    player = livemem.Player(port, pretend.plan(), say=said.append)
    step = {"op": op, "said": said, "result": None}
    try:
        if op == "self-test":
            player.check()
            try:
                player.self_test()
            finally:
                player.finish()
        else:
            step["result"] = getattr(player, op)()
    except (livemem.LiveError, pretend.deckshell.ShellError) as e:
        step["error"] = str(e)
    step["talk"] = port.talk
    return step


def taken_room(deck):
    deck.cpu.put32(pretend.ROUTINE + 8, 0)


def other_site(deck):
    deck.cpu.put32(pretend.SITE & ~3, 0x00090009)


def deaf_room(deck):
    deck.deaf = (livemem.uncached(pretend.ROUTINE + 12),)


def silent(deck):
    deck.answer = lambda line: ""


# (the pretend player, what is done to it first, the runs of the tool on it)
RUNS = {
    "check": (dict(), None, ["check"]),
    "self-test": (dict(), None, ["self-test", "check"]),
    "in and out": (dict(), None, ["install", "check", "install", "remove", "check", "remove"]),
    "busy, then free": (dict(parked=[pretend.SITE + 4] * 3), None, ["install", "remove"]),
    "busy for good": (dict(parked=[pretend.SITE + 4] * 200), None, ["install", "check"]),
    "another version": (dict(version="1.86"), None, ["check", "install"]),
    "the room is taken": (dict(), taken_room, ["check", "install"]),
    "other code at the site": (dict(), other_site, ["check", "install", "remove"]),
    "a word that does not stick": (dict(), deaf_room, ["install", "check"]),
    "no answer": (dict(), silent, ["check"]),
}


@needs_node
@pytest.mark.parametrize("name", RUNS)
def test_the_same_reports_go_to_the_player(tmp_path, name):
    made, before, ops = RUNS[name]
    deck = pretend.Deck(**made)
    if before:
        before(deck)
    steps = [python_step(deck, op) for op in ops]
    assert any(step["talk"] for step in steps)
    with open(HELPER, "rb") as f:
        helper = base64.b64encode(f.read()).decode()
    got, = node(tmp_path, [{"plan": plan_json(pretend.plan()), "helper": helper,
                            "steps": [{"op": step["op"], "talk": step["talk"]} for step in steps]}])
    for step, js in zip(steps, got):
        assert js["sent"] == [said["out"] for said in step["talk"]], step["op"]
        assert js["said"] == step["said"], step["op"]
        assert js.get("error") == step.get("error"), step["op"]
        if step["op"] == "check" and "error" not in step:
            assert js["result"] == step["result"]


def test_the_page_has_the_helper_and_the_rows_of_the_memory_way():
    entry = players()[MODEL]
    with open(HELPER, "rb") as f:
        assert base64.b64decode(entry["live"]["helper"]) == f.read()
    live = livemem.supported(MODEL)
    assert (entry["live"]["usb"], entry["live"]["ram"], entry["live"]["ntasks"]) == (list(live.usb), list(live.ram), live.ntasks)
    rows = {row.key: row for row in pretend.mods.load(pretend.layout.Layout(), MODEL)}
    for row in entry["mods"]:
        assert row["memory"] == pretend.mods.in_memory(rows[row["id"]], MODEL), row["id"]
    for model, other in players().items():
        assert (other["live"] is None) == (livemem.supported(model) is None), model


@needs_node
def test_the_same_plan_from_the_update(tmp_path):
    src = UPDATES[MODEL]
    if not os.path.exists(src):
        pytest.skip("no official update of the %s in this checkout" % MODEL)
    rows = [row["id"] for row in players()[MODEL]["mods"] if row["memory"]]
    cases = [[row] for row in rows] + [rows, ["three_band"], ["key_shift", "gate_cue"]]
    image, version = install_mod.main_image(src, MODEL)
    got = node(tmp_path, [{"model": MODEL, "input": src, "mods": mods} for mods in cases])
    for mods, js in zip(cases, got):
        names = [n for row in mods for n in routines.by_row()[row]]
        if all(row in rows for row in mods):
            assert js == plan_json(livemem.Plan(image, names, MODEL, version)), mods
        else:
            assert "can only go in by update" in js["error"], mods
