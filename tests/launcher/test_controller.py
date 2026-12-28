# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/controller.py: the controller's bridge beside a player."""
import sys

import pytest

from launcher import controller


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
