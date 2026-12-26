# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/boot_main.py: the command line of a MAIN board on its own, and
the list of regions its log says are missing."""

import os
import sys
from types import SimpleNamespace

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import boot_main, host, model  # noqa: E402
from launcher.layout import Layout  # noqa: E402


@pytest.fixture
def boot(tmp_path, monkeypatch):
    """command() of a model whose images are in tmp_path."""
    monkeypatch.setattr(model, "extract_dir", lambda lay, m: str(tmp_path))
    monkeypatch.setattr(boot_main, "_monsock", lambda lay: SimpleNamespace(spec=lambda mon: "MON"))
    (tmp_path / "main_unpacked.bin").write_bytes(b"\0")
    return lambda name, **env: boot_main.command(Layout(), model.load(name), dict(env, MAIN_QEMU="q"), "mon")


def test_a_kernel_model_boots_its_unpacked_main(boot, tmp_path):
    argv = boot("cdj2000", ICOUNT="shift=2", MAIN_ARGS="-device x,y=1")
    assert argv == ["q", "-M", "cdj2000", "-kernel", host.native(str(tmp_path / "main_unpacked.bin")), "-nographic",
                    "-d", "unimp,guest_errors", "-icount", "shift=2", "-device", "x,y=1", "-monitor", "MON"]


def test_a_flash_model_resets_into_its_flash(boot, tmp_path):
    m = model.load("cdj400")
    drive = "if=pflash,format=raw,file=%s,snapshot=on"
    argv = boot("cdj400")
    assert "-kernel" not in argv
    assert argv[argv.index("-drive") + 1] == drive % host.native(str(tmp_path / m.main_flash))
    argv = boot("cdj400", MAIN_BOOT="kernel", FLASH="other.bin")
    assert "-kernel" in argv and argv[argv.index("-drive") + 1] == drive % host.native("other.bin")


def test_without_the_firmware_it_says_how_to_get_it(boot, tmp_path, capsys):
    os.remove(tmp_path / "main_unpacked.bin")
    assert boot("cdj2000") is None
    assert "prepare_firmware.sh --model cdj2000" in capsys.readouterr().err


def test_a_linux_player_has_no_main_board(monkeypatch, capsys):
    monkeypatch.setenv("CDJ_MODEL", "xdjaz")
    assert boot_main.main(["zbm"]) == 1
    assert "no MAIN board" in capsys.readouterr().err


@pytest.mark.skipif(os.name == "nt", reason="the stand-in QEMU is a shell script")
def test_the_regions_it_touched_are_counted(tmp_path, monkeypatch, capsys):
    (tmp_path / "main_unpacked.bin").write_bytes(b"\0")
    monkeypatch.setattr(model, "extract_dir", lambda lay, m: str(tmp_path))
    monkeypatch.setattr(host, "rig_tmp", lambda: str(tmp_path))
    qemu = tmp_path / "qemu"
    qemu.write_text("#!/bin/sh\necho 'sh7763.wdt: unimplemented device read (size 4)'\n"
                    "echo 'sh7763.gpio: unimplemented device write (size 2)'\n"
                    "echo 'sh7763.wdt: unimplemented device read (size 2)'\necho other\n")
    qemu.chmod(0o755)
    for k, v in {"CDJ_MODEL": "cdj2000", "MAIN_QEMU": str(qemu), "LOGDIR": str(tmp_path)}.items():
        monkeypatch.setenv(k, v)
    assert boot_main.main(["zbm", "20"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert [line.split(None, 1) for line in out[2:]] == [["2", "sh7763.wdt: unimplemented device read"],
                                                         ["1", "sh7763.gpio: unimplemented device write"]]
    assert (tmp_path / "zbm.main.log").exists()
