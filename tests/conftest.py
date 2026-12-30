# SPDX-License-Identifier: GPL-2.0-or-later
"""Make the tools importable the way they import each other: by full name from
the emulator folder. modtools/, the set recorder and the DSP module's generator
(hw/dj/c6x/tools) import their own modules by bare name, so their folders are
on sys.path as well.
"""
import os
import sys

import filelock
import pytest

TESTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS)

for sub in ("hw/dj/c6x/tools", "mods/set_recorder", "mods/set_recorder/daw", "modtools"):
    path = os.path.join(ROOT, *sub.split("/"))
    if path not in sys.path:
        sys.path.insert(0, path)
# The tests import each other by bare name, across the folders they are kept in.
for folder in [TESTS] + [os.path.join(TESTS, d) for d in sorted(os.listdir(TESTS))
                         if os.path.isdir(os.path.join(TESTS, d)) and not d.startswith(("_", "."))]:
    if folder not in sys.path:
        sys.path.insert(0, folder)
# The packages (scripts.firmware, players.<model>) are imported by full name;
# in front, as tests/ has folders of the same names.
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from fence import Fence, empty_home, fenced  # noqa: E402, F401

XDJ700_UPD = os.path.join(ROOT, "..", "fw", "crossmodel", "XDJ700_v115", "XDJ700.UPD")


def pytest_configure(config):
    config.fence = Fence()
    sys.addaudithook(config.fence.watch)


@pytest.fixture(autouse=True, scope="session")
def ports_dir(tmp_path_factory):
    """The ports players reserve (scripts/run/cdj_ports.py), out of the way of
    those that run on this computer and of the other workers."""
    os.environ["CDJ_PORTS_DIR"] = str(tmp_path_factory.mktemp("ports"))


@pytest.fixture(autouse=True)
def no_ports_held():
    yield
    from scripts.run import cdj_ports
    cdj_ports.forget()
    os.environ.pop(cdj_ports.OWNER, None)


@pytest.fixture
def synthetic_main(monkeypatch):
    """A made-up MAIN image has no tasks to walk from; give the validator an
    empty boot-critical set instead."""
    import bootcrit
    monkeypatch.setattr(bootcrit, "closure",
                        lambda img, base=0, every_task=False, byteorder="<": bootcrit.Closure([], {}, 0, {"UpDtae_TASK": 0}, []))


@pytest.fixture(scope="session")
def xdj700_main():
    """The unpacked MAIN of the XDJ-700 v1.15 update."""
    import modelfw
    from firmware.formats import upd
    from firmware.formats.sections import decode_main
    if not os.path.exists(XDJ700_UPD):
        pytest.skip("XDJ700.UPD 1.15 not present")
    with open(XDJ700_UPD, "rb") as f:
        data = f.read()
    _, _, _, image = decode_main(upd.section(data, 1), modelfw.load("xdj700").main_off,
                                        verify=False)
    return bytes(image)


@pytest.fixture(scope="session")
def built_once(tmp_path_factory):
    """build(name, make) -> the file make(path) wrote, made once per run and
    shared by every xdist worker: patching a real update takes minutes, too
    long to repeat in each worker whose tests need it."""
    root = tmp_path_factory.getbasetemp()
    if os.environ.get("PYTEST_XDIST_WORKER"):
        root = root.parent

    def build(name, make):
        out = root / name
        with filelock.FileLock(str(out) + ".lock"):
            if not out.exists():
                part = root / ("part-" + name)
                make(part)
                part.replace(out)
        return out
    return build


@pytest.fixture
def xdj700_track_filter(built_once):
    """The XDJ-700 v1.15 update patched with the track_filter cave mod."""
    from helpers import run_script

    def make(out):
        r = run_script("modtools/patch_update.py", "--model", "xdj700", XDJ700_UPD, out, "track_filter")
        assert r.returncode == 0, r.stdout[-2000:] + r.stderr
    return built_once("xdj700-track_filter.UPD", make)
