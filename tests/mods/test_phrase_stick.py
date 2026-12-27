# SPDX-License-Identifier: GPL-2.0-or-later
"""mods/phrase/stick.py: the phrase analysis it adds to an export."""
import importlib.util
import os
import struct

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("phrase_stick", os.path.join(EMU, "mods", "phrase", "stick.py"))
stick = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stick)


def anlz(*sections):
    body = b"".join(sections)
    return b"PMAI" + struct.pack(">II", 28, 28 + len(body)) + bytes(16) + body


def test_the_grid_and_eight_bar_phrases_go_into_the_ext():
    beats = [(1 + i % 4, 10000, 100 + 600 * i) for i in range(70)]
    ext = anlz(b"PQT2" + struct.pack(">II", 56, 56) + bytes(44))
    out = stick.with_phrases(ext, beats)
    assert struct.unpack_from(">I", out, 8)[0] == len(out)
    tags = dict(stick.tags(out))
    assert struct.unpack_from(">I", tags[b"PQT2"], 28)[0] == 100
    assert struct.unpack_from(">II", tags[b"PQT2"], 36) == (100 + 600 * 69, 70)
    pssi = tags[b"PSSI"]
    assert struct.unpack_from(">H", pssi, 16)[0] == 3
    assert struct.unpack_from(">H", pssi, 18)[0] == 1
    assert struct.unpack_from(">H", pssi, 26)[0] == 71
    assert [struct.unpack_from(">HHH", pssi, 32 + 24 * i) for i in range(3)] == [(1, 1, 1), (2, 33, 2), (3, 65, 3)]
    assert stick.with_phrases(out, beats) == out
