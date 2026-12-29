# SPDX-License-Identifier: GPL-2.0-or-later
"""What a player's own updater does with a file: the lines modtools/validate.py
prints, and the table of docs/mods.md, both from the player's profile."""
import os
import sys

import pytest

EMU = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
sys.path[:0] = [os.path.join(EMU, 'modtools'), os.path.join(EMU, 'scripts', 'firmware'), EMU]

import validate


ANSWERS = {'not_newer': 'no, only a newer one', 'same': 'no, only a different one', 'never': 'yes'}


def test_the_table_in_the_guide_says_what_the_profiles_say():
    with open(os.path.join(EMU, 'docs', 'mods.md'), encoding='utf-8') as f:
        section = f.read().split("### What the player's updater does with the file")[1].split('\n**')[0]
    rows = [[cell.strip() for cell in line.strip('|').split('|')]
            for line in section.splitlines() if line.startswith('|')][2:]
    load = validate.modelfw.cdj_model.load
    asked = [load(path[:-len('.conf')]) for path in sorted(os.listdir(os.path.join(EMU, 'models')))
             if path.endswith('.conf')]
    want = [[m.title, m.update_keys, '`%s`' % validate.modelfw.main_file(m.id)[0], ANSWERS[m.update_skips]]
            for m in asked if m.update_skips]
    assert sorted(rows) == sorted(want)


def test_the_name_and_the_keys_come_from_the_profile():
    nxs2 = ' '.join(validate.flashing_notes('cdj2000nxs2'))
    assert 'C2KNXS2.UPD' in nxs2 and 'USB STOP' in nxs2
    for player in ('xdj700', 'cdj2000nxs'):
        said = ' '.join(validate.flashing_notes(player))
        assert 'USB STOP' not in said and 'has not been read' in said


def test_a_player_that_compares_no_version_is_not_said_to_skip():
    said = ' '.join(validate.flashing_notes('xdjrx3'))
    assert 'without comparing' in said and 'XDJRX3.UPD' in said and 'skips' not in said


@pytest.mark.parametrize('player, version, noted', [
    ('cdj2000nxs2', b'1.86', True), ('cdj2000nxs2', b'1.87', True), ('cdj2000nxs2', b'1.88', False),
])
def test_a_version_the_player_would_skip_is_noted(player, version, noted):
    section = (b'CDJ-2000NXS2MAINVer' + version).ljust(32, b'\0')
    assert bool(validate.version_note(player, section, None)) == noted
