# SPDX-License-Identifier: GPL-2.0-or-later
"""The length of a sound file from its header."""
import struct
import wave

import pytest

import lengths


def box(name, data):
    return struct.pack(">I4s", len(data) + 8, name) + data


def flac(rate, samples):
    return b"fLaC\x80\0\0\x22" + bytes(10) + (rate << 44 | 1 << 41 | 15 << 36 | samples).to_bytes(8, "big") + bytes(16)


def aiff(rate, frames):
    comm = struct.pack(">HIH", 2, frames, 16) + struct.pack(">HQ", 16383 + 15, rate << 48)
    chunks = b"NAME" + struct.pack(">I", 3) + b"abc\0" + b"COMM" + struct.pack(">I", 18) + comm
    return b"FORM" + struct.pack(">I", 4 + len(chunks)) + b"AIFF" + chunks


def m4a(scale, length):
    mdhd = box(b"mdhd", struct.pack(">IIIIII", 0, 0, 0, scale, length, 0))
    tkhd = box(b"tkhd", bytes(84))
    return box(b"ftyp", b"M4A \0\0\0\0") + box(b"moov", box(b"mvhd", bytes(100)) + box(b"trak", tkhd + box(b"mdia", mdhd)))


@pytest.mark.parametrize("name, data, seconds", [
    ("a.flac", flac(44100, 44100 * 200 + 11025), 200.25),
    ("a.aif", aiff(48000, 48000 * 61), 61),
    ("a.m4a", m4a(44100, 44100 * 3 + 441), 3.01),
    ("a.wav", b"RIFF\0\0\0\0WAVEfmt ", 0),
    ("a.mp3", b"nothing", 0),
    ("a.xyz", b"", 0)])
def test_the_length_is_the_headers(tmp_path, name, data, seconds):
    (tmp_path / name).write_bytes(data)
    assert lengths.seconds(str(tmp_path / name)) == pytest.approx(seconds)


def test_a_wav(tmp_path):
    path = str(tmp_path / "a.wav")
    with wave.open(path, "wb") as w:
        w.setparams((2, 3, 48000, 0, "NONE", ""))
        w.writeframes(bytes(6 * 60000))
    assert lengths.seconds(path) == 1.25


def test_no_file():
    assert lengths.seconds("no such file.wav") == 0
