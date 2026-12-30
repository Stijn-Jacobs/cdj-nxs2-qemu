# SPDX-License-Identifier: GPL-2.0-or-later
"""web/mods.json is written from the mod folders and the profiles by the sites'
builds and is not kept in the repository; the tests read it, so they write it
anew first."""
import subprocess
import sys

from launcher import host

subprocess.run([sys.executable, "-I", *host.module("scripts.web.export_mods")], check=True,
               capture_output=True, timeout=120)
