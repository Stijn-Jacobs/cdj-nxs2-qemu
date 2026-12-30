# SPDX-License-Identifier: GPL-2.0-or-later
"""web/patch_update.js, the patch page's engine, run in Node: for the same
update file and the same mods it must write the file modtools/patch_update.py
writes, byte for byte, pass and fail the same checks, and refuse what that
refuses. Each player is compared on its official update where the checkout has
one; no firmware is in the repository, so without the file the player skips."""
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from firmware.formats import upd
from helpers import path
from webnode import NODE, needs_node

UPDATES = {
    "cdj2000nxs2": path("..", "fw", "unzipped", "C2KNXS2.UPD"),
    "cdj2000nxs": path("..", "fw", "crossmodel", "CDJ2000NXS_v144", "C2KNXS.UPD"),
    "xdj700": path("..", "fw", "crossmodel", "XDJ700_v115", "XDJ700.UPD"),
    "cdj850": path("..", "fw", "crossmodel", "CDJ850_v113", "C850MAIN.UPD"),
}
# Rows that go together on a deck, besides each one alone and all at once.
COMBINATIONS = {
    "cdj2000nxs2": [["three_band", "phrase", "phrase_grid"], ["beat_jump_long", "gate_cue", "smart_cue", "key_shift"],
                    ["osc", "tcnet", "ableton_link", "usb_midi"], ["bpm_decimals", "gate_cue"]],
}
STATES = ("PASS", "FAIL", "NOTE", "OPEN")
PYTHON_JOBS = 4


def players():
    with open(path("web", "mods.json"), encoding="utf-8") as fh:
        return json.load(fh)["players"]


def first_mod(model):
    """A mod of the player that can be written: a withheld row may have no patch at all."""
    return next(row["id"] for row in players()[model]["mods"] if row["patches"] and not row["withheld"])


def cases(model):
    """[(mods, version)] for a player: no mod at all, every row alone, every
    row that can be written at once, and the player's combinations. A withheld
    row goes into no update."""
    rows = [row for row in players()[model]["mods"] if not row["withheld"]]
    writable = [row["id"] for row in rows if not row["open"]]
    listed = {row["id"] for row in rows if row["patches"]}
    found = [[]] + [[row["needs"], row["id"]] if row["needs"] else [row["id"]] for row in rows
                    if not row["needs"] or row["needs"] in listed] + [writable] + COMBINATIONS.get(model, [])
    unique = [mods for k, mods in enumerate(found) if mods not in found[:k]]
    # the updater of a player whose update is its flash image skips a file of
    # the version it runs, so its cases are also written under the next one
    player = players()[model]
    version = "%.2f" % (float(player["version"]) + 0.01) if player["update"]["container"] else None
    return [(mods, None) for mods in unique] + ([(writable, version), (unique[1], version)] if version else [])


def python_patch(model, src, out, mods, version):
    """(exit code, the validator's lines, what it could not check)."""
    cmd = [sys.executable, "-I", path("modtools", "patch_update.py"), "--model", model]
    if version:
        cmd += ["--version", version]
    run = subprocess.run(cmd + [src, out] + mods, capture_output=True, text=True, timeout=1800)
    lines, residual = [], []
    for line in run.stdout.splitlines():
        if line[:4] in STATES and line[4:5] == " ":
            lines.append([line[:4], line[5:]])
        elif line.startswith("  - "):
            residual.append(line[4:])
    return run.returncode, lines, residual, run.stdout + run.stderr


def node_patch(tmp, jobs):
    (tmp / "jobs.json").write_text(json.dumps(jobs))
    run = subprocess.run([NODE, path("web", "test_update.mjs"), str(tmp / "jobs.json")],
                         capture_output=True, text=True, timeout=1800)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def compare(tmp, model, src, wanted):
    """Both tools on every case of `wanted`; returns the outputs written. A few
    cases at a time, their files removed once compared: each is a whole update."""
    jobs = [{"model": model, "input": src, "output": str(tmp / f"js{k}.upd"), "reference": str(tmp / f"py{k}.upd"),
             "mods": mods, "version": version} for k, (mods, version) in enumerate(wanted)]
    written = []
    for at in range(0, len(jobs), PYTHON_JOBS):
        written += compare_some(tmp, model, src, jobs[at:at + PYTHON_JOBS])
    return written


def compare_some(tmp, model, src, jobs):
    with ThreadPoolExecutor(PYTHON_JOBS) as pool:
        reference = pool.map(lambda job: python_patch(model, src, job["reference"], job["mods"], job["version"]), jobs)
        got = node_patch(tmp, jobs)
        reference = list(reference)
    written = []
    for job, (code, lines, residual, said), result in zip(jobs, reference, got):
        what = (model, job["mods"], job["version"])
        if "error" in result:
            assert code != 0 and "nothing to patch" in said, (what, result["error"], said)
            assert result["error"].startswith("nothing to patch"), what
            continue
        assert result["checks"] == lines, what
        assert result["notChecked"] == residual, what
        assert result["written"] == (code == 0), (what, said)
        if not any(state == "FAIL" for state, _ in lines):
            assert bool(result["unsafe"]) == ("is not shown safe with" in said), what
        if code == 0:
            with open(job["output"], "rb") as ours, open(job["reference"], "rb") as theirs:
                out = ours.read()
                assert out == theirs.read(), what
            written.append((job, out))
        for name in ("output", "reference"):
            if os.path.exists(job[name]):
                os.remove(job[name])
    return written


@pytest.fixture(params=sorted(UPDATES))
def official(request):
    if not NODE or not os.path.exists(UPDATES[request.param]):
        pytest.skip("no node on PATH or no official update of the %s in fw/" % request.param)
    return request.param, UPDATES[request.param]


def test_update_patches_like_python(tmp_path, official):
    model, src = official
    written = compare(tmp_path, model, src, cases(model))
    rows = players()[model]["mods"]
    refused = [row["id"] for row in rows if row["open"]]
    assert len(written) >= len(cases(model)) - len(refused) - sum(bool(set(mods) & set(refused))
                                                                  for mods in COMBINATIONS.get(model, []))
    # no mod at all is the input again
    assert written[0][1] == open(src, "rb").read()
    assert all(out != written[0][1] for job, out in written[1:])


def test_a_section_without_a_mod_in_it_stays_the_makers(tmp_path, official):
    """With mods of MAIN alone the display's section is the maker's, its label
    included, and with mods of the display alone MAIN is."""
    model, src = official
    player = players()[model]
    chosen = {target: [row["id"] for row in player["mods"]
                       if list(row["patches"]) == [target] and not row["open"] and not row["withheld"]]
              for target in ("main", "gui")}
    with open(src, "rb") as stock:
        before = upd.Upd(stock.read(), player["update"]["bare"]).sections
    wanted = [(mods, None) for mods in chosen.values() if mods]
    written = compare(tmp_path, model, src, wanted)
    assert len(written) == len(wanted) > 0
    for job, out in written:
        target = next(t for t, mods in chosen.items() if mods == job["mods"])
        after = upd.Upd(out, player["update"]["bare"]).sections
        changed = [k for k, (a, b) in enumerate(zip(before, after), 1) if a != b]
        assert len(before) == len(after) and changed == [player["update"]["sections"][target]], job["mods"]


def test_the_way_back_is_the_makers_file_with_its_labels_raised(tmp_path, official):
    model, src = official
    out = {name: str(tmp_path / (name + ".upd")) for name in ("py", "js")}
    run = subprocess.run([sys.executable, "-I", path("modtools", "patch_update.py"), "--model", model,
                          "--raised-stock", src, out["py"]], capture_output=True, text=True, timeout=600)
    if players()[model]["update"]["raise"] is None:
        assert run.returncode != 0 and "needs no raised file" in run.stdout + run.stderr
        return
    assert run.returncode == 0, run.stdout + run.stderr
    result, = node_patch(tmp_path, [{"model": model, "input": src, "output": out["js"], "wayBack": True}])
    assert result["written"], result
    with open(src, "rb") as stock, open(out["py"], "rb") as ours, open(out["js"], "rb") as theirs:
        before, after = stock.read(), ours.read()
        assert after == theirs.read()
    at, mark = players()[model]["update"]["raise"]
    sections = players()[model]["update"]["sections"]
    old, new = upd.Upd(before), upd.Upd(after)
    assert len(before) == len(after)
    for index, (a, b) in enumerate(zip(old.sections, new.sections), 1):
        differ = [k for k in range(len(a) - 2) if a[k] != b[k]]
        if index in (sections["main"], sections.get("gui")):
            assert differ == [at] and b[at:at + 1] == mark.encode()
        else:
            assert a == b


def test_patched_update_is_not_patched_twice(tmp_path, official):
    """The update with every mod in it, given again with the same mods, comes
    back as it went in, from both tools."""
    model, src = official
    everything = [row["id"] for row in players()[model]["mods"] if not row["open"] and not row["withheld"]]
    (job, first), = compare(tmp_path, model, src, [(everything, None)])
    modded = tmp_path / "modded.upd"
    modded.write_bytes(first)
    again = tmp_path / "again"
    again.mkdir()
    (job, second), = compare(again, model, str(modded), [(everything, None)])
    assert second == first


def test_another_version_is_left_alone(tmp_path, official):
    """The update with another version in its MAIN label: no mod of MAIN is
    made for it, and neither tool writes one."""
    model, src = official
    player = players()[model]
    data = open(src, "rb").read()
    was = ("Ver" + player["version"]).encode()
    if was not in data:
        pytest.skip("the %s does not name its version that way" % player["title"])
    other = tmp_path / "other.upd"
    other.write_bytes(data.replace(was, b"Ver0.99"))
    offered = [row for row in player["mods"] if not row["withheld"]]
    main_only = [row["id"] for row in offered if list(row["patches"]) == ["main"]]
    assert compare(tmp_path, model, str(other), [(main_only, None)]) == []
    # a mod of the display, whose section has its own version, still goes in
    everything = [row["id"] for row in offered]
    if everything != main_only:
        compare(tmp_path, model, str(other), [(everything, None)])


@needs_node
def test_files_that_are_no_update_are_refused(tmp_path):
    """Nothing here needs firmware: garbage, an empty file and a section table
    that names more bytes than the file holds."""
    files = {"garbage": bytes(range(256)) * 64, "empty": b"", "short": b"3\r\n100\r\n200\r\n300\r\n" + b"\0" * 64}
    jobs = []
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
        for model in players():
            jobs.append({"model": model, "input": str(tmp_path / name), "output": str(tmp_path / "out"),
                         "mods": [first_mod(model)], "version": None})
    for job, result in zip(jobs, node_patch(tmp_path, jobs)):
        assert "error" in result, job
    assert not (tmp_path / "out").exists()


def test_cut_short_update_is_refused(tmp_path, official):
    model, src = official
    data = open(src, "rb").read()
    jobs = []
    # an update that is the flash image ends in padding, which is written anew
    cuts = [("half", len(data) // 2), ("head", 4096)]
    if not players()[model]["update"]["container"]:
        cuts.append(("tail", len(data) - 1000))
    for name, keep in cuts:
        (tmp_path / name).write_bytes(data[:keep])
        jobs.append({"model": model, "input": str(tmp_path / name), "output": str(tmp_path / "out"),
                     "mods": [first_mod(model)], "version": None})
    for job, result in zip(jobs, node_patch(tmp_path, jobs)):
        assert "error" in result or not result["written"], job
    assert not (tmp_path / "out").exists()
