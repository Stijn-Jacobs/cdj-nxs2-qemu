# SPDX-License-Identifier: GPL-2.0-or-later
"""The MINGW64 packages of a Windows build: the table is complete by itself, the script installs exactly its files, and
nothing asks pacman's lists for one again (MSYS2 takes them out of those one by one)."""
import hashlib
import os
import re
import subprocess

import pytest

from helpers import path
from launcher import host, prerequisites

SCRIPT = path("scripts", "build", "msys2_packages.sh")


def table():
    with open(path("scripts", "build", "msys2_packages.txt"), encoding="utf-8") as f:
        return [line.split() for line in f if not line.startswith("#")]


def test_every_package_has_a_version_and_a_hash_and_all_it_needs_is_there():
    rows = table()
    names = [r[0] for r in rows]
    assert names == sorted(set(names)) and all(len(r) == 4 for r in rows)
    for name, version, sha256, needs in rows:
        assert re.fullmatch(r"[\w.~+]+-\d+(\.\d+)?", version) and re.fullmatch("[0-9a-f]{64}", sha256), name
        assert needs == "-" or set(needs.split(",")) <= set(names) - {name}, name


@pytest.mark.parametrize("together", [("gcc", "libgcc", "libstdc++", "cc-libs"),
                                      ("crt", "headers", "winpthreads", "libwinpthread"),
                                      ("gtk3", "gtk-update-icon-cache"), ("tcl", "tk")])
def test_packages_made_from_one_source_have_one_version(together):
    versions = {r[0]: r[1] for r in table()}
    assert len({versions[n] for n in together}) == 1


def test_all_that_setup_asks_for_is_in_the_table_or_in_msys2s_own_list():
    assert set(prerequisites.MINGW.values()) | {"python-pillow"} <= {r[0] for r in table()}
    with open(SCRIPT, encoding="utf-8") as f:
        msys = set(re.search(r'^MSYS_PACKAGES="(.*)"$', f.read(), re.M)[1].split())
    tools = ["make", "flex", "bison", "git", "patch", "diff"] + prerequisites.GUEST_TOOLS[host.WINDOWS]
    assert set(prerequisites.packages_for(host.WINDOWS, tools)) <= msys
    with open(path("linux", "kernel", "build_kernel.sh"), encoding="utf-8") as f:
        assert set(re.search(r'windows\) install="pacman -S --needed (.*?)"', f.read())[1].split()) <= msys


def test_nothing_takes_a_mingw_package_from_pacmans_lists():
    """By its full name, which is what a list knows it by. msys2_packages.sh puts the name together for a file."""
    bare = re.compile(r"mingw-w64-(ucrt-|clang-)?x86_64-[\w{$*]|\bpacboy\b")
    found = []
    for top in ("", ".github", "scripts", "launcher", "docs", "linux", "midi", "app", "hw", "mods", "modtools"):
        for folder, subs, files in os.walk(path(top) if top else path()):
            if not top:
                subs[:] = []
            subs[:] = [d for d in subs if d not in ("__pycache__", "node_modules")]
            for name in files:
                if name.endswith((".yml", ".yaml", ".sh", ".py", ".md", ".txt", ".toml", "Makefile", ".mk")):
                    with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as f:
                        found += ["%s:%d: %s" % (os.path.join(folder, name), n, line.strip())
                                  for n, line in enumerate(f, 1) if bare.search(line)]
    assert not found, "take these with scripts/build/msys2_packages.sh:\n" + "\n".join(found)


FAKES = """
curl() {{ local out= url=; while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift ;; --retry*) shift ;; -*) ;; *) url="$1" ;; esac; shift; done
    echo "get $url" >> log; case "$url" in {gone}) return 22 ;; https://bad/*) printf 'other' > "$out" ;; *) printf 'file' > "$out" ;; esac; }}
pacman() {{ case "$1" in -Q) case "$2" in {installed}) echo "$2 {have}" ;; *) return 1 ;; esac ;; *) shift; echo "pacman $(for a; do basename -- "$a"; done | tr '\\n' ' ')" >> log ;; esac; }}
vercmp() {{ [ "$1" = "$2" ] && echo 0 || {{ [ "$1" = 9-1 ] && echo 1 || echo -1; }}; }}
"""


def run(tmp_path, *names, gone="none", installed="none", have="", servers="https://one https://two"):
    """The script with a small table and stand-ins for curl, pacman and vercmp: (exit code, what it did, what it said)."""
    bash = host.find_bash()
    if not bash:
        pytest.skip("no bash")
    good = hashlib.sha256(b"file").hexdigest()
    (tmp_path / "msys2_packages.txt").write_text(
        "# a table\napp 2-1 %s base,lib\nbase 1-1 %s -\nlib 3-1 %s base\nother 1-1 %s -\n" % ((good,) * 4), encoding="utf-8", newline="\n")
    with open(SCRIPT, encoding="utf-8") as f:
        text = f.read()
    (tmp_path / "s.sh").write_text(text.replace("set -euo pipefail\n", "set -euo pipefail\n" + FAKES.format(
        gone=gone, installed=installed, have=have), 1), encoding="utf-8", newline="\n")
    env = dict(os.environ, MSYS2_SERVERS=servers, MSYS2_CACHE="cache")
    r = subprocess.run([bash, "s.sh", "--yes", *names], cwd=tmp_path, env=env, capture_output=True, text=True)
    log = tmp_path / "log"
    return r.returncode, [x.rstrip() for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else [], r.stdout + r.stderr


FILE = "mingw-w64-x86_64-%s-any.pkg.tar.zst"


def test_a_package_is_installed_with_all_it_needs_in_one_go(tmp_path):
    code, did, said = run(tmp_path, "app")
    assert code == 0, said
    assert did == ["get https://one/" + FILE % f for f in ("app-2-1", "base-1-1", "lib-3-1")] + [
        "pacman --noconfirm " + " ".join(FILE % f for f in ("app-2-1", "base-1-1", "lib-3-1"))]


@pytest.mark.parametrize("have, taken", [("1-1", False), ("9-1", False), ("0-1", True)])
def test_one_that_is_there_in_this_or_a_newer_version_stays(tmp_path, have, taken):
    code, did, said = run(tmp_path, "lib", installed="*-base", have=have)
    assert code == 0 and any("base" in d for d in did) == taken, said


def test_the_second_server_is_asked_when_the_first_has_lost_or_changed_a_file(tmp_path):
    code, did, said = run(tmp_path, "base", gone="https://one/*")
    assert code == 0 and did[:2] == ["get https://%s/" % s + FILE % "base-1-1" for s in ("one", "two")], said
    (tmp_path / "b").mkdir()
    code, did, said = run(tmp_path / "b", "base", servers="https://bad https://two")
    assert code == 0 and "SHA-256 differs" in said and did[-1].startswith("pacman")


def test_a_lost_package_is_named_and_nothing_is_installed(tmp_path):
    code, did, said = run(tmp_path, "app", gone="*lib*")
    assert code == 1 and "GONE: " + FILE % "lib-3-1" in said and not any(d.startswith("pacman") for d in did)
