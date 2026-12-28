# SPDX-License-Identifier: GPL-2.0-or-later
"""What starts release-check: a push to main, a hand, and release.yml once a
release's packages are there -- never the release's tag, which is pushed before
them."""
import os
import subprocess
import sys

import pytest

yaml = pytest.importorskip("yaml")
EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import host  # noqa: E402


def workflow(name):
    with open(os.path.join(EMU, ".github", "workflows", name), encoding="utf-8") as f:
        return yaml.safe_load(f)


def test_a_release_tag_starts_no_check_by_itself():
    on = workflow("release-check.yml")[True]            # YAML 1.1 reads `on` as true
    assert on["push"] == {"branches": ["main"]} and "release" not in on and "workflow_run" not in on


@pytest.mark.parametrize("linux_packages, started", [("1", True), ("0", False)])
def test_the_release_run_starts_the_check_when_it_built_the_linux_package(linux_packages, started):
    bash = host.find_bash()
    if not bash:
        pytest.skip("no bash")
    job = workflow("release.yml")["jobs"]["check"]
    assert job["needs"] == "package" and job["permissions"] == {"actions": "write"}
    fake = 'gh() { if [ "$1" = api ]; then echo %s; else echo "gh $*"; fi; }\n' % linux_packages
    env = dict(os.environ, GITHUB_REPOSITORY="o/r", RUN="123", REF="v9")
    out = subprocess.run([bash, "-ec", fake + job["steps"][0]["run"]], env=env, capture_output=True,
                         text=True, check=True).stdout
    assert ("gh workflow run release-check.yml -R o/r --ref v9 -f package_run=123" in out) == started
