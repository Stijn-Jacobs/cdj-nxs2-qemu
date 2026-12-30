# SPDX-License-Identifier: GPL-2.0-or-later
"""The raised label: what a player whose updater writes only a newer version
is given (firmware/formats/upd.py), and what the checker takes of it."""
import os
import re
import struct
import sys

import pytest

EMU = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
sys.path[:0] = [os.path.join(EMU, 'modtools'), os.path.join(EMU, 'scripts', 'firmware'), EMU]

import check_update
import modelfw
import patch_main
from firmware.formats import upd
from firmware.formats.crc import crc16_xmodem
from firmware.formats.sections import decode_main
from helpers import path

RULE = (23, b'1')


def section(label, order='<H'):
    body = label.ljust(32, b' ') + (b'S9030000FC\r\n' if order == '<H' else b'\0\0\0\0')
    return body + struct.pack(order, crc16_xmodem(body))


def test_the_players_that_need_it_say_so_in_their_profile():
    for player in ('cdj2000nxs2', 'xdj700', 'cdj2000nxs'):
        assert modelfw.load(player).update_raise == RULE
    assert modelfw.load('cdj850').update_raise is None


@pytest.mark.parametrize('order', ['<H', '>H'])
def test_one_byte_and_the_checksum_change_once(order):
    before = section(b'CDJ-2000NXS2MAINVer1.87\0       0' if order == '<H' else b'CDJ-2000NXS2GUI Ver1.81', order)
    after = upd.raise_label(before, RULE)
    assert [i for i, (a, b) in enumerate(zip(before[:-2], after[:-2])) if a != b] == [23]
    assert struct.unpack(order, after[-2:])[0] == crc16_xmodem(after[:-2])
    assert upd.raise_label(after, RULE) == after
    assert upd.section_version(after, RULE) == upd.section_version(before, RULE) == upd.version(upd.label(before))


def test_a_fourth_digit_of_the_makers_own_is_not_written_over():
    with pytest.raises(ValueError):
        upd.raise_label(section(b'CDJ-2000NXS2MAINVer1.875'), RULE)


def test_a_label_another_tool_raised_is_told_apart():
    for label, foreign in ((b'CDJ-2000NXS2MAINVer1.872', True), (b'CDJ-2000NXS2MAINVer1.871', False),
                           (b'CDJ-2000NXS2MAINVer1.87\0', False), (b'CDJ-2000NXS2GUI Ver1.81', False)):
        assert upd.foreign_mark(section(label), RULE) == foreign


@pytest.mark.parametrize('changed, index, good', [
    (upd.raise_label(section(b'CDJ-2000NXS2MAINVer1.87'), RULE), 2, True),
    (section(b'CDJ-2000NXS2MAINVer1.872'), 2, False),
    (section(b'CDJ-2000NXS2MAINVer1.88'), 2, False),
    (upd.raise_label(section(b'CDJ-2000NXS2PANLVer1.00'), RULE), 3, False),
])
def test_the_checker_takes_the_raise_and_no_other_change_of_a_label(changed, index, good):
    names = (b'GUI ', b'DRIV', b'MAIN', b'PANL')
    stock = [section(b'CDJ-2000NXS2' + n + (b'Ver1.87' if n == b'MAIN' else b'Ver1.00')) for n in names]
    out = list(stock)
    out[index] = changed

    class File:
        header, trailer = 0, b''

        def __init__(self, sections):
            self.sections = sections

    report = check_update.Report()
    check_update.check_untouched(File(stock), File(out), modelfw.load('cdj2000nxs2'), {'main', 'gui'}, report)
    assert (not report.failed) == good


OFFICIAL = {
    'cdj2000nxs2': path('..', 'fw', 'unzipped', 'C2KNXS2.UPD'),
    'cdj2000nxs': path('..', 'fw', 'crossmodel', 'CDJ2000NXS_v144', 'C2KNXS.UPD'),
    'xdj700': path('..', 'fw', 'crossmodel', 'XDJ700_v115', 'XDJ700.UPD'),
}


@pytest.mark.parametrize('player', sorted(OFFICIAL))
def test_a_patched_program_still_names_the_makers_version(player):
    """The updater compares a file's label with the version the running program
    names. No mod writes over that name, so a player running a patched "1.871"
    file takes the next patched one, and a later update of the maker."""
    if not os.path.exists(OFFICIAL[player]):
        pytest.skip('no official update of the %s in fw/' % player)
    fw, m = modelfw.load(player), modelfw.cdj_model.load(player)
    with open(OFFICIAL[player], 'rb') as f:
        section = upd.Upd(f.read()).sections[fw.sections['main'] - 1]
    stock = decode_main(section, fw.main_off, verify=False)[-1]
    mods = patch_main.mods_for(player)
    names = [n for n in mods if m.fw_version in mods[n].fw_versions]
    patched = patch_main.patch(stock, names, player, {}, {})
    named = [at.start() for at in re.finditer(re.escape(m.fw_version.encode()), stock)]
    assert named and patched != stock
    for at in named:
        assert patched[at - 4:at + len(m.fw_version) + 1] == stock[at - 4:at + len(m.fw_version) + 1]
