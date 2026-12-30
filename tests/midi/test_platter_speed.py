# SPDX-License-Identifier: GPL-2.0-or-later
"""The speed a jog tells the deck is the speed of the hand, however often the app looks."""
import pytest

from midi import cdj_actions as A


def told(platter, speed, every, seconds=2.0):
    """The speeds (1.0 = 33 1/3 rpm) the deck reads while the plate turns steadily."""
    t, carry, out = 0.0, 0.0, []
    while t < seconds:
        t += every
        carry += speed * platter.nominal_tps * every
        whole = int(carry)
        carry -= whole
        if whole:
            platter.tick(whole, t)
        platter.datagrams(t)
        if t > 0.5:
            out.append(platter.nominal_period / platter.last_period)
    return out


@pytest.mark.parametrize("every", [0.005, 0.010, 0.0112, 0.0156])
@pytest.mark.parametrize("speed", [0.5, 1.0, 1.1, 2.0])
def test_a_steady_turn_is_told_at_its_own_speed(every, speed):
    out = told(A.Platter(nominal_period=555.56, counts_per_rev=3240), speed, every)
    assert min(out) == pytest.approx(speed, rel=0.02) and max(out) == pytest.approx(speed, rel=0.02)


def test_two_ticks_close_together_are_no_fast_turn():
    p = A.Platter(nominal_tps=160.0)
    p.tick(1, 1.0)
    p.tick(1, 1.079)
    p.tick(1, 1.081)
    assert p.motion(1.15)[1] <= 2 / (p.WINDOW_S / 2)


def test_a_turn_after_a_pause_starts_anew():
    p = A.Platter(nominal_tps=160.0)
    p.tick(4, 1.0)
    p.tick(4, 3.0)
    assert p.motion(3.0) == (4, 4 / p.WINDOW_S)
