# SPDX-License-Identifier: GPL-2.0-or-later
"""The DSP code compiled while a player runs (C66X_JIT_AUTO), when several
players share the folder it is kept in, as two decks of one kind do.

A module may never change under a player that runs it: that player stops. So
every process builds in folders of its own, and a module gets its name only
once it is whole. The players here are real cores running a loop, each in its
own process; the generator is made up: it takes its time, writes a real (empty)
module in two halves and notes what it wrote. Skips without a C compiler."""
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import time

import pytest

from helpers import path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_c6x_reload as C  # noqa: E402

lib = C.lib

GENERATOR = r'''
import os, sys, time
out, whole = sys.argv[2] + ".so", open(os.environ["EMPTY_MODULE"], "rb").read()
def note(what):
    with open(os.path.join(os.environ["NOTES"], "%d-%s" % (os.getpid(), what)), "w") as f:
        f.write(out)
note("starts")
end = time.time() + 20
while len([n for n in os.listdir(os.environ["NOTES"]) if n.endswith("starts")]) < int(os.environ["TOGETHER"]) and time.time() < end:
    time.sleep(.01)                 # so that the players' batches do overlap
with open(out, "wb") as f:
    f.write(whole[:len(whole) // 2]); f.flush()
    note("half")
    time.sleep(float(os.environ["HALF_S"]))
    f.write(whole[len(whole) // 2:])
note("done")
'''


def play(so, seconds, modules):
    """One player: runs a loop until it has loaded `modules` new modules."""
    core, buf = C.bind(so), ctypes.create_string_buffer(1000)
    core.c66x_jit_report.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
    machine = C.Machine(core, ["top", C._(C.nop(1)), C._(("top", 0, 5))])
    end, said = time.monotonic() + seconds, {}
    while time.monotonic() < end:
        machine.run(200000)
        core.c66x_jit_report(machine.core, buf, len(buf))
        said = {what: int(n) for n, what in re.findall(r"(\d+) (cached|loaded|failed)", buf.value.decode())}
        if said["loaded"] + said["failed"] >= modules > 0:
            break
    print(json.dumps(said))


@pytest.fixture
def cache(lib, tmp_path, monkeypatch):
    """Starts players on one cache folder; .empty is a module with nothing in it."""
    source, empty = tmp_path / "empty.c", tmp_path / "empty.so"
    source.write_text('#include "c66x_core_int.h"\n'
                      'const c66x_jit_module c66x_jit_exports = { .abi = C66X_JIT_ABI };\n')
    cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
    subprocess.run([cc, "-std=gnu11", "-shared", "-fPIC", "-I", path("hw/dj/c6x"), str(source), "-o", str(empty)],
                   check=True, capture_output=True, text=True)
    (tmp_path / "generator.py").write_text(GENERATOR)
    notes, folder = tmp_path / "notes", tmp_path / "auto"
    notes.mkdir()

    class Cache:
        def start(self, seconds=30, modules=1, together=1, half_s=0.0):
            env = dict(os.environ, C66X_JIT_AUTO=str(folder), C66X_JIT_GEN=str(tmp_path / "generator.py"),
                       C66X_JIT_PYTHON=sys.executable, C66X_JIT_AUTO_S="0", C66X_JIT_AUTO_MIN="100",
                       EMPTY_MODULE=str(empty), NOTES=str(notes), TOGETHER=str(together), HALF_S=str(half_s),
                       DLLS=os.path.dirname(os.path.abspath(cc)),
                       PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
            env.pop("C66X_JIT", None)
            return subprocess.Popen([sys.executable, os.path.abspath(__file__), lib.path, str(seconds), str(modules)],
                                    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

        def ended(self, player):
            out, err = player.communicate(timeout=60)
            assert player.returncode == 0, err
            return json.loads(out), err

        def noted(self, what):
            return [n.read_text() for n in notes.glob("*-" + what)]
    c = Cache()
    c.empty, c.folder = empty, folder
    return c


def test_two_players_never_write_one_module(cache):
    players = [cache.start(together=2), cache.start(together=2)]
    for player in players:
        said, err = cache.ended(player)
        assert said["loaded"] == 1 and "c66x jit:" not in err, (said, err)
    written = cache.noted("done")
    assert len(written) == 2 and len(set(written)) == 2, "both players wrote %s" % written
    assert sorted(p.parent.name for p in cache.folder.glob("*/m.so")) == ["batch0", "batch1"]
    assert not list(cache.folder.glob("*/ram_*.bin"))


def test_a_player_does_not_load_a_half_written_module(cache):
    first = cache.start(half_s=6)
    end = time.monotonic() + 20
    while not cache.noted("half") and time.monotonic() < end:
        time.sleep(0.02)
    [half] = cache.noted("half")
    said, err = cache.ended(cache.start(seconds=0.5, modules=0))
    assert half not in cache.noted("done"), "the module was whole before the second player started"
    assert said["cached"] == 0 and "c66x jit:" not in err, (said, err)
    said, err = cache.ended(first)
    assert said["loaded"] == 1 and "c66x jit:" not in err, (said, err)


def test_modules_of_earlier_runs_are_loaded_and_kept(cache):
    """batch0 and batch3 are whole, batch4 was never finished."""
    for n in (0, 3, 4):
        (cache.folder / ("batch%d" % n)).mkdir(parents=True)
    kept = [cache.folder / "batch0" / "m.so", cache.folder / "batch3" / "m.so"]
    for so in kept:
        shutil.copyfile(cache.empty, so)
    before = [(so.stat().st_mtime_ns, so.read_bytes()) for so in kept]
    said, err = cache.ended(cache.start())
    assert (said["cached"], said["loaded"]) == (2, 1) and "c66x jit:" not in err, (said, err)
    assert [(so.stat().st_mtime_ns, so.read_bytes()) for so in kept] == before
    assert len(list(cache.folder.glob("*/m.so"))) == 3


if __name__ == "__main__":
    if os.name == "nt":
        os.add_dll_directory(os.environ["DLLS"])     # glib's
    play(sys.argv[1], float(sys.argv[2]), int(sys.argv[3]))
