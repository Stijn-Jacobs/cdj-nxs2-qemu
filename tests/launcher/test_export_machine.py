# SPDX-License-Identifier: GPL-2.0-or-later
"""scripts/web/export_machine.py: the firmware knobs of the page's machine
description are the ones the signatures find in the supported MAIN image."""
import json
import os
import sys

import pytest

EMU = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
sys.path.insert(0, os.path.join(EMU, 'scripts', 'web'))
sys.path.insert(0, EMU)

import export_machine  # noqa: E402

MAIN = os.path.join(EMU, '..', 'extract', 'main_unpacked.bin')
MACHINE = os.path.join(EMU, 'web', 'machines', 'cdj2000nxs2.json')


@pytest.mark.skipif(not os.path.exists(MAIN), reason='extract/main_unpacked.bin not present')
def test_the_found_knobs_are_the_machine_files_values():
    with open(MACHINE) as f:
        env = json.load(f)['env']
    assert export_machine.site_knobs(MAIN) == {name: env[name] for name in export_machine.KNOBS}
    assert env['CDJ_C6X_IDLE'] == '0x80076F00:0x008AC668:0x008BC670'


@pytest.mark.skipif(not os.path.exists(MAIN), reason='extract/main_unpacked.bin not present')
def test_check_passes_and_a_stale_file_fails(tmp_path):
    assert export_machine.main(['x', '--check']) == 0
    stale = tmp_path / 'm.json'
    with open(MACHINE) as f:
        stale.write_text(f.read().replace('0x0AB87D8C', '0x0AB87D90'))
    assert export_machine.main(['x', '--check', str(stale)]) == 1
    assert export_machine.main(['x', str(stale)]) == 0
    assert export_machine.main(['x', '--check', str(stale)]) == 0
    assert '0x0AB87D8C' in stale.read_text()
