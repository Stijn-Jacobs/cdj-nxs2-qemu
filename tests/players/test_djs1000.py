# SPDX-License-Identifier: GPL-2.0-or-later
"""The DJS-1000 as the Linux lane runs it: its profile, the squashfs images
its update carries /usr in, its stand-in rows and the X server its start
script brings up."""
import base64
import os
import stat
import sys
from xml.etree import ElementTree

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from launcher import model  # noqa: E402
from linux import image  # noqa: E402
from linux.unpack import squashfs  # noqa: E402
from helpers import cpio_entries  # noqa: E402

# mksquashfs 4.7 -comp gzip -b 4096 of bin/hello (a fragment only), bin/null
# (char 1,3), lib/empty/, lib/libbig.so (10000 bytes: two blocks and a
# fragment) and the link lib/libbig.so.1, cut at its bytes_used.
SFS = base64.b64decode("".join([
    "aHNxcwgAAAAAAAAAABAAAAEAAAABAAwAwAIBAAQAAADlAAAAAAAAAB8FAAAAAAAAFwUAAAAAAAD///////////4DAAAAAAAAdAQA",
    "AAAAAADkBAAAAAAAAAkFAAAAAAAAeNpjYOcTlVHWMrSwd/MNiU7KLCiva+2ZPGvhivXb9h45fenmg+fvvjJy8IvJqmgbWTq4+4XG",
    "JGcVVtS39U6ZvWjlhu37jp65fOvhi/ffmDgFxOVUdYytHD38w2JTsosqG9r7ps5ZvGrjjv3Hzl65/ejlh+/MXIIS8mq6JtZOngHh",
    "cak5xVWNHf3T5i5ZvWnngePnrt55/OrjDxZuIUkFdT1TG2evwIj4tNyS6qbOCdPnLV2zedfBE+ev3X3y+tNPVh5hKUUNfTNbF++g",
    "yIT0vNKa5q6JM+YvW7tl96GTF67fe/rm8y82XhFpJU0DcztXn+CoxIz8stqW7kkzFyxft3XP4VMXb9x/9vYLw6jXR70+6vVRr496",
    "fdTro14f9fqo10e9Pur1Ua+Pen3U6yPF6wAmV8zGeNqzcvTwD4tNyS6qbGjvmzpn8aqNO/YfO3vl9qOXH74zcwlKyKvpmlg7eQaE",
    "x6XmFFc1dvRPm7tk9aadB46fu3rn8auPP1i4hSQV1PVMbZy9AiPi03JLqps6J0yft3TN5l0HT5y/dvfJ608/WXmEpRQ19M1sXbyD",
    "IhPS80prmrsmzpi/bO2W3YdOXrh+7+mbz7/YeEWklTQNzO1cfYKjEjPyy2pbuifNXLB83dY9h09dvHH/2dsvDOx8ojLKWoYW9m6+",
    "IdFJmQXlda09k2ctXLF+294jpy/dfPD83VdGDn4xWRVtI0sHd7/QmOSswor6tt4psxet3LB939Ezl289fPH+GxOngLicqo6x1ajX",
    "R70+6vVRr496fdTro14f9fqo10e9Pur1Ua+Pen3U6yPF6wBGFc82eNorqW7qnDB93tI1m3cdPHH+2t0nrz/9ZOURllLU0DezdfEO",
    "ikxIzyutae6aOGP+srVbdh86eeH6vadvPv9i4xWRVtI0MLdz9QmOSszIL6tt6Z40c8HydVv3HD518cb9Z2+/MLDzicooaxla2Lv5",
    "hkQnZRaU17X2TJ61cMX6bXuPnL5088Hzd18ZOfjFZFW0jSwd3P1CY5KzCivq23qnzF60csP2fUfPXL718MX7b0ycAuJyqjrGVo4e",
    "/mGxKdlFlQ3tfVPnLF61ccf+Y2ev3H708sN3Zi5BCXk1XRNrJ8+A8LjUnOKqxo7+aXOXrN6088Dxc1fvPH718QcLt5CkgrqeqY2z",
    "V2BEfFpuyajXR70+6vVRr496fdTrMK8DAOcMdasjIS9iaW4vc2gKZWNobyBoaQp0AHjaY2J4y8gABUwMqEAIiFkZtsHlmYEYxGFm",
    "BNEIfYxI+jWAmIMBVZ4VSZ6ZQZWBBcxeApdnA+IEIP4PBCC+gDoDgykjBCsxgvT8h6tlh9rHCcQ5mUlJmel6xfnIlrEgOdYBaBm6",
    "YziQ1KkyJIENAgDQFhFXXAB42mNkgAAmOM3CkJGak5OvwMDIwMrAzJBXmpMDk2QF4gggZgQqSs0tKKmsADKZGDgYcjKTkjLT9Yrz",
    "lwC5zAxcCAE9Q0aoZhBtAaaZGJIy844C1YGYQJUAMNMSlBCA7AMAAAAAAAASAAABAAAAANIEAAAAAAAAGwB42rNgQAUKUPoolI6A",
    "0hVQegmUfgqlAVqwA3fsBAAAAAAAAASAAAAAABEFAAAAAAAA"]))


def test_the_djs1000_is_a_listed_imx6_player_with_its_usr_in_squashfs_images():
    m = model.load("djs1000")
    assert (m.platform, m.launch, m.linux_family, m.family) == ("linux", "vm", "imx6-pdj", "i.MX6")
    assert (m.key, m.container, m.fw_steps) == ("byok", "aescbc_sector_iso", ["rootfs", "bootlogo"])
    assert m.linux_rootfs[-3:] == ["images/lib.sfs:/usr/lib", "images/share.sfs:/usr/share",
                                   "images/bin.sfs:/usr/bin"]
    assert (m.player, m.screen, m.usb) == ("/root/pdj/EP113_Main_R", "800x480", (("usb1", "/media/usb1/sda1"),))
    assert m.listed


def test_squashfs_entries_parents_first_with_their_payloads():
    got = {path: (mode, payload) for path, mode, payload in squashfs.entries(SFS)}
    paths = list(got)
    assert paths.index("/lib") < paths.index("/lib/libbig.so") and paths.index("/bin") < paths.index("/bin/hello")
    assert got["/bin/hello"] == (stat.S_IFREG | 0o755, b"#!/bin/sh\necho hi\n")
    assert got["/lib/libbig.so"] == (stat.S_IFREG | 0o644, bytes(i * 7 % 251 for i in range(10000)))
    assert got["/lib/libbig.so.1"] == (stat.S_IFLNK | 0o777, b"libbig.so")
    assert got["/bin/null"] == (stat.S_IFCHR | 0o666, (1, 3))
    assert got["/lib/empty"] == (stat.S_IFDIR | 0o755, None)


def test_squashfs_refuses_another_image():
    with pytest.raises(ValueError, match="not a squashfs 4.0 image"):
        list(squashfs.entries(bytes(96)))


def test_the_djs1000_panel_link_is_sealed_over_the_bytes_as_they_come():
    m = model.load("djs1000")
    rows = [line.split() for line in image.standin_table(image.family_dir(m.linux_family), m.standins).splitlines()]
    assert sorted({r[0] for r in rows}) == sorted(m.standins)
    link, = [dict(a.split("=", 1) for a in r[3:]) for r in rows if r[2] == "framelink"]
    assert (int(link["size"], 0), int(link["crc"], 0), int(link["crc_len"], 0)) == (0x80, 0x7c, 0x7c)
    assert "crc_swap32" not in link
    # Byte 0 identifies a panel state frame; the player drops any other.
    assert bytes.fromhex(link["idle"])[0] == 1


def test_the_start_script_starts_x_before_the_player_for_a_unit_whose_rc_starts_it(tmp_path):
    so = tmp_path / "standin.so"
    so.write_bytes(b"\x7fELF not really")
    start = cpio_entries(image.overlay(model.load("djs1000"), str(so)))["usr/lib/cdj/start-player.sh"][1].decode()
    assert start.index("fslgnome' /etc/rc.d/rc.conf") < start.index("startx &") < start.index('exec "$@"')


def test_every_djs1000_pad_has_a_threshold_the_player_takes(tmp_path):
    so = tmp_path / "standin.so"
    so.write_bytes(b"\x7fELF not really")
    entries = cpio_entries(image.overlay(model.load("djs1000"), str(so)))
    assert "root/data" in entries
    root = ElementTree.fromstring(entries["root/data/PadCalibration.xml"][1])
    assert root.tag == "PadCalibrationData"
    assert all(217 <= int(root.get("Pad%02d_Final" % pad)) <= 454 for pad in range(1, 17))


def test_the_djs1000_keys_are_bits_of_the_panel_frame_before_its_crc():
    import cdj_actions as ca
    from players.djs1000 import actions as djs

    keys = [(a.field, a.mask) for a in djs.ACTIONS.values() if isinstance(a, ca.FrameKey)]
    assert len(keys) == len(set(keys))
    assert all(field.startswith("p") and 1 <= int(field[1:], 0) <= 6 for field, _ in keys)
    assert djs.resolve("project").hold_datagram() == "p0x05:0x20:hold"
    assert djs.resolve("select_turn").datagram(-1) == "p0x14:-1:add16"
    assert "108 down kb1 p0x14:1:add16" in ca.key_table("djs1000").splitlines()


def test_the_djs1000_tempo_slider_is_the_wiper_word_against_a_centred_reference():
    from players.djs1000 import actions as djs

    assert djs.resolve("tempo").at(1.0) == "p0x58:1023:w10"
    m = model.load("djs1000")
    rows = [line.split() for line in image.standin_table(image.family_dir(m.linux_family), m.standins).splitlines()]
    link, = [dict(a.split("=", 1) for a in r[3:]) for r in rows if r[2] == "framelink"]
    idle = bytes.fromhex(link["idle"])
    assert int.from_bytes(idle[0x56:0x58], "little") == int.from_bytes(idle[0x58:0x5a], "little") == 512
