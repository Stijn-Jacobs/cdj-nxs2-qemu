# SPDX-License-Identifier: GPL-2.0-or-later
"""app/frames.py: a picture made anew only where it changed is the picture made anew whole."""
import random
import struct
import time
from array import array

import pytest

pygame = pytest.importorskip("pygame")
Image = pytest.importorskip("PIL.Image")

from app import frames, gfx  # noqa: E402

W, H = 800, 480
# Made smaller, both ways enlarged by a fraction, one way only, whole multiples, as it is.
SIZES = [(469, 281), (333, 200), (799, 479), (760, 500), (900, 540), (800, 300), (469, 480), (1600, 960), (W, H)]


def noise(seed):
    return random.Random(seed).randbytes(W * H * 2)


def whole(raw, size):
    """The picture in one go."""
    px = array("H")
    px.frombytes(raw)
    px.byteswap()
    source = frames.FrameSource()
    source.frame = Image.frombuffer("RGB", (W, H), px.tobytes(), "raw", "BGR;16", 0, 1)
    if size[0] <= W and size != (W, H) or size[1] < H:
        return source.frame.resize(size, Image.BILINEAR)
    source.set_views({"a": size})
    return source.take_frame()["a"]


def write(path, raw, seq):
    with open(path, "r+b" if path.exists() else "w+b") as f:
        f.write(b"CDJLCD1\0" + struct.pack("<IHHI", seq, W, H, 1) + bytes(12) + raw + struct.pack("<I", seq))


def test_the_frame_files_pictures_are_the_same_as_made_in_one_go(tmp_path):
    path = tmp_path / "cdj-lcd-a1.bin"
    raw = bytearray(noise(0))
    write(path, raw, 1)
    source = frames.FrameFile(str(path))
    source.set_views({str(s): s for s in SIZES})
    source.start()
    try:
        # All of it, then some rows, two places at once, the last row, one pixel, nothing.
        changes = [(), ((100, 240),), ((0, 9), (300, 333)), ((479, 480),), ((250, 251),), ()]
        for seq, places in enumerate(changes, 1):
            for top, bottom in places:
                raw[top * W * 2:bottom * W * 2] = noise(seq)[:(bottom - top) * W * 2]
            write(path, raw, seq)
            end = time.monotonic() + 20
            while source.seq != seq and time.monotonic() < end:
                time.sleep(0.005)
            assert source.seq == seq
            views = source.take_frame()
            for size in SIZES:
                assert views[str(size)].tobytes() == whole(bytes(raw), size).tobytes(), (seq, size)
    finally:
        source.close()


def test_a_new_size_or_a_new_frame_is_made_whole():
    source = frames.FrameSource()
    source.frame = Image.frombytes("RGB", (W, H), random.Random(1).randbytes(W * H * 3))
    source.set_views({"a": (469, 281)})
    source._publish()
    source.frame = Image.frombytes("RGB", (W, H), random.Random(2).randbytes(W * H * 3))
    source._publish([(0, 8)])
    assert source.take_frame()["a"].tobytes() == source.frame.resize((469, 281), Image.BILINEAR).tobytes()
    source.set_views({"a": (333, 200)})
    assert source.take_frame()["a"].tobytes() == source.frame.resize((333, 200), Image.BILINEAR).tobytes()


def test_changed_rows_and_joined():
    old = bytes(W * 2 * 30)
    new = bytearray(old)
    new[W * 2 * 9] = new[W * 2 * 17] = new[-1] = 1
    assert frames.changed_rows(old, bytes(new), W * 2) == [(8, 30)]
    new[W * 2 * 17] = 0
    assert frames.changed_rows(old, bytes(new), W * 2) == [(8, 16), (24, 30)]
    assert frames.changed_rows(old, old, W * 2) == []
    assert frames.joined([(64, 128), (0, 64), (0, 64), (200, 200), (300, 310), (305, 307)]) == [(0, 128), (300, 310)]


@pytest.mark.parametrize("like", [(0, 32), (pygame.SRCALPHA, 32), (0, 24), (0, 16)])
def test_a_surface_holds_the_pictures_own_pixels(like):
    img = Image.frombytes("RGB", (61, 7), random.Random(3).randbytes(61 * 7 * 3))
    like = pygame.Surface((4, 4), *like)
    got = gfx.surface(img, like)
    want = pygame.image.frombytes(img.tobytes(), img.size, "RGB").convert(like)
    assert got.get_masks() == want.get_masks()
    assert pygame.image.tobytes(got, "RGBA") == pygame.image.tobytes(want, "RGBA")
