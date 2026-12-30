# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a DAW that decodes every frame of an MP3 and the player have it differ: the
encoder's information frame and padding are in it too. The player does the same with
a file whose information frame LAME signed, and leaves the frame out when
something else did (Lavc, FFmpeg's), so a position of its is one frame later in the DAW."""

RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}     # by MPEG version
KBITS = {True: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),        # MPEG 1
         False: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)}           # MPEG 2 and 2.5


def frames(path):
    """(bytes of the frame, samples, rate, its bytes) of every layer III frame of a file."""
    with open(path, "rb") as f:
        data = f.read()
    at = 0
    if data[:3] == b"ID3" and len(data) > 10:
        at = 10 + sum((b & 0x7F) << shift for b, shift in zip(data[6:10], (21, 14, 7, 0)))
    while at + 4 <= len(data):
        head = int.from_bytes(data[at:at + 4], "big")
        version, layer = head >> 19 & 3, head >> 17 & 3
        kbits, rate = head >> 12 & 15, head >> 10 & 3
        if head >> 21 != 0x7FF or version == 1 or layer != 1 or not 0 < kbits < 15 or rate == 3:
            at += 1     # not a frame: a tag, or rubbish between two
            continue
        rate = RATES[version][rate]
        samples = 1152 if version == 3 else 576
        size = samples // 8 * KBITS[version == 3][kbits] * 1000 // rate + (head >> 9 & 1)
        yield samples, rate, data[at:at + size]
        at += size


def seconds(path):
    """The length of a file as the DAW takes it, or None when it has no frame."""
    return sum(samples / rate for samples, rate, _ in frames(path)) or None


def lead(path):
    """The seconds the DAW's time in a file is ahead of the player's."""
    samples, rate, first = next(frames(path), (0, 1, b""))
    for name in (b"Info", b"Xing"):
        at = first.find(name, 4, 40)
        if at > 0:
            flags = int.from_bytes(first[at + 4:at + 8], "big")
            encoder = at + 8 + sum(size for bit, size in ((1, 4), (2, 4), (4, 100), (8, 4)) if flags & bit)
            return 0.0 if first[encoder:encoder + 4] == b"LAME" else samples / rate
    return 0.0
