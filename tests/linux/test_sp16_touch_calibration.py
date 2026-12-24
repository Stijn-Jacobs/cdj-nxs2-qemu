# SPDX-License-Identifier: GPL-2.0-or-later
"""The Toraiz SP-16's seeded touchcalibration.xml against the player's own rules
(EP085_Main_R 1.60: the file is refused unless the four points sit on the right
sides of raw 512, then each side is averaged and the screen position is
x = (left - raw) * sx + 40, y = (raw - top) * sy + 29 with sx, sy the size of
its touch area, 764x449 at (18, 7), less 44 over the raw span) and against the
panel row's touch map, so a tap at a pixel comes back as the same pixel."""
import os
import re
import xml.etree.ElementTree as ET

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FAMILY = os.path.join(EMU, "linux", "families", "imx6-pdj")
SCREEN = 800, 480
# The touch area the player's panel object is built with (0x55ce44), and the
# calibration targets' distance from its edges.
X, Y, W, H = 18, 7, 764, 449
INSET = 22


def seeded():
    root = ET.parse(os.path.join(FAMILY, "overlay", "sp16-touch-calibration.xml")).getroot()
    return [(int(root.get("CALIB_VALUE_TOUCH_X%d" % i)), int(root.get("CALIB_VALUE_TOUCH_Y%d" % i))) for i in range(4)]


def row_map():
    for line in open(os.path.join(FAMILY, "standins.tbl")):
        if line.startswith("subucom_tsp16 "):
            m = {k: [int(v) for v in re.search(r"\b%s=([\d:]+)" % k, line).group(1).split(":")] for k in "xy"}
            return m, int(re.search(r"screen=(\d+)x(\d+)", line).group(1)), int(re.search(r"screen=(\d+)x(\d+)", line).group(2))
    raise AssertionError("no subucom_tsp16 row")


def count(axis, pixels, p):
    """linux/standin/kinds/tsc.c count(): the panel's count for pixel p."""
    lo, span, *flip = axis
    if flip and flip[0]:
        p = pixels - 1 - p
    return lo + ((2 * p + 1) * span) // (2 * pixels)


def test_the_player_accepts_the_file():
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = seeded()
    assert x0 > 0x200 and x2 > 0x200 and x1 <= 0x1ff and x3 <= 0x1ff
    assert y0 <= 0x1ff and y1 <= 0x1ff and y2 > 0x200 and y3 > 0x200


def calibration():
    """The averaged sides and the scales, as the player works them out."""
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = seeded()
    left, right = (x0 + x2 + 1) >> 1, (x1 + x3 + 1) >> 1
    top, bottom = (y0 + y1 + 1) >> 1, (y2 + y3 + 1) >> 1
    return left, right, top, bottom, (W - 2 * INSET) / (left - right), (H - 2 * INSET) / (bottom - top)


def test_a_tap_comes_back_as_the_same_pixel():
    left, _, top, _, sx, sy = calibration()
    axes, w, h = row_map()
    assert (w, h) == SCREEN
    for p in range(X, X + W):
        assert abs(round((left - count(axes["x"], w, p)) * sx) + X + INSET - p) <= 1, p
    for p in range(Y, Y + H):
        assert abs(round((count(axes["y"], h, p) - top) * sy) + Y + INSET - p) <= 1, p


def test_the_whole_touch_area_is_inside_the_players_touch_box():
    left, right, top, bottom, sx, sy = calibration()
    axes, w, h = row_map()
    # the player drops a count more than 22 pixels beyond the outer targets
    assert count(axes["x"], w, X + 1) <= int(left + INSET / sx + 0.5)
    assert count(axes["x"], w, X + W - 1) >= int(right - INSET / sx + 0.5)
    assert count(axes["y"], h, Y + 1) >= int(top - INSET / sy + 0.5)
    assert count(axes["y"], h, Y + H - 1) <= int(bottom + INSET / sy + 0.5)
