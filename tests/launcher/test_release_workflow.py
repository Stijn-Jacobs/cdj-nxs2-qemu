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


def test_no_package_is_built_on_a_schedule_only_the_windows_files_are_asked_for():
    assert "schedule" not in workflow("release.yml")[True]
    weekly = workflow("windows-packages.yml")
    assert len(weekly[True]["schedule"]) == 1 and weekly[True]["schedule"][0]["cron"].endswith("* * 1")
    assert weekly["jobs"]["check"]["steps"][-1]["run"] == "bash scripts/build/msys2_packages.sh --check"


@pytest.mark.parametrize("with_linux, found", [("22", "run=22"), ("none", "run=")])
def test_a_check_passes_over_a_run_that_built_no_linux_package(tmp_path, with_linux, found):
    bash = host.find_bash()
    if not bash:
        pytest.skip("no bash")
    with open(os.path.join(EMU, ".github", "actions", "find-package", "action.yml"), encoding="utf-8") as f:
        step = yaml.safe_load(f)["runs"]["steps"][0]
    fake = ('gh() { if [ "$1" = run ]; then printf "33\\n22\\n"; else case "$2" in */runs/%s/jobs*) echo 1 ;; *) echo 0 ;; esac; fi; }\n'
            % with_linux)
    env = dict(os.environ, GITHUB_REPOSITORY="o/r", GITHUB_SHA="abc", GITHUB_EVENT_NAME="push", GITHUB_REF_TYPE="branch",
               GITHUB_OUTPUT="out", GIVEN="", SAME="")
    subprocess.run([bash, "-eo", "pipefail", "-c", fake + step["run"]], env=env, cwd=tmp_path, check=True, capture_output=True)
    assert (tmp_path / "out").read_text(encoding="utf-8").strip() == found
