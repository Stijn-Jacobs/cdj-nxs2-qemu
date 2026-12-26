# SPDX-License-Identifier: GPL-2.0-or-later
"""The build scripts on a Mac whose PATH finds macOS's own bash 3.2 first."""
import os
import subprocess
import sys

import pytest

from helpers import path
from launcher import host

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="/bin/bash is 3.2 on macOS only")


@pytest.mark.parametrize("arch, lazy", [("arm64", False), ("arm", True)])
def test_the_stand_in_builds_with_macos_own_bash(tmp_path, arch, lazy):
    zig = tmp_path / "zig"
    zig.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$ARGS"\n')
    zig.chmod(0o755)
    args = tmp_path / "args"
    run = subprocess.run(["/bin/bash", path("linux", "standin", "build.sh"), arch, str(tmp_path / "standin.so")],
                         env=dict(os.environ, PATH="%s:/usr/bin:/bin" % tmp_path, ARGS=str(args)),
                         capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    given = args.read_text().splitlines()
    assert ("-Wl,-z,lazy" in given) == lazy and "" not in given


def test_nested_scripts_get_the_newer_bash_the_launcher_started(tmp_path):
    """The launcher runs build.sh by Homebrew's bash's full path; build.sh runs
    the others as `bash script`."""
    bash = host.find_bash()
    if not bash:
        pytest.skip("no bash 4 or newer here")
    script = tmp_path / "entry.sh"
    script.write_text('. "%s"\nbash -c \'echo "${BASH_VERSINFO[0]}"\'\n' % path("scripts", "cdj_bash.sh"))
    for first in (bash, "/bin/bash"):
        out = subprocess.run([first, str(script)], env=dict(os.environ, PATH="/usr/bin:/bin:" + os.path.dirname(bash)),
                             capture_output=True, text=True)
        assert out.stdout.strip().isdigit() and int(out.stdout) >= 4, (first, out.stdout, out.stderr)
