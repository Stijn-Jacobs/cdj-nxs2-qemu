# SPDX-License-Identifier: GPL-2.0-or-later
"""What to say when python-rtmidi, which opens the MIDI devices for mido, is
not there or does not load. mido imports it at the first question about a port."""
import sys

NOT_THERE = "python-rtmidi is missing:  python -m pip install mido python-rtmidi"
# The python-rtmidi that pip installs on Windows is linked with MSVCP140.dll,
# which neither Windows nor Python brings.
NEEDS_RUNTIME = ("the MIDI library does not load, because this computer lacks Microsoft's Visual C++ runtime: install the X64 "
                 "one from https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist and start again")


def why(error):
    """One sentence for the ImportError, None when it is not python-rtmidi's."""
    if "rtmidi" not in str(error):
        return None
    if isinstance(error, ModuleNotFoundError):
        return NOT_THERE
    if sys.platform == "win32":
        return NEEDS_RUNTIME
    return "the MIDI library does not load: %s" % error


def run(main):
    """main(), and its answer; a python-rtmidi that fails is one sentence, not a traceback."""
    try:
        return main()
    except ImportError as e:
        said = why(e)
        if not said:
            raise
        sys.exit(said)
