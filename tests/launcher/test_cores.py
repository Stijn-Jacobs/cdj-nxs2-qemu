# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/cores.py: which core the mixer's DSP gets, and that what is started
afterwards stays off it."""

import os
import subprocess
import sys

import pytest

from launcher import cores

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

RYZEN = [(0, (n, n + 1)) for n in range(0, 16, 2)]
# Eight fast cores with two threads, then eight slow ones with one.
HYBRID = [(1, (n, n + 1)) for n in range(0, 16, 2)] + [(0, (n,)) for n in range(16, 24)]


def test_the_last_core_of_the_fastest_kind_is_taken():
    assert cores.pick(RYZEN, set(range(16))) == (14, 15)
    assert cores.pick(HYBRID, set(range(24))) == (14, 15)


def test_a_machine_with_few_cores_keeps_them_all():
    assert cores.pick(RYZEN[:6], set(range(12))) == ()
    # and so does one that lets us use only a part of its cores
    assert cores.pick(RYZEN, set(range(8))) == ()


def test_a_named_processor_brings_its_core_and_one_out_of_reach_none():
    assert cores.pick(RYZEN, set(range(16)), "5") == (4, 5)
    assert cores.pick(RYZEN[:4], set(range(8)), "5") == (4, 5)
    assert cores.pick(RYZEN, set(range(16)) - {4, 5}, "5") == ()


def test_a_kernel_list_of_numbers():
    assert cores.numbers("0-3,8\n") == [0, 1, 2, 3, 8] and cores.numbers("\n") == []


def test_the_cores_of_a_hybrid_linux_machine(tmp_path):
    def write(path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="ascii") as f:
            f.write(text + "\n")

    write(str(tmp_path / "cpu_core" / "cpus"), "0-3")
    for cpu, both in enumerate(["0-1", "0-1", "2-3", "2-3", "4", "5"]):
        write(str(tmp_path / "system" / "cpu" / ("cpu%d" % cpu) / "topology" / "thread_siblings_list"), both)
    assert sorted(cores._linux(str(tmp_path))) == [(0, (4,)), (0, (5,)), (1, (0, 1)), (1, (2, 3))]


def windows_record(kind, mask, group=0):
    return ((0).to_bytes(4, "little") + (48).to_bytes(4, "little") + bytes([1, kind]) + bytes(20) + b"\1\0"
            + mask.to_bytes(8, "little") + group.to_bytes(2, "little") + bytes(6))


def test_the_records_windows_gives():
    two = windows_record(1, 3) + windows_record(0, 1 << 2)
    assert cores.parse_windows(two) == [(1, (0, 1)), (0, (2,))]
    assert cores.parse_windows(two + windows_record(0, 1, group=1)) == []


@pytest.mark.parametrize("knob", [None, "off", "nonsense"])
def test_nothing_is_touched_unless_asked(monkeypatch, knob):
    monkeypatch.setattr(cores, "allow", lambda *a: pytest.fail("the processors were changed"))
    env = {} if knob is None else {cores.KNOB: knob}
    cores.reserve(env)
    cores.place(None, env)


@pytest.mark.parametrize("knob, taken", [(None, "7"), ("", "7"), ("off", "off"), ("2", "2")])
def test_a_booth_gives_its_dsp_a_core_unless_told_not_to(monkeypatch, knob, taken):
    kept = []
    monkeypatch.setattr(cores, "cores", lambda: [(0, (n, n + 8)) for n in range(8)])
    monkeypatch.setattr(cores, "allowed", lambda: set(range(16)))
    monkeypatch.setattr(cores, "allow", lambda cpus, proc=None: kept.append(cpus) or True)
    env = {} if knob is None else {cores.KNOB: knob}
    cores.reserve(env, "auto")
    assert env[cores.KNOB] == taken
    assert kept == ([] if taken == "off" else [set(range(16)) - {int(taken), int(taken) + 8}])


CHILD = """
import subprocess, sys
from launcher import cores
show = [sys.executable, "-c", "import sys, time; from launcher import cores; "
        "sys.stdin.readline(); print(sorted(cores.allowed()))"]
env = {cores.KNOB: sys.argv[1]}
cores.reserve(env)
cores.reserve(env)      # as the mixer's own launcher does under a booth
kids = [subprocess.Popen(show, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for _ in range(2)]
cores.place(kids[0], env)
print([kid.communicate("\\n")[0].strip() for kid in kids], env[cores.KNOB])
"""


@pytest.mark.parametrize("knob, left", [(None, "off"), ("auto", "off"), ("7", "7")])
def test_a_booth_starts_on_a_system_that_cannot_give_a_core(monkeypatch, knob, left):
    monkeypatch.setattr(cores.host, "is_windows", lambda: False)
    for name in ("sched_getaffinity", "sched_setaffinity"):     # macOS has neither
        monkeypatch.delattr(cores.os, name, raising=False)
    env = {} if knob is None else {cores.KNOB: knob}
    cores.reserve(env, "auto")
    assert env[cores.KNOB] == left
    cores.place(None, env)


@pytest.mark.skipif(not cores.cores(), reason="this system has no such setting")
def test_the_dsp_gets_the_core_and_every_other_program_stays_off_it():
    usable = cores.allowed()
    core = next((both for _kind, both in cores.cores() if set(both) < usable), None)
    if not core:
        pytest.skip("one core only")
    out = subprocess.run([sys.executable, "-c", CHILD, str(core[0])], cwd=EMU, capture_output=True, text=True,
                         timeout=60)
    assert out.stdout.splitlines()[-1] == "%s %d" % (["[%d]" % core[0], str(sorted(usable - set(core)))], core[0]), out.stderr
