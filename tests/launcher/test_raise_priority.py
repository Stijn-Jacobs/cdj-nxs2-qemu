# SPDX-License-Identifier: GPL-2.0-or-later
"""The Windows priority class of a player's programs: the mixer DSP's runner gets
the QEMUs' class, and PRIO=Normal leaves everything alone."""
import os
import shutil
import subprocess
import sys

import pytest

from launcher import rig

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "run", "raise_priority.ps1")
SYSTEM32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows priority classes")
@pytest.mark.parametrize("name", ["c6747run.exe", "qemu-system-aarch64.exe"])
def test_a_players_programs_get_the_class(tmp_path, name):
    # PING under the program's name: the script goes by the name only.
    program = tmp_path / name
    shutil.copy(os.path.join(SYSTEM32, "PING.EXE"), program)
    child = subprocess.Popen([str(program), "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL)
    try:
        done = subprocess.run([os.path.join(SYSTEM32, "WindowsPowerShell", "v1.0", "powershell.exe"), "-NoProfile",
                               "-ExecutionPolicy", "Bypass", "-File", SCRIPT, "-Seconds", "1"],
                              capture_output=True, text=True, timeout=60)
        assert child.poll() is None
        assert "prio AboveNormal %s %d" % (os.path.splitext(name)[0], child.pid) in done.stdout
    finally:
        child.kill()
        child.wait()


@pytest.mark.parametrize("env, starts", [({"PRIO": "Normal"}, 0), ({"PRIO": "High"}, 1), ({}, 1)])
def test_prio_is_obeyed(monkeypatch, tmp_path, env, starts):
    class Lay:
        tmp = run = str(tmp_path)

    calls = []
    monkeypatch.setattr(rig.host, "is_windows", lambda: True)
    monkeypatch.setattr(rig.subprocess, "Popen", lambda argv, **_: calls.append(argv))
    rig.raise_priority(Lay, env, "deck")
    assert len(calls) == starts
    if starts:
        assert calls[0][-4:] == ["-Class", env.get("PRIO", "AboveNormal"), "-Parent", str(os.getpid())]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows priority classes")
def test_the_helper_ends_with_its_launcher():
    """Another player's QEMU kept it going, so starts in a row left one helper each, looking every 2 s."""
    powershell = os.path.join(SYSTEM32, "WindowsPowerShell", "v1.0", "powershell.exe")
    launcher = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    helper = subprocess.Popen([powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", SCRIPT,
                               "-Parent", str(launcher.pid)], stdout=subprocess.DEVNULL)
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            helper.wait(6)
        launcher.kill()
        launcher.wait()
        assert helper.wait(20) == 0
    finally:
        for p in (launcher, helper):
            p.kill()
