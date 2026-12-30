# SPDX-License-Identifier: GPL-2.0-or-later
"""The addresses of the program that key_shift's DSP routines are written with
(dsp_keyshiftdsp.s) are found in the program being patched: the patched
image of the shipped firmware is the one it always was, and a program that has
the same places elsewhere gets its own addresses."""
import hashlib
import os
import re

import pytest

import dspfind
import dsppatch
import modelfw
import patch_image
import routines
import sigfind

MAIN = patch_image.IMAGES['main']

ROOT = os.path.join(os.path.dirname(__file__), '..', '..', '..')
REAL = {
    'cdj2000nxs2': os.path.join(ROOT, 'extract', 'main_unpacked.bin'),
    'xdj700': os.path.join(ROOT, 'extract', 'xdj700', 'main_unpacked.bin'),
}
# sha256 of the image patch_image.py makes with keyshiftdsp, as the addresses were
# once written into the assembler's input.
PATCHED = {
    'cdj2000nxs2': '5aedd49409b19b596aa8a510105133efb69ebc0cbf4c5835296f7b2ce0338745',
    'xdj700': 'b52624088ce64a2b68d4d5e0747acb2ffbb29f61bc157cc3b0d0867e85190f7d',
}
# each symbol's name in the .s and the address MAIN's program has it at
NAMES = {
    'cdj2000nxs2': {0x008A73CA: 'PUBLISHED_SHIFT', 0x8003E4E8: 'PULL_BACK', 0x8007D0B0: 'EDMA_COPY'},
    'xdj700': {0x1182DEBE: 'PUBLISHED_SHIFT', 0x80000000: 'RING_L', 0x80001000: 'RING_R',
               0xC0009E6C: 'SETTER', 0xC0009B38: 'SETTER_LOAD', 0xC001CB80: 'APPEND'},
}
MODELS = sorted(REAL)


def mod_of(model):
    return patch_image.PATCH_SETS['dsp'][model].mods['keyshiftdsp']


def program(model):
    with open(REAL[model], 'rb') as f:
        data = f.read()
    profile = modelfw.dsp_profile(model)
    start = dspfind.find_blob(data, profile)
    return data, profile, bytes(data[start:start + profile.length])


def needs(model):
    return pytest.mark.skipif(not os.path.exists(REAL[model]), reason='%s not present' % REAL[model])


def stock_blob(model):
    name = mod_of(model).code[0][1]
    with open(routines.blob('dsp', name, model), 'rb') as f:
        return dspfind.words_of(f.read())


@pytest.mark.parametrize('model', MODELS)
def test_every_address_is_one_the_routine_builds_with_a_pair_and_has_a_symbol(model):
    code = mod_of(model).code[0][1]
    assert isinstance(code, dsppatch.DspCode)
    assert {value for value, _ in code.symbols} == set(NAMES[model])
    source = open(routines.source('dsp', str(code), model)).read()
    for value, name in NAMES[model].items():
        # one pair per mvkl of the name; the replacement must reach every one
        want = len(re.findall(r'mvkl\s+\.S\d\s+%s,' % name, source))
        assert want, name
        marked = dsppatch.relocated(stock_blob(model), [(value, 0x12345678)])
        built = [w for w in marked if w & 0x7C == 0x28 and w >> 7 & 0xFFFF == 0x5678]
        assert len(built) == want, name


@pytest.mark.parametrize('model', MODELS)
@pytest.mark.parametrize('present', [False, True])
def test_the_places_resolve_to_the_addresses_the_program_has(model, present):
    if not os.path.exists(REAL[model]):
        pytest.skip('firmware not extracted')
    data, profile, blob = program(model)
    mod = mod_of(model)
    if present:
        out = MAIN.patch(data, ['keyshiftdsp'], model)
        start = dspfind.find_blob(out, profile)
        blob = bytes(out[start:start + profile.length])
        assert blob != program(model)[2]
    found = dsppatch.edit_words(profile, blob, mod)
    for value, place in mod.code[0][1].symbols:
        assert dsppatch.symbol_address(profile, blob, found, place) == value, hex(value)


@pytest.mark.parametrize('model', MODELS)
def test_the_patched_image_is_the_one_the_fixed_addresses_made(model):
    if not os.path.exists(REAL[model]):
        pytest.skip('firmware not extracted')
    data, _, _ = program(model)
    report = {}
    out = MAIN.patch(data, ['keyshiftdsp'], model, report)
    assert report == {'keyshiftdsp': ('applied', '')}
    assert hashlib.sha256(out).hexdigest() == PATCHED[model]
    again = {}
    assert MAIN.patch(out, ['keyshiftdsp'], model, again) == out
    assert again == {'keyshiftdsp': ('present', '')}


def pair(reg, value, side=0):
    """mvkl then mvkh of `value` to register `reg` of side `side` (the opcode, a
    register, the 16 bits, the side bit)."""
    return [reg << 23 | (value & 0xFFFF) << 7 | 0x28 | side << 1,
            reg << 23 | (value >> 16) << 7 | 0x68 | side << 1]


def test_a_pair_is_rebuilt_for_a_new_value_and_nothing_else_changes():
    words = pair(4, 0x8003E4E8) + [0x12345678] + pair(5, 0x8003E4E8, 1) + pair(6, 0x8007D0B0)
    out = dsppatch.relocated(words, [(0x8003E4E8, 0x80041234)])
    assert out == tuple(pair(4, 0x80041234) + [0x12345678] + pair(5, 0x80041234, 1) + pair(6, 0x8007D0B0))


def test_a_value_no_pair_builds_is_refused():
    with pytest.raises(sigfind.NotApplied):
        dsppatch.relocated(pair(4, 0x1000), [(0x2000, 0x3000)])
    # a pair of two registers is not one
    words = [pair(4, 0x80000000)[0], pair(5, 0x80000000)[1]]
    with pytest.raises(sigfind.NotApplied):
        dsppatch.relocated(words, [(0x80000000, 1)])


def test_edits_that_call_different_places_give_no_call_target():
    profile = modelfw.dsp_profile('cdj2000nxs2')
    call = lambda disp: 0x10 | disp << 7
    found = [(0x80000000, call(8), 0), (0x80000020, call(0), 0), (0x80000040, call(9), 0)]
    place = dsppatch.DspCallTarget((0, 1))
    assert dsppatch.symbol_address(profile, b'', found, place) == 0x80000020
    with pytest.raises(sigfind.NotApplied):
        dsppatch.symbol_address(profile, b'', found, dsppatch.DspCallTarget((0, 2)))
    with pytest.raises(sigfind.NotApplied):
        dsppatch.symbol_address(profile, b'', [(0x80000000, 0x1234, 0)], dsppatch.DspCallTarget((0,)))
