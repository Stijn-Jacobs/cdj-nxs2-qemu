# SPDX-License-Identifier: GPL-2.0-or-later
"""What the launcher runs beside a player whose set is recorded (launcher/beside.py)."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from launcher.chain import say  # noqa: E402
from recorder import network, players, program, setfolder  # noqa: E402


def check(folder):
    """Why --record cannot have that folder, or ""."""
    return setfolder.folder_problem(folder)


def prepare(start):
    if players.load(start.player.id)["from"] == "program":
        # Without a window of its own or a controller nothing can press the key.
        return program.Program(start) if start.option or start.panel else None
    problem = network.Network.problem(start)
    if problem:
        say(problem + "; starting without recording")
        return None
    return network.Network(start)
