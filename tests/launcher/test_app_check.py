# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/app_check.py: the app steps' list, judges and runner, without a deck."""
import pytest

from launcher import app_check as A
from launcher import release_check as R


def spec(steps, regions=("tempo",)):
    return {"app": steps, "regions": {r: [0, 0, 1, 1] for r in regions}}


def test_every_listed_players_app_steps_parse():
    for player in ("xdj700", "cdj2000", "cdj400"):
        assert R.check_spec(player)["app"], player


@pytest.mark.parametrize("step, why", [
    ({"expect": ["moves"]}, "needs a name"),
    ({"name": "x", "click": "a", "key": "space", "expect": ["moves"]}, "at most one"),
    ({"name": "x", "click": "a", "expect": []}, "expect list"),
    ({"name": "x", "click": "a", "expect": ["glows:a"]}, "unknown condition"),
    ({"name": "x", "expect": ["lit:"]}, "needs a key name"),
    ({"name": "x", "expect": ["changes:nowhere"]}, "no region"),
    ({"name": "x", "expect": ["returns:m"]}, "no earlier app step marks"),
    ({"name": "x", "press": "cue", "expect": ["moves"]}, "unknown key press"),
])
def test_a_step_that_cannot_run_is_named(step, why):
    with pytest.raises(ValueError, match=why):
        A.check_app_steps("check.json", spec([step]))


def test_lamp_conditions_need_two_lit_looks_or_one_dark():
    look = lambda share: {"lamps": {"play": {"changed": share}}}
    assert not A.lamp_condition("lit:play", [look(0.2)])
    assert A.lamp_condition("lit:play", [look(0.0), look(0.2), look(0.2)])
    assert not A.lamp_condition("lit:play", [look(0.2), look(0.0)])
    assert A.lamp_condition("dark:play", [look(0.2), look(0.0)])
    assert not A.lamp_condition("dark:play", [look(0.2), {"t": 1}])
    # a face that draws its dark key apart from the body: half of what the lamp has shown
    assert A.lamp_condition("dark:play", [look(0.07)], {"play": 0.29})
    assert not A.lamp_condition("lit:play", [look(0.07), look(0.07)], {"play": 0.29})
    # a small lamp on a large key
    assert not A.lamp_condition("lit:play", [look(0.01), look(0.01)])
    assert A.lamp_condition("lit:play", [look(0.01), look(0.01)], share=0.005)
    assert A.lamp_condition("dark:play", [look(0.01), look(0.0)], share=0.005)


class Deck:
    """A fake deck: the playhead runs 2 px a second until paused, and the
    PLAY lamp is lit while it plays."""

    def __init__(self, lamp_follows=True):
        self.t, self.x, self.playing = 0.0, 100.0, True
        self.lamp_follows = lamp_follows
        self.acts = []

    def now(self):
        return self.t

    def nap(self, s):
        self.t += s
        if self.playing:
            self.x += 2 * s

    def look(self, keys):
        lit = self.playing or not self.lamp_follows
        return {"t": self.t, "x": int(self.x), "sigs": {"tempo": "a"},
                "lamps": {k: {"changed": 0.2 if lit else 0.0} for k in keys}}

    def act(self, step):
        if "click" in step or "key" in step:
            self.acts.append(step["name"])
            self.playing = not self.playing


STEPS = [{"name": "lamp", "expect": ["lit:play"]},
         {"name": "pause", "click": "play", "expect": ["stops", "dark:play"]},
         {"name": "space", "key": "space", "expect": ["moves", "lit:play"]}]


def test_the_steps_pass_on_a_deck_that_answers():
    d = Deck()
    out = A.run_steps(STEPS, d.look, d.act, {}, now=d.now, nap=d.nap)
    assert [s["result"] for s in out] == ["pass"] * 3
    assert d.acts == ["pause", "space"]


def test_the_first_failure_ends_the_list():
    d = Deck(lamp_follows=False)
    out = A.run_steps(STEPS, d.look, d.act, {"within_s": 5}, now=d.now, nap=d.nap)
    assert [s["result"] for s in out] == ["pass", "FAIL", "not run"]
    assert d.acts == ["pause"]


def test_a_slow_deck_gets_longer_to_show_that_it_plays():
    for slow, first in ((1, "playing"), (2.5, "lamp")):
        d = Deck()
        d.x -= 90                       # the playhead's column is not drawn past the strip's start yet
        d.look = lambda keys, look=d.look: dict(look(keys), x=max(100, int(d.x)))
        out = A.run_steps(STEPS[:1], d.look, d.act, {"slow": slow}, now=d.now, nap=d.nap)
        assert out[0]["step"] == first


def test_a_step_left_out_passes_only_when_nothing_happens():
    d = Deck()
    out = A.run_steps(STEPS[1:2], d.look, d.act, {"within_s": 5, "without": ["pause"]}, now=d.now, nap=d.nap)
    assert [s["result"] for s in out] == ["control"] and d.acts == []
    d = Deck()
    out = A.run_steps(STEPS[:1], d.look, d.act, {"within_s": 5, "without": ["lamp"]}, now=d.now, nap=d.nap)
    assert [s["result"] for s in out] == ["FAIL"]


def test_a_player_with_a_counter_is_judged_on_it():
    steps = [{"name": "pause", "click": "play", "expect": ["holds:time", "dark:play"]},
             {"name": "play", "click": "play", "expect": ["runs:time", "lit:play"]}]
    d = Deck()
    # the playhead blinks one step on and never says how fast the track runs
    d.look = lambda keys, look=d.look: dict(look(keys), x=100 + 12 * (int(d.t) % 2), sigs={"time": str(d.x)})
    out = A.run_steps(steps, d.look, d.act, {"counter": "time"}, now=d.now, nap=d.nap)
    assert [s["result"] for s in out] == ["pass"] * 2
    d.playing = False
    out = A.run_steps(steps, d.look, d.act, {"counter": "time", "within_s": 5}, now=d.now, nap=d.nap)
    assert out[0]["step"] == "playing" and out[0]["detail"].startswith("the counter did not run")


def test_a_step_starts_from_where_a_blinking_playhead_was_last_drawn():
    steps = [{"name": "lamp", "expect": ["lit:play"]}, {"name": "plays on", "expect": ["moves"]}]
    d = Deck()

    def look(keys, look=d.look):
        o = look(keys)
        return dict(o, x=-1) if keys else o     # not drawn in any look of the lamp's step
    d.look = look
    out = A.run_steps(steps, d.look, d.act, {"within_s": 20, "blink": True}, now=d.now, nap=d.nap)
    assert [s["result"] for s in out] == ["pass"] * 2


def test_an_app_that_cannot_act_fails_the_step_with_its_reason():
    d = Deck()

    def act(step):
        raise RuntimeError("no key 'play' on this face")
    out = A.run_steps(STEPS[1:], d.look, act, {}, now=d.now, nap=d.nap)
    assert out[0]["result"] == "FAIL" and "no key" in out[0]["detail"]


def test_a_long_press_is_let_go_once_the_deck_has_reacted():
    d = Deck()
    released = []

    def act(step):
        return lambda: released.append(d.x)
    steps = [{"name": "held", "click": "play", "hold_s": 3, "expect": ["moves"]}]
    out = A.run_steps(steps, d.look, act, {}, now=d.now, nap=d.nap)
    assert out[0]["result"] == "pass" and len(released) == 1 and released[0] > 100


def test_judge_names_the_first_failed_step():
    run = {"loaded": True, "app": [{"step": "a", "result": "pass", "s": 1},
                                   {"step": "b", "result": "FAIL", "s": 2, "detail": "x"}]}
    assert A.judge(run, {}) == ("FAIL", "b after 2 s (x)")
    assert A.judge({"loaded": True, "app_note": "not run: a functions step failed"}, {})[0] == "n/a"
    assert A.judge({"loaded": False}, {})[0] == "n/a"


class M:
    def __init__(self, launch, app_face="", is_rig=False):
        self.launch, self.app_face, self.is_rig = launch, app_face, is_rig


def test_the_steps_share_the_probes_boot_where_the_probe_boots_the_deck():
    assert A.same_boot(M("rig", is_rig=True), {"app": [1]})
    assert A.same_boot(M("deck", app_face="xdj700"), {"app": [1]})
    assert not A.same_boot(M("deck"), {"app": [1]})
    assert not A.same_boot(M("vm", app_face="x"), {"app": [1]})
    assert not A.same_boot(M("deck", app_face="xdj700"), {"app": []})


def test_display_conditions_read_the_units_the_app_draws():
    before = {"display": {"tempo-1": "a b", "mt": ""}}
    moved = {"display": {"tempo-1": "c", "mt": "on"}}
    assert A.display_condition("digits:tempo", before, [moved, moved])
    assert A.display_condition("unit:mt", before, [moved, moved])
    assert not A.display_condition("digits:tempo", before, [before, before])
    assert not A.display_condition("digits:tempo", before, [moved])
    assert not A.display_condition("unit:mt", before, [moved, before])


def test_a_held_key_stays_up_before_the_next_step():
    sent = []
    run = A.AppRun.__new__(A.AppRun)
    run.spec, run.command = {}, sent.append
    run.act({"click": "usb_stop", "hold_s": 3})()
    assert sent == [{"press": "usb_stop", "hold_s": 3}, {"release": "usb_stop", "hold_s": A.RELEASED_S}]
