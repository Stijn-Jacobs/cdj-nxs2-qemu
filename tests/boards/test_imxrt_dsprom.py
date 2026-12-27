# SPDX-License-Identifier: GPL-2.0-or-later
"""The DSP boot ROM the i.MX RT machine answers as (hw/dj/imxrt/imxrt_dsprom.c),
against a boot loader played here: the acknowledgements between a master's
transfers, the CRC of each request, the start and what a wrong word does. Skips
when there is no C compiler."""
import os
import shutil
import struct
import subprocess

import pytest

from helpers import path

MAIN = r"""
#include <stdio.h>
#include "imxrt_dsprom.h"

/* Clocks the bytes of argv[2] through the ROM of the flash in argv[1]; writes
 * what came back, then a byte that says whether the DSP has started. */
int main(int argc, char **argv)
{
    static uint8_t flash[1 << 16], wire[1 << 16];
    imxrt_dsprom rom;
    size_t len, n;
    FILE *f = fopen(argv[1], "rb");

    len = fread(flash, 1, sizeof(flash), f);
    fclose(f);
    if (imxrt_dsprom_init(&rom, flash, len))
        return 1;
    f = fopen(argv[2], "rb");
    n = fread(wire, 1, sizeof(wire), f);
    fclose(f);
    f = fopen(argv[3], "wb");
    for (size_t i = 0; i < n; i++)
        fputc(imxrt_dsprom_clock(&rom, wire[i]), f);
    fputc(imxrt_dsprom_started(&rom), f);
    fclose(f);
    return 0;
}
"""

SECTION = bytes(range(1, 11))       # ten bytes, sent as twelve
CRC = 0x1D9AF9C7


def op(n):
    return 0x58535900 | n


def script():
    """An AIS: a function call with two arguments, a register set, a CRC of
    each loaded section, the jump."""
    words = [0x41504954, op(0x0D), 0x00020000, 1, 2, op(0x07), 0x20, 0x01C14120, 5, 0, op(0x03),
             op(0x01), 0x11800000, len(SECTION)]
    return (struct.pack("<%dI" % len(words), *words) + SECTION + bytes(2)
            + struct.pack("<5I", op(0x02), CRC, 0xFFFFFFEC, op(0x06), 0x11820860))


def halves(value):
    """A 32-bit value on the wire: 16-bit words, high byte first, low half first."""
    return struct.pack(">HH", value & 0xFFFF, value >> 16)


class Loader:
    """What the firmware's boot loader clocks out, and what it wants back."""

    def __init__(self):
        self.out, self.want = b"", b""

    def send(self, data):
        self.out += data
        self.want += bytes(len(data))

    def read(self, data):
        self.out += b"\xff" * len(data)
        self.want += data

    def boot(self, count=2, crc=CRC):
        self.send(b"\x58\x53")
        self.read(b"\x52\x53")
        self.send(halves(0x5853590B))
        self.read(halves(0x5253590B))
        for number in [count, *range(1, count + 1)]:
            self.send(halves(number))
            self.read(halves(number))
        ais, at = script(), 4
        for size in (12, 16, 0, 20, None, 4):
            code = struct.unpack_from("<I", ais, at)[0]
            self.send(halves(code))
            self.read(halves(code & 0xFFFFFF | 0x52000000))
            if size is None:
                self.read(halves(crc))
                size = 8
            else:
                self.send(b"".join(halves(w) for w in struct.unpack_from("<%dI" % (size // 4), ais, at + 4)))
            at += 4 + size
        assert at == len(ais)
        return self


@pytest.fixture(scope="module")
def tool(tmp_path_factory):
    cc = shutil.which("gcc") or shutil.which("cc")
    if not cc:
        pytest.skip("no C compiler")
    folder = tmp_path_factory.mktemp("dsprom")
    main, exe = folder / "main.c", str(folder / "dsprom")
    main.write_text(MAIN)
    subprocess.run([cc, "-O1", "-Wall", "-Werror", "-I", path("hw", "dj", "imxrt"), "-o", exe, str(main),
                    path("hw", "dj", "imxrt", "imxrt_dsprom.c")], check=True)
    return exe


def clocked(tool, tmp_path, flash, wire):
    """(what came back, whether the DSP started), or None without a script."""
    names = [str(tmp_path / n) for n in ("flash", "wire", "back")]
    for name, data in zip(names, (flash, wire)):
        with open(name, "wb") as f:
            f.write(data)
    if subprocess.run([tool, *names]).returncode:
        return None
    with open(names[2], "rb") as f:
        back = f.read()
    return back[:-1], bool(back[-1])


def test_a_whole_boot_gets_every_answer_and_starts_the_dsp(tool, tmp_path):
    loader = Loader().boot()
    # The magic's word in code that looks for it is no script.
    flash = b"\xff" * 0x100 + struct.pack("<2I", 0x41504954, 0) + b"\xff" * 0x100 + script() + b"\xff" * 64
    back, started = clocked(tool, tmp_path, flash, loader.out)
    assert back == loader.want and started
    assert not clocked(tool, tmp_path, flash, loader.out[:-1])[1]


def test_the_started_dsp_answers_nothing_itself(tool, tmp_path):
    loader = Loader().boot()
    loader.send(b"\x58\x53" * 4)
    assert clocked(tool, tmp_path, script(), loader.out) == (loader.want, True)


def test_a_command_that_is_not_the_scripts_next_is_not_acknowledged(tool, tmp_path):
    loader = Loader().boot()
    first = loader.out.index(halves(op(0x0D)))
    wrong = loader.out[:first] + halves(op(0x01)) + loader.out[first + 4:]
    back, started = clocked(tool, tmp_path, script(), wrong)
    assert back[:first + 4] == loader.want[:first + 4] and not any(back[first + 4:]) and not started


def test_a_flash_without_a_script_is_refused(tool, tmp_path):
    assert clocked(tool, tmp_path, b"\xff" * 0x1000, b"") is None
    assert os.path.exists(tool)
