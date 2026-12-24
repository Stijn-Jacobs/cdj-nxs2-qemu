# SPDX-License-Identifier: GPL-2.0-or-later
"""players/cdj900/readout.py: the readout under the CDJ-900's glass, drawn from
the display micro's lamp rows (status page 2) through app/segdisplay.py."""
import os
import sys

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for path in (EMU, os.path.join(EMU, "app")):
    if path not in sys.path:
        sys.path.insert(0, path)

import segdisplay  # noqa: E402
from PIL import Image, ImageColor  # noqa: E402
from players.cdj900 import readout  # noqa: E402

T = readout.TABLE

DIGITS = {"abcdef": "0", "bc": "1", "abdeg": "2", "abcdg": "3", "bcfg": "4", "acdfg": "5", "acdefg": "6", "abcf": "7",
          "abcdefg": "8", "abcdfg": "9"}
# A status page 2 the player sent, paused on its second memory point.
LOGGED = (
    "00e8b81c44780000fc0f5a0aff900100ec06ce0ee2100600aaee0e0eee101800e00ca606ec102000"
    "000050000000400000800f000000c0000008f0010000800100810f2e400000030000f0c107000006"
    "00800f3e0000000c0000f0c10700001800800f3e000000300000f0c1070000600080071e000000c0")


class Link:
    def __init__(self, frame=None):
        self.frame = frame

    def latest_frame(self, now, page=1):
        return self.frame if page == readout.LAMP_PAGE else None


def rows(**bits):
    """A lamp-row frame with the named bits set: r<row>w<word>b<bit>=1."""
    f = bytearray(T.frame)
    for name in bits:
        row, rest = name[1:].split("w")
        word, bit = rest.split("b")
        f[int(row) * 8 + 2 * int(word) + int(bit) // 8] |= 1 << int(bit) % 8
    return bytes(f)


def test_a_dark_frame_lights_nothing():
    assert not any(segdisplay.decode(T, None).values())


def lit(**bits):
    return segdisplay.decode(T, rows(**bits))


def test_every_lamp_of_the_table_is_in_the_drawing_and_has_its_own_bit():
    art = segdisplay.Artwork(T, readout.SVG)
    assert set(art.units) == set(T.flags) | set(T.parts)
    assert all(set(art.units[uid].parts) == set(parts) for uid, parts in T.parts.items())
    bits = [tuple(b) for b in T.flags.values()] + [b for parts in T.parts.values() for b in parts.values()]
    assert len(bits) == len(set(bits))


def test_the_legends_light_from_their_bits():
    assert lit(r1w2b12=1)["remain"] == {"on"}
    assert lit(r2w2b12=1)["quantize"] == {"on"}
    assert lit(r3w2b11=1)["mt"] == {"on"}
    assert lit(r0w1b11=1)["cue"] == {"on"}
    assert lit(r0w1b12=1)["memory"] == {"on"}
    assert lit(r0w1b13=1)["auto-cue"] == {"on"}
    assert not lit(r1w2b12=1)["mt"]


def test_the_time_digits_follow_the_chips_font():
    # Place p of a row is the font shifted right by p; the frames row holds places 4-6.
    assert lit(r1w2b7=1, r1w2b3=1)["time-1"] == {"a", "b"}
    assert lit(r1w0b9=1)["time-3"] == {"e"}
    assert lit(r2w1b1=1)["time-7"] == {"c"}
    # The bars down a digit's middle, which the chip spells "noDISC" with.
    assert lit(r1w1b13=1, r1w0b13=1)["time-3"] == {"i", "l"}


def test_a_logged_play_reads_as_the_player_shows_it():
    # Track 1 at 2:02:56.0 of REMAIN, 0.00 % in the 10 % range, 205 BPM.
    frame = bytes.fromhex(LOGGED)
    state = segdisplay.decode(T, frame)
    shown = {uid: DIGITS.get("".join(sorted(state[uid])), "?") for uid in T.parts if uid != "player"}
    assert "".join(shown["track-%d" % n] for n in (1, 2)) == "01"
    assert "".join(shown["time-%d" % n] for n in range(1, 8)) == "0202560"
    assert "".join(shown["tempo-%d" % n] for n in (1, 2, 3)) == "000"
    assert "".join(shown["bpm-%d" % n] for n in (1, 2, 3)) == "205"
    assert state["player"] == {"i", "l"}
    assert state["range-10"] and not state["range-6"] and not state["range-wide"]
    assert [n for n in range(1, 47) if state["mark-%d" % n]] == [8, 13]
    assert [n for n in range(1, 47) if state["point-%d" % n]] == [13]


def test_the_screen_puts_the_readout_under_the_glass():
    screen = readout.Cdj900Screen(Link(rows(r1w2b7=1)), ("127.0.0.1", 1))
    window = Image.new("RGB", (900, 295), (16, 32, 42))
    window.paste((159, 232, 255), (0, 0, 450, 225))
    screen.rfb.frame, screen.rfb.dirty = window, True
    size = (900, readout.READOUT_Y + 180)
    screen.set_views({"face": size})
    img = screen.take_frame()["face"]
    assert img.size == size
    white, black = (ImageColor.getrgb(c) for c in (readout.WHITE, readout.BLACK))
    assert img.getpixel((200, 100)) == white and img.getpixel((700, 100)) == black      # the glass, in the readout's colours
    assert img.getpixel((200, 300)) == black                                            # nothing between the two
    x, y = screen.part_center("time-1", "a")
    assert min(img.getpixel((round(x), readout.READOUT_Y + round(y)))) > 200
    x, y = screen.part_center("time-1", "d")
    assert max(img.getpixel((round(x), readout.READOUT_Y + round(y)))) < 60
    assert screen.take_frame() is None                           # nothing new
    assert not screen.connected and screen.trouble(0) is None
