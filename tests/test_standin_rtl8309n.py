# SPDX-License-Identifier: GPL-2.0-or-later
"""The XDJ-XZ's LINK switch (linux/standin/kinds/rtl8309n.c) on its own row, as
the player's driver reads it (rbp v1.26: rtl8309n_phyReg_get and
rtl8309n_reg_get select a page in PHY 8 register 31, read, and put 0x7fff
back). Built on the host from tests/standin_rtl8309n.c; the row's interface is
the host's loopback, which every Linux host has."""
import os
import shutil
import subprocess
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from linux import image  # noqa: E402

CC = shutil.which("gcc") or shutil.which("cc")
LINK = 0x0004


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    if not CC or not sys.platform.startswith("linux"):
        pytest.skip("no C compiler, or no /sys/class/net")
    out = str(tmp_path_factory.mktemp("standin") / "standin_rtl8309n")
    subprocess.run([CC, "-O1", "-Wall", "-o", out, os.path.join(EMU, "tests", "standin_rtl8309n.c")], check=True)
    return out


def run(runner, steps, interface="lo"):
    row = image.standin_table(image.family_dir("imx6-pdj"), ["rtl8309n"]).strip().replace(" eth0 ", " %s " % interface)
    out = subprocess.run([runner], input="\n".join(["row " + row] + steps) + "\n",
                         capture_output=True, text=True, check=True).stdout
    return out.split()


def bmsr(runner, port, interface="lo"):
    """The driver's link read: PHY page, BMSR twice (the link bit latches low), page back."""
    out = run(runner, ["w 8 31 0x8000", f"r {port} 1", f"r {port} 1", "w 8 31 0x7fff", "r 8 31"], interface)
    assert out[2] == "7fff"
    return int(out[1], 16)


def test_the_cabled_port_has_link_and_the_others_do_not(runner):
    assert bmsr(runner, 0) & LINK
    assert not bmsr(runner, 2) & LINK
    assert not bmsr(runner, 4) & LINK


def test_without_the_network_card_no_port_has_link(runner):
    assert not bmsr(runner, 0, interface="cdjnone0") & LINK


def test_mac_page_registers_keep_what_is_written(runner):
    out = run(runner, ["w 8 31 0x0003", "w 2 17 0x1234", "r 2 17", "w 8 31 0x0004", "r 2 17"])
    assert out == ["1234", "0000"]


def test_an_address_past_the_switch_fails(runner):
    assert run(runner, ["r 9 1"]) == ["err"]
