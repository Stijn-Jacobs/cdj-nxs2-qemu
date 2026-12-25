# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/cache_check.py: which players have a chip file, and how a report
of the cache model is judged."""
import configparser
import os

import pytest

from launcher import cache_check, model, release_check
from launcher.layout import Layout

HEAD = "chip SH7724\nccr 0x00000105 (instruction cache on, operand cache on)\n"


def test_every_named_chip_file_is_there_and_whole():
    lay = Layout()
    named = [m for m in map(model.load, model.list_models()) if m.main_cache]
    assert [m.id for m in named] == ["cdj2000nxs2"]
    for m in named:
        chip = configparser.ConfigParser()
        assert chip.read(os.path.join(cache_check.folder(lay), m.main_cache + ".ini"), encoding="utf-8")
        for cache in ("instruction cache", "operand cache"):
            size, ways, line = (chip.getint(cache, k) for k in ("bytes", "ways", "line"))
            assert size % (ways * line) == 0 and line == 32
        assert int(chip["registers"]["ccr"], 0) == 0xFF00001C
        assert len(chip["dma"]["channels"].split(";")) == 12


@pytest.mark.parametrize("text, want", [
    (HEAD + "findings 0\n", ("pass", "no difference")),
    (HEAD, ("FAIL", "the report is cut off")),
    (HEAD + "WARNING: x\nfindings 0\n", ("FAIL", "x")),
    (HEAD + "finding stale-code pc=0x88001000 addr=0x08001000 count=3 chip=00 qemu=01\nfindings 1\n",
     ("FAIL", "1 place where the chip would differ: stale-code at 0x88001000")),
])
def test_a_report_is_judged(tmp_path, text, want):
    report = tmp_path / "r.txt"
    report.write_text(text)
    assert cache_check.judge(str(report)) == want


def test_no_report_is_a_failure(tmp_path):
    assert cache_check.judge(str(tmp_path / "none"))[0] == "FAIL"


def test_a_player_without_a_chip_file_is_skipped():
    assert "no cache description" in cache_check.unavailable(Layout(), model.load("cdj350"))


def test_keys_are_held_longer_and_bounds_grow():
    spec = dict(release_check.DEFAULT_SPEC, slow=1, hold_s=0.3, steps=[{"name": "a", "hold_s": 3}, {"name": "b"}])
    got = cache_check.slow(spec)
    assert got["slow"] == cache_check.SLOWER and got["hold_s"] == 0.3 * cache_check.SLOWER
    assert got["steps"] == [{"name": "a", "hold_s": 3 * cache_check.SLOWER}, {"name": "b"}]
