# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/controller.py: the controller's bridge beside a player."""
import sys
from types import SimpleNamespace

import pytest

from launcher import controller, host, model, pythons, start
from launcher.console import Console
from launcher.setup import Options, Setup
from midi import backend


def bridge(tmp_path, code):
    return controller.Bridge([sys.executable, "-u", "-c", code], str(tmp_path))


@pytest.mark.parametrize("code, why", [
    ("import sys; print('binding:'); sys.exit('no MIDI input matching X')", "no MIDI input matching X"),
    ("import sys; sys.exit(3)", "it said nothing")])
def test_a_bridge_that_ends_by_itself_is_said(tmp_path, capsys, code, why):
    bridge(tmp_path, code).watch.join(30)
    out = capsys.readouterr().out
    assert "the player goes on without it: " + why in out and "logs/bridge.log" in out


def test_a_bridge_that_was_stopped_or_ended_well_is_not(tmp_path, capsys):
    stopped = bridge(tmp_path, "import time; time.sleep(60)")
    stopped.terminate()
    stopped.watch.join(30)
    bridge(tmp_path, "print('stopped')").watch.join(30)
    assert capsys.readouterr().out == ""


def test_a_midi_library_windows_cannot_load_is_said_and_no_controller_is_started(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(host, "is_windows", lambda: True)
    # A Python whose rtmidi fails as Microsoft's missing DLL makes it fail.
    (tmp_path / "rtmidi.py").write_text("raise ImportError('DLL load failed while importing _rtmidi: no such module')")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setattr(start, "_python_cmd", lambda *a: [sys.executable])
    c = {"CDJ_MIDI_PYTHON": "", "CDJ_CONTROLLER": "roland-dj-202"}
    lay = SimpleNamespace(packaged=False)
    assert start._midi_python(lay, c) == []
    assert "https://learn.microsoft.com/" in capsys.readouterr().out
    (tmp_path / "rtmidi.py").write_text("")
    assert start._midi_python(lay, c) == [sys.executable]


def test_setup_says_what_the_midi_library_lacks_instead_of_a_pip_command(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(host, "is_windows", lambda: True)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    (tmp_path / "mido.py").write_text("")
    s = Setup(Options())
    s.con, s.model = Console(dry=False, interactive=False), model.load("cdj900nxs")
    s.platform, s.py = host.WINDOWS, pythons.Pythons.__new__(pythons.Pythons)
    s.py.windows_pythons, s.py.py_launcher = [sys.executable], ""

    def said(rtmidi):
        (tmp_path / "rtmidi.py").write_text(rtmidi)
        s.check_midi_python("no Python for Windows")
        return capsys.readouterr().out
    out = said("raise ImportError('DLL load failed while importing _rtmidi: no such module')")
    assert backend.NEEDS_RUNTIME in " ".join(out.split()) and "pip install" not in out
    assert s.midi_fix == backend.NEEDS_RUNTIME and not s.py_midi
    out = said("raise ImportError('No module named rtmidi')")
    assert "mido python-rtmidi" in out and "pip install" in out and "learn.microsoft.com" not in out
    assert "Python for a MIDI controller" in said("") and s.py_midi == sys.executable


def test_only_the_midi_librarys_own_failure_is_put_in_a_sentence(monkeypatch):
    def fails(error):
        def main():
            raise error
        return main
    assert backend.run(lambda: 0) == 0
    with pytest.raises(SystemExit, match="pip install mido python-rtmidi"):
        backend.run(fails(ModuleNotFoundError("No module named 'rtmidi'")))
    monkeypatch.setattr(backend.sys, "platform", "win32")
    with pytest.raises(SystemExit, match="Visual C\\+\\+ runtime"):
        backend.run(fails(ImportError("DLL load failed while importing _rtmidi")))
    with pytest.raises(ImportError):
        backend.run(fails(ImportError("No module named 'something'")))
