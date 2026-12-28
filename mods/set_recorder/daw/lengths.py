# SPDX-License-Identifier: GPL-2.0-or-later
"""How long a sound file plays, its sample rate and its channels, from its header."""
import os
import struct

import mp3


UNKNOWN = 0.0, 44100, 2


def seconds(path):
    """0.0 for a file that is not WAV, AIFF, FLAC, MP3 or M4A, or is damaged."""
    return read(path)[0]


def read(path):
    """(seconds, rate, channels), UNKNOWN for a file seconds() gives 0.0 for."""
    try:
        with open(path, "rb") as f:
            magic = f.read(12)
            if path.lower().endswith(".mp3"):
                return _mp3(path)
            if magic[:4] == b"fLaC":
                f.seek(8)
                info = f.read(18)
                packed = int.from_bytes(info[10:18], "big")
                rate = packed >> 44
                return (packed & (1 << 36) - 1) / rate, rate, (packed >> 41 & 7) + 1
            if magic[:4] == b"RIFF" and magic[8:] == b"WAVE":
                return _riff(f)
            if magic[:4] == b"FORM" and magic[8:] in (b"AIFF", b"AIFC"):
                return _aiff(f)
            if magic[4:8] == b"ftyp":
                f.seek(0)
                return _mp4(f, os.path.getsize(path))
    except (OSError, struct.error, ZeroDivisionError):
        pass
    return UNKNOWN


def _mp3(path):
    seconds, rate, channels = 0.0, 44100, 2
    for samples, rate, frame in mp3.frames(path):
        seconds += samples / rate
        channels = 1 if frame[3] >> 6 == 3 else 2
    return seconds, rate, channels


def _chunks(f, order):
    """(name, size) of each chunk, the file standing at its data."""
    while True:
        head = f.read(8)
        if len(head) < 8:
            return
        name, size = struct.unpack(order + "4sI", head)
        at = f.tell()
        yield name, size
        f.seek(at + size + size % 2)


def _riff(f):
    a_second = 0
    for name, size in _chunks(f, "<"):
        if name == b"fmt ":
            _format, channels, rate, a_second = struct.unpack("<HHII", f.read(12))
        elif name == b"data":
            return size / a_second, rate, channels
    return UNKNOWN


def _aiff(f):
    for name, _size in _chunks(f, ">"):
        if name == b"COMM":
            channels, frames, _bits, exponent, mantissa = struct.unpack(">HIHHQ", f.read(18))
            rate = mantissa * 2.0 ** (exponent - 16383 - 63)
            return frames / rate, round(rate), channels
    return UNKNOWN


def _mp4(f, end):
    """The first track, down moov, trak, mdia to its mdhd, whose time scale is the sample rate.
    The channels are not looked for."""
    while f.tell() + 8 <= end:
        at = f.tell()
        size, name = struct.unpack(">I4s", f.read(8))
        if size == 1:
            size = struct.unpack(">Q", f.read(8))[0]
        if name in (b"moov", b"trak", b"mdia"):
            end = at + size
            continue
        if name == b"mdhd":
            wide = f.read(4)[0]
            f.seek(16 if wide else 8, os.SEEK_CUR)
            scale, length = struct.unpack(">IQ" if wide else ">II", f.read(12 if wide else 8))
            return length / scale, scale, 2
        if size < 8:
            break
        f.seek(at + size)
    return UNKNOWN
