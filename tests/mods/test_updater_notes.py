# SPDX-License-Identifier: GPL-2.0-or-later
"""The lines about a player's own updater: one text (modtools/validate.py), said
the same by the documents, the page's list and the checker."""
import os
import sys

import pytest

EMU = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
sys.path[:0] = [os.path.join(EMU, 'modtools'), os.path.join(EMU, 'scripts', 'firmware'), EMU]

import validate

PLAYERS = ('cdj2000nxs2', 'xdj700', 'cdj2000nxs', 'cdj850', 'xdjrx3')


def flat(text):
    return ' '.join(text.split())


@pytest.mark.parametrize('document', ['docs/mods.md', 'web/patch/README.md'])
def test_the_documents_say_the_same_sentences(document):
    with open(os.path.join(EMU, document), encoding='utf-8') as f:
        text = flat(f.read().replace('\n- ', ' ').replace('\n  ', ' '))
    for player in PLAYERS:
        for note in validate.flashing_notes(player):
            assert flat(note) in text, '%s lacks for %s: %s' % (document, player, note)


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
