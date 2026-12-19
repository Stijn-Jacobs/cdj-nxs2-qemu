# SPDX-License-Identifier: GPL-2.0-or-later
"""launcher/app_check.py: the app steps' list, judges and runner, without a deck."""
import pytest

from launcher import app_check as A
from launcher import release_check as R


def spec(steps, regions=("tempo",)):
    return {"app": steps, "regions": {r: [0, 0, 1, 1] for r in regions}}


def test_every_listed_players_app_steps_parse():
    for player in ("xdj700", "cdj2000"):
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


def test_an_app_that_cannot_act_fails_the_step_with_its_reason():
    d = Deck()

    def act(step):
        raise RuntimeError("no key 'play' on this face")
    out = A.run_steps(STEPS[1:], d.look, act, {}, now=d.now, nap=d.nap)
    assert out[0]["result"] == "FAIL" and "no key" in out[0]["detail"]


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
