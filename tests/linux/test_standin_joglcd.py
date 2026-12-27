# SPDX-License-Identifier: GPL-2.0-or-later
"""The on-jog display stand-in (linux/standin/kinds/joglcd.c). On the CDJ-3000X's
row the player finds its panel, maps its buffers and flips them as it does on
the unit, and what it put on screen reaches the app as a picture the face
decodes (app/relay_link.py); on the XDJ-AZ's the artwork the player sends its
deck MCUs reaches the app as that JPEG. Built on the host from
tests/linux/standin_joglcd.c."""
import io
import os
import shutil
import subprocess
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for p in (EMU, os.path.join(EMU, "app")):
    if p not in sys.path:
        sys.path.insert(0, p)

from linux import image  # noqa: E402

CC = shutil.which("gcc") or shutil.which("cc")


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    if not CC or not sys.platform.startswith("linux"):
        pytest.skip("no C compiler for Linux")
    out = str(tmp_path_factory.mktemp("standin") / "standin_joglcd")
    subprocess.run([CC, "-O1", "-Wall", "-o", out, os.path.join(EMU, "tests", "linux", "standin_joglcd.c"),
                    "-lpthread", "-ldl"], check=True)
    return out


def run(runner, steps, row="joglcd_3000x", family="rk3399-pdj"):
    table = image.standin_table(image.family_dir(family), [row]).strip()
    script = "\n".join(["row " + table] + (["modeset"] if row == "joglcd_3000x" else []) + steps) + "\n"
    return subprocess.run([runner], input=script, capture_output=True, text=True, check=True).stdout.splitlines()


def pictures(lines):
    """The pictures the app takes from the panel port's jog lines, per tag."""
    relay_link = pytest.importorskip("relay_link")
    Image = pytest.importorskip("PIL.Image")

    states, out = {}, []
    for line in lines:
        tag, word, payload = line.split(" ", 2) if line.count(" ") >= 2 else (line, "", "")
        if word != "jog":
            continue
        st = states.setdefault(tag, relay_link.DeckState())
        before = st.jog
        st.jog_part(payload)
        if st.jog is not before:
            out.append((tag, st.jog[0], Image.open(io.BytesIO(st.jog[1])).convert("RGB")))
    return out


def test_the_player_finds_its_panel_on_dsi_2_in_its_mode(runner):
    # DRM_MODE_CONNECTOR_DSI is 16; EP145 asks for "DSI-2" and mode "1280x240".
    assert run(runner, [])[0] == "16-2 1280x240 FB_ID"


def test_a_commit_flips_and_reports_the_flip(runner):
    out = run(runner, ["commit 0", "commit 1"])
    assert out[1:] == ["readable 1 event 32 2 0x1234", "readable 1 event 32 2 0x1235"]


def test_the_buffer_on_the_plane_reaches_the_app_as_the_panel_shows_it(runner):
    # EP145 draws a 320x240 picture four times as wide and turned 256 pixels
    # left: its ring's centre column, x 380-387, is the picture's middle.
    out = run(runner, ["fill 0 ff0000", "fill 0 0000ff 380 0 8 240", "fill 1 00ff00",
                       "commit 0", "send", "commit 1", "send", "send"])
    shown = pictures(out)
    assert [(tag, fmt, img.size) for tag, fmt, img in shown] == [("x31", "tga", (320, 240)), ("x31", "tga", (320, 240))]
    first, second = shown[0][2], shown[1][2]
    assert first.getpixel((160, 120)) == (0, 0, 255) and first.getpixel((10, 10)) == (255, 0, 0)
    assert first.getpixel((162, 120)) == (255, 0, 0)
    assert second.getpixel((300, 200)) == (0, 255, 0)


def test_a_small_change_goes_out_as_that_part_alone(runner):
    # The pointer moving is a few pixels of the panel: only their box is sent,
    # to go over the last whole picture at its place.
    relay_link = pytest.importorskip("relay_link")
    Image = pytest.importorskip("PIL.Image")
    out = run(runner, ["fill 0 ff0000", "fill 1 ff0000", "fill 1 0000ff 400 10 16 10",
                       "commit 0", "send", "commit 1", "send"])
    st = relay_link.DeckState()
    for line in out:
        if " jog " in line:
            st.jog_part(line.split(" ", 2)[2])
    assert st.jog[0] == "tga" and len(st.jog_patches) == 1
    x, y, part, _ = st.jog_patches[0]
    assert (x, y) == (164, 10) and Image.open(io.BytesIO(part)).size == (4, 10)


def test_a_part_that_does_not_follow_on_is_dropped():
    relay_link = pytest.importorskip("relay_link")
    st = relay_link.DeckState()
    st.jog_part("tga 5 0 1 AAAA")
    st.jog_part("tga@1,2 7 0 1 AAAA")
    assert st.jog_patches == []
    st.jog_part("tga@1,2 6 0 1 AAAA")
    assert [p[:2] for p in st.jog_patches] == [(1, 2)]


def test_nothing_goes_out_until_a_buffer_is_on_the_plane(runner):
    assert pictures(run(runner, ["fill 0 ff0000", "send"])) == []


def art_frames(unit, deck, jpeg, skip=()):
    """The XDJ-AZ's deck-link TX frames carrying `jpeg` as the artwork, as
    EP147 cuts it: 58-byte pieces at byte 0x4c, type 0x33."""
    data = len(jpeg).to_bytes(3, "little") + jpeg
    count = -(-len(data) // 58)
    out = []
    for n in range(1, count + 1):
        if n in skip:
            continue
        piece = data[(n - 1) * 58:n * 58].ljust(58, b"\0")
        head = bytes([1, 0, n & 0xff, 0, deck << 4, 0x33]) + n.to_bytes(2, "little") + count.to_bytes(2, "little")
        frame = bytes(0x4c) + head + piece + bytes(0x98 - 0x4c - 10 - 58)
        out.append(f"tx {unit} {frame.hex()}")
    return out


def jpeg(colour):
    Image = pytest.importorskip("PIL.Image")
    out = io.BytesIO()
    Image.new("RGB", (181, 181), colour).save(out, "JPEG")
    return out.getvalue()


def test_the_az_artwork_reaches_the_app_as_the_player_sent_it(runner):
    red, blue = jpeg((220, 20, 20)), jpeg((20, 20, 220))
    out = run(runner, art_frames(0, 1, red) + art_frames(1, 2, blue) + ["send"], row="joglcd_xdjaz")
    shown = {tag: img for tag, fmt, img in pictures(out)}
    assert sorted(shown) == ["az1", "az2"]
    assert shown["az1"].size == (181, 181) and shown["az1"].getpixel((90, 90))[0] > 180
    assert shown["az2"].getpixel((90, 90))[2] > 180


def test_an_az_decks_display_light_goes_out_on_each_change_of_its_bit(runner):
    def frame(unit, lit):
        return f"tx {unit} {(bytes(6) + bytes([lit]) + bytes(0x98 - 7)).hex()}"
    out = run(runner, [frame(1, 1), frame(1, 1), frame(1, 0), frame(1, 1), frame(0, 1)], row="joglcd_xdjaz")
    assert [line for line in out if " joglit " in line] == ["az2 joglit 1", "az2 joglit 0", "az2 joglit 1",
                                                            "az1 joglit 1"]


def test_an_az_decks_light_is_red_while_its_channel_is_on_air(runner):
    """Byte 6 as EP147 sends it: 2 with the channel's fader up, 1 with it
    down, and 0 in between as the end of the track flashes."""
    def frame(value):
        return f"tx 0 {(bytes(6) + bytes([value]) + bytes(0x98 - 7)).hex()}"
    out = run(runner, [frame(v) for v in (1, 2, 2, 0, 2, 1, 0)], row="joglcd_xdjaz")
    assert [line.split()[-1] for line in out if " joglit " in line] == ["1", "2", "0", "2", "1", "0"]


def test_an_az_decks_position_goes_out_from_the_frames_that_carry_a_length(runner):
    def frame(unit, pos, length):
        return f"tx {unit} {(bytes(0x19) + pos + length + bytes(0x98 - 0x21)).hex()}"
    length = bytes([2, 26, 0x90, 0x01])
    out = run(runner, [frame(0, bytes([1, 59, 0xc8, 0x03]), length), "send",
                       frame(0, bytes([2, 0, 0xdf, 0]), bytes(4)), "send",
                       frame(1, bytes([0, 0, 0x8c, 0x02]), length), "send"], row="joglcd_xdjaz")
    assert [line for line in out if " jogpos " in line] == ["az1 jogpos 119968", "az2 jogpos 652"]


def test_an_az_artwork_with_a_piece_missing_is_dropped(runner):
    out = run(runner, art_frames(0, 1, jpeg((220, 20, 20)), skip={3}) + ["send"], row="joglcd_xdjaz")
    assert pictures(out) == []


def swapped_frames(unit, deck, jpeg):
    """The frames an i.MX6 player sends a jog CPU with `jpeg` as the artwork:
    the AZ's pieces, at byte 8 on a link that swaps each 32-bit word."""
    out = []
    for line in art_frames(unit, deck, jpeg):
        piece = bytes.fromhex(line.split()[2])[0x4c:0x4c + 68]
        wire = (bytes(8) + piece).ljust(0x94, b"\0")
        out.append(f"tx {unit} {bytes(wire[i ^ 3] for i in range(len(wire))).hex()}")
    return out


@pytest.mark.parametrize("row, tag, units", [("joglcd_xdjxz", "xz", (3, 4)), ("joglcd_xdjrx3", "rx3", (2, 3))])
def test_the_artwork_for_an_imx6_players_jog_cpus_reaches_the_app(runner, row, tag, units):
    red, blue = jpeg((220, 20, 20)), jpeg((20, 20, 220))
    out = run(runner, swapped_frames(units[0], 1, red) + swapped_frames(units[1], 2, blue) + ["send"], row=row,
              family="imx6-pdj")
    shown = {name: img for name, fmt, img in pictures(out)}
    assert sorted(shown) == [tag + "1", tag + "2"]
    assert shown[tag + "1"].getpixel((90, 90))[0] > 180 and shown[tag + "2"].getpixel((90, 90))[2] > 180


def test_the_xz_ring_light_follows_byte_4_of_the_players_frame(runner):
    def frame(unit, lit):
        return f"tx {unit} {(bytes(4) + bytes([lit]) + bytes(0x94 - 5)).hex()}"
    out = run(runner, [frame(3, 1), frame(3, 3), frame(3, 2), frame(4, 1)], row="joglcd_xdjxz", family="imx6-pdj")
    assert [line for line in out if " joglit " in line] == ["xz1 joglit 1", "xz1 joglit 0", "xz2 joglit 1"]


def test_a_row_without_artwork_takes_no_frame_for_a_piece_of_it(runner):
    row = "joglcd - joglcd tag=xz link=3 lit=0:0x01"
    frame = bytes([1, 0, 0, 0, 0, 0, 1, 0, 1, 0, 3]) + bytes(0x94 - 11)
    out = subprocess.run([runner], input=f"row {row}\ntx 3 {frame.hex()}\nsend\n", capture_output=True, text=True,
                         check=True).stdout.splitlines()
    assert out == ["xz1 joglit 1"]


@pytest.mark.parametrize("row, tag, units, flag", [("joglcd_xdjxz", "xz", (3, 4), 0),
                                                   ("joglcd_xdjrx3", "rx3", (2, 3), 1)])
def test_an_imx6_decks_position_goes_out_from_its_state_alone(runner, row, tag, units, flag):
    def frame(unit, kind, pos):
        wire = bytearray(0x94)
        wire[0x08], wire[0x0c], wire[0x0d] = 1, 0x10, kind
        wire[0x17:0x1f] = pos + bytes([2, 48, 0x95, 0x02])
        return f"tx {unit} {bytes(wire[i ^ 3] for i in range(len(wire))).hex()}"
    flagged = bytearray([1, 59, 0xc8, 0x03])
    flagged[flag] |= 0x80
    out = run(runner, [frame(units[0], 0x21, flagged), "send", frame(units[0], 0x2c, bytes([9, 9, 9, 0])), "send",
                       frame(units[1], 0x21, bytes([0, 0, 0x8c, 0x02])), "send"], row=row, family="imx6-pdj")
    assert [line for line in out if " jogpos " in line] == [tag + "1 jogpos 119968", tag + "2 jogpos 652"]
