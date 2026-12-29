# SPDX-License-Identifier: GPL-2.0-or-later
"""The lock files against the requirement files they are made from."""

import itertools
import os
import re

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from launcher import host, pythons

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Every Python and system the lock files are for.
ENVIRONMENTS = [
    {"python_version": "3.%d" % minor, "python_full_version": "3.%d.0" % minor, "sys_platform": system,
     "platform_machine": machine, "platform_python_implementation": "CPython", "implementation_name": "cpython"}
    for minor, (system, machine) in itertools.product(
        (11, 12, 13, 14),
        (("win32", "AMD64"), ("linux", "x86_64"), ("darwin", "arm64"), ("darwin", "x86_64")))]


def lines(name):
    """A requirement file's entries, continuation lines joined."""
    with open(os.path.join(EMU, name), encoding="utf-8") as f:
        text = f.read().replace("\\\n", " ")
    return [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def locked(name):
    """[(requirement, its hashes)] of a lock file."""
    return [(Requirement(line.split(" --hash")[0]), re.findall(r"--hash=sha256:([0-9a-f]{64})\b", line))
            for line in lines(name)]


def applying(requirements, env):
    return [r for r in requirements if r.marker is None or r.marker.evaluate(env)]


@pytest.mark.parametrize("loose, lock", [("requirements.txt", "requirements.lock"),
                                         ("requirements-dev.txt", "requirements-dev.lock")])
def test_the_lock_names_and_satisfies_every_requirement(loose, lock):
    wanted = [Requirement(line) for line in lines(loose)]
    pins = [r for r, _ in locked(lock)]
    for env in ENVIRONMENTS:
        here = {}
        for pin in applying(pins, env):
            (spec,) = pin.specifier
            assert spec.operator == "==", pin
            assert canonicalize_name(pin.name) not in here, (pin, env)
            here[canonicalize_name(pin.name)] = spec.version
        for r in applying(wanted, env):
            version = here.get(canonicalize_name(r.name))
            assert version and r.specifier.contains(version), "%s: %s has %s, %s" % (lock, r, version, env)


@pytest.mark.parametrize("lock", ["requirements.lock", "requirements-dev.lock"])
def test_every_locked_version_has_hashes(lock):
    assert [str(r) for r, hashes in locked(lock) if not hashes] == []


def test_tests_and_programs_are_locked_to_the_same_versions():
    release = {str(r) for r, _ in locked("requirements.lock")}
    names = {r.name for r, _ in locked("requirements.lock")}
    assert [str(r) for r, _ in locked("requirements-dev.lock") if r.name in names and str(r) not in release] == []


@pytest.mark.parametrize("kind", [host.LINUX, host.MACOS])
def test_only_setups_own_environment_gets_the_locked_versions(kind, tmp_path, monkeypatch):
    monkeypatch.setattr(host, "kind", lambda: kind)
    py = pythons.Pythons(str(tmp_path), "", "")
    fix = py.pip_fix("-r requirements.txt")
    assert fix.index("-r requirements.lock") < fix.index("|| .venv/bin/python -m pip install -r requirements.txt")
    assert "lock" not in py.pip_fix("mido python-rtmidi")
