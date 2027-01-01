# SPDX-License-Identifier: GPL-2.0-or-later
"""What a player's own updater does with a file: the lines modtools/validate.py
prints, and the table of docs/mods.md, both from the player's profile."""
import os

import pytest

EMU = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')

import validate


ANSWERS = {'not_newer': 'no, only a newer one', 'same': 'no, only a different one', 'never': 'yes',
           'whole': 'no, only a newer one'}


def test_the_table_in_the_guide_says_what_the_profiles_say():
    with open(os.path.join(EMU, 'docs', 'mods.md'), encoding='utf-8') as f:
        section = f.read().split("### What the player's updater does with the file")[1].split('\n**')[0]
    rows = [[cell.strip() for cell in line.strip('|').split('|')]
            for line in section.splitlines() if line.startswith('|')][2:]
    load = validate.modelfw.cdj_model.load
    asked = [load(unit) for unit in validate.modelfw.cdj_model.units.profiled()]
    want = [[m.title, m.update_keys, '`%s`' % validate.modelfw.main_file(m.id)[0], ANSWERS[m.update_skips],
             m.update_force_keys or 'not needed']
            for m in asked if m.update_skips]
    assert sorted(rows) == sorted(want)


def test_every_player_that_checks_the_version_has_keys_that_write_any():
    load = validate.modelfw.cdj_model.load
    checks = [m for m in map(load, validate.modelfw.cdj_model.list_models()) if m.update_skips not in ('', 'never')]
    assert checks
    for m in checks:
        said = ' '.join(validate.flashing_notes(m.id))
        assert m.update_force_keys and 'With %s held' % m.update_force_keys in said
        assert ('on a real' in said) == m.update_force_used


def test_a_player_that_compares_no_version_is_not_said_to_skip():
    said = ' '.join(validate.flashing_notes('xdjrx3'))
    assert 'without comparing' in said and 'XDJRX3.UPD' in said and 'skips' not in said


@pytest.mark.parametrize('player, said', [
    ('cdj2000nxs2', '(1.871 for 1.87)'), ('cdj2000nxs2', 'hold MEDIA SELECT/USB, RELOOP and USB STOP'), ('cdj2000nxs', '(1.441 for 1.44)'),
    ('xdj700', '(1.151 for 1.15)'), ('xdj700', 'hold IN, RELOOP/EXIT and USB STOP'),
    ('cdj850', 'hold BACK and RELOOP/EXIT'), ('cdj850', 'already has another one'), ('xdjrx3', 'any version'),
    ('xdjxz', "on with USB1 STOP and the right deck's CALL"),
])
def test_the_steps_say_how_to_get_past_the_version_check(player, said):
    steps = ' '.join(validate.install_steps(player))
    assert said in steps and validate.modelfw.main_file(player)[0] in steps


@pytest.mark.parametrize('player, version, noted', [
    ('cdj2000nxs2', b'1.86', True), ('cdj2000nxs2', b'1.87', True), ('cdj2000nxs2', b'1.88', False),
])
def test_a_version_the_player_would_skip_is_noted(player, version, noted):
    section = (b'CDJ-2000NXS2MAINVer' + version).ljust(32, b'\0')
    assert bool(validate.version_note(player, section, None)) == noted


def test_the_step_with_keys_that_write_the_start_program_says_to_keep_the_power_on():
    """In the step itself: a reader who follows the steps need not have read the notes."""
    load = validate.modelfw.cdj_model.load
    for player in validate.modelfw.cdj_model.list_models():
        m = load(player)
        if not m.update_skips:
            continue
        told = [step for step in validate.install_steps(player) if 'starts the player' in step]
        assert len(told) == (player == 'cdj850') == m.update_force_boot
        assert all(m.update_force_keys in step and 'Keep the power on' in step for step in told)
    assert 'Keep the power on' in ' '.join(validate.flashing_notes('cdj850'))
