# SPDX-License-Identifier: GPL-2.0-or-later
"""Run the ColdFire MAC/MSAC forms used by CDJ-400 MP3 synthesis."""
import os
from pathlib import Path
import re
import struct
import subprocess
import time

import pytest


def test_mac_and_msac(tmp_path):
    root = Path(__file__).resolve().parents[2]
    build = Path(os.environ.get("QEMU_M68K_BUILD", os.path.expanduser("~/qemu-build-m68k")))
    qemu = build / ("qemu-system-m68k.exe" if os.name == "nt" else "qemu-system-m68k")
    if not qemu.is_file():
        pytest.skip("qemu-system-m68k not built")

    # D4=7, D6=3, A0 points to two words to exercise postincrement.
    code = (
        0x7807, 0x7C03, 0x207C, 0, 0x0200,
        0xAC18, 0x4816,  # MAC.L D6,D4,(A0)+,D6,ACC3
        0xA7C0,          # MOVCLR.L ACC3,D0
        0x7C03,
        0xAC18, 0x4916,  # MSAC.L D6,D4,(A0)+,D6,ACC3
        0xA7C1,          # MOVCLR.L ACC3,D1
        0x7C03,
        0xA806, 0x0800,  # MAC.L D6,D4,ACC0
        0xA183,          # MOVE.L ACC0,D3
        0xA806, 0x0900,  # MSAC.L D6,D4,ACC0
        0xA182,          # MOVE.L ACC0,D2
        0x60FE,          # BRA.S to itself
    )
    flash = bytearray(b"\xff") * 0x200000
    struct.pack_into(">II", flash, 0, 0x10018000, 0x100)
    struct.pack_into(f">{len(code)}H", flash, 0x100, *code)
    struct.pack_into(">II", flash, 0x200, 0x12345678, 0x87654321)
    image = tmp_path / "flash.bin"
    image.write_bytes(flash)

    args = [
        str(qemu), "-M", "cdj400", "-display", "none",
        "-serial", "none", "-monitor", "stdio", "-drive",
        f"if=pflash,format=raw,file={image},snapshot=on",
    ]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as proc:
        try:
            time.sleep(0.5)
            log = proc.communicate(b"info registers\nquit\n", timeout=10)[0]
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
    registers = {
        reg.decode(): int(value, 16)
        for reg, value in re.findall(rb"\b([AD][0-7]) = ([a-f0-9]{8})", log)
    }
    assert proc.returncode == 0, log
    assert {reg: registers.get(reg) for reg in ("D0", "D1", "D2", "D3", "A0")} == {
        "D0": 21, "D1": 0xFFFFFFEB, "D2": 0, "D3": 21, "A0": 0x208,
    }
