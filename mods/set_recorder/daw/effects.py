# SPDX-License-Identifier: GPL-2.0-or-later
"""A player's effects made by the DAW's own plugins: from the knobs in the set log to the plugins' knobs.

A player's record.json says under mixer.own_effects what an effect does, in terms no DAW is needed for. They are
in two groups by where the log has their knobs, "color_fx" of the deck or "beat_fx" of the whole mixer:

  alike     "similar" where the DAW can only come near it; else it is the same but for a fraction of a dB
  compared  true where it was held against a recording of the player's own effect; else it is what the player's
            program says and no more
  block     what it is built from: a name every DAW file may have a plugin for, or "repeat": the deck plays the
            same `period` of its track again and again, which every DAW does with clips
  parts     or several that work side by side, a list of what follows; "part" is the name of one,
            and one with "to" goes into the part of that name, which then gets nothing else
  place     "before_fader" or "after_fader"; "clips" for a repeat
  needs     {input: the least it must be}, and "most" {input: the most}, for what it can be made of, else the
            piece stays as recorded
  laws      {parameter of the block: law}
  off       {parameter: its law while the effect is switched off}; an echo that rings on only has its input shut
  after     {parameter: input}: it stays as it was while the effect was off for that many ms after the switch-on
  sweep     an effect that moves by itself: a triangle that begins at `from`, 0 or 1, each time the effect is
            switched on, and takes the input `period` for there and back. With `snap` it begins on the nearest
            such part of a beat of the track instead, `late_ms` after it. That is known only with quantize on, and
            not when the switch-on was within `close_ms` of the middle between two: such a piece stays as recorded.
            With `steady` the period may not change while it is on. With `open` it is a gate and no triangle:
            1 for that law's part of the period, then 0, each way in `fade_ms`. With `slows` it is the speed of
            a deck that stops: from 1 down to `slow_end` in that law's part of the period, then to 0 in `end_s`. The
            deck's clips are cut in pieces that are slower each time

A law is a number, or {"of": input, "parts": [[x0, x1, y0, y1, power], ...]}: y0 + (y1 - y0) u^power, with u from
0 at x0 to 1 at x1, for the first part whose x is not passed yet; held at the ends. A list of laws is their product,
{"less": law} is 1 less it, {"over": law} is 1 divided by it, {"sum": laws} is their sum, {"highest": laws} and
{"lowest": laws} are one of them. A law that is a name is the one of that name under "shared", and "of" may be such
a name too, or a law. "octaves": true goes from y0 to y1 in even octaves.
"steps": n takes x down to the whole n-th, as a player that has its knob in so many steps.
"warp": rate is for a filter whose frequency the player puts into its coefficients as it is, so it lands lower.
The inputs are the set log's: color, color_parameter, depth, time_ms, percent, and sweep.

daw/<DAW>.json says under plugins which plugin makes a block and which of its numbers is which parameter:

  name, state, values     the plugin and what it stores: the format of `struct`, and what is not set by a parameter;
            without a state it is no plugin, for an effect that is "level" and nothing else
            Next to them, "one_row" is for a DAW whose project here has no plugins side by side, and "clip_bpm" the
            fastest tempo a clip may say its file has: one that is played much slower than it is says a fast one
  knobs     {parameter: {"at": place in values, "lane": [knob, ...], "full": the number at the top of a lane
             ("from": at its bottom, else 0), and "table": [[value, number], ...] or "scale": number per value}}; "log" draws the table's values so,
             "times" is a second parameter that has no number of its own and goes into this one,
             "lowered_by" a feedback the plugin turns itself down for, to sqrt(1 - feedback^2), "curve" a number
             that rises as (e^(cx) - 1) / (e^c - 1) up to "one", "beats" counts seconds of the project's tempo, "words" is a table without anything in between

A DAW whose project names its controls has "device", the part of the project that is the plugin, in the place of
`state` and `values`, and no "at": "lane" names the controls. There "without_mix" is for a plugin that is on or
off: for each "kind" the "mix" from which it is on, and how a partly dry one is written, with its "hz" times the first table's
number at that mix and its "damping" times the mix plus the second's; "right" is what of a lane is the right side's, where the two
differ; "past" that a damping past the last one of the table gets the bell of an EQ beside it; and "late_ms" how much
later than its lane a gain goes up and down.

Two parameters need no plugin: "mix", how much of the insert goes through it, and "level", the volume after it.
"""
import bisect
import math

JOINED_S = 0.25         # changes of a knob closer than this are one movement
MISSED_S = 0.5          # and so are these if it was moving before: a log can miss a few of its changes
SWEEP_POINTS = 48       # for each time there and back
REPEAT = "repeat"
SAID = {"depth": "LEVEL", "color": "COLOR"}     # what a knob is called on a player
SWEEP_S = 0.003         # and never closer than this
COMMON = {"mix": 1.0, "level": 1.0}


def value(law, inputs):
    if isinstance(law, (int, float)):
        return law
    if isinstance(law, list):
        return math.prod(value(factor, inputs) for factor in law)
    if "less" in law:
        return 1 - value(law["less"], inputs)
    if "over" in law:
        return 1 / value(law["over"], inputs)
    for pick, of in (("highest", max), ("lowest", min)):
        if pick in law:
            return of(value(one, inputs) for one in law[pick])
    if "sum" in law:
        return warped(sum(value(term, inputs) for term in law["sum"]), law)
    x, y = inputs[law["of"]] if isinstance(law["of"], str) else value(law["of"], inputs), None
    if "steps" in law:
        x = math.floor(x * law["steps"]) / law["steps"]
    for x0, x1, y0, y1, power in law["parts"]:
        u = (x - x0) / (x1 - x0)
        if y is None or max(x0, x1) >= x >= min(x0, x1) or x > max(x0, x1):
            u = min(max(u, 0.0), 1.0) ** power
            y = y0 * (y1 / y0) ** u if law.get("octaves") else y0 + (y1 - y0) * u
        if x <= max(x0, x1):
            break
    return warped(y, law)


def warped(y, law):
    rate = law.get("warp")
    return math.atan(math.pi * y / rate) * rate / math.pi if rate else y


def named(law, shared):
    """A law with the laws it names in their places."""
    if isinstance(law, str):
        return named(shared[law], shared)
    if isinstance(law, list):
        return [named(one, shared) for one in law]
    if isinstance(law, dict):
        return {key: law[key] if key == "of" and isinstance(law[key], str) and law[key] not in shared
                else named(law[key], shared) for key in law}
    return law


class Knobs:
    """What the log says of one effect on one deck, at any time."""

    def __init__(self, controls, deck, name, spec, nearest=lambda deck, t, part: t, left=()):
        """`nearest` gives the time of the part of a beat of the deck's track that is nearest to t. `left` is
        [(from, to)] where the effect is not to be made: it counts as off there."""
        self.left, self.whole = sorted(left), spec["knobs"] == "beat_fx"
        self.name, self.deck, self.sweep, self.nearest = name, deck, spec.get("sweep") or {}, nearest
        self.needs, self.most = spec.get("needs") or {}, spec.get("most") or {}
        if spec["knobs"] == "color_fx":
            self.states = [(t, v == name, {}) for t, v in controls.get((deck, "color_fx"), [])]
            tracks = {"color": controls.get((deck, "color"), []), "color_parameter": controls.get((0, "color_parameter"), [])}
        else:
            told = controls.get((0, "beatfx"), [])
            self.states = [(t, bool(v.get("on")) and v.get("deck") == deck and v.get("name") == name, v) for t, v in told]
            tracks = {key: [(t, v[key]) for t, v in told if v.get(key) is not None]
                      for key in ("depth", "time_ms", "percent")}
        self.tracks = {key: ([t for t, _ in points], [v for _, v in points]) for key, points in tracks.items()}

    def spans(self, end):
        """[(from, to)] while the effect is on."""
        out, since = [], None
        for t, on, _ in self.states + [(end, False, {})]:
            if on and since is None:
                since = t
            elif not on and since is not None:
                out += self._made(since, t)
                since = None
        return out

    def _made(self, a, b):
        """What is left of a span: a BEAT FX is made from its switch-on or not at all."""
        inside = [(c, d) for c, d in self.left if c < b and d > a]
        if self.whole:
            return [] if inside else [(a, b)]
        out = []
        for c, d in inside + [(b, b)]:
            if c > a:
                out.append((a, c))
            a = max(a, d)
        return out

    def within(self, begin, end, last):
        """The spans in a piece from begin to end, those of a SOUND COLOR FX for as far as they are in it: that one is
        chosen for long, and does something only when its knob is turned."""
        spans = [(a, b) for a, b in self.spans(last) if a < end and b > begin]
        return spans if self.whole else [(max(a, begin), min(b, end)) for a, b in spans]

    def sweeps_from(self, t):
        """When the sweep of an effect that was switched on at t is where it begins."""
        if "snap" not in self.sweep:
            return t
        return self.nearest(self.deck, t, self.sweep["snap"]) + self.sweep["late_ms"] / 1000

    def unsure(self, t):
        """Why it is not known where the sweep of an effect that was switched on at t begins, else ""."""
        if "snap" not in self.sweep:
            return ""
        quantize = [v for at, _, v in self.states if at <= t][-1].get("quantize")
        if quantize is None:
            return "the log does not say whether QUANTIZE was on for the sweep of %s" % self.name
        if not quantize:
            return "where the sweep of %s begins is not known with QUANTIZE off" % self.name
        close = self.sweep["close_ms"] / 1000
        before, after = (self.nearest(self.deck, t + side, self.sweep["snap"]) for side in (-close, close))
        if abs(after - before) > 0.001:
            return "%s was switched on too close to the middle between two beats to say where its sweep begins" % self.name
        return ""

    def cannot(self, a, b):
        """Why the DAW cannot make what the effect was set to from a to b, else ""."""
        used = self.during(a, b)
        for key, least in self.needs.items():
            if min(v[key] for v in used) < least:
                return "the DAW has nothing for %s with its %s this low" % (self.name, SAID[key])
        for key, most in self.most.items():
            if max(v[key] for v in used) > most:
                return "%s with its %s this high feeds itself, which the DAW cannot" % (self.name, SAID[key])
        if self.sweep.get("steady") and len({v[self.sweep["period"]] for v in used}) > 1:
            return "the time of %s was changed while it was on" % self.name
        return ""

    def during(self, a, b):
        """What the knobs were at from a to b, at each change."""
        return [self.at(t) for t in [a] + [t for t in self.times() if a < t < b]]

    def times(self):
        return [t for times, _ in self.tracks.values() for t in times]

    @staticmethod
    def joined(times, i):
        """Whether the knob was on its way from its change i to the next."""
        if i + 1 >= len(times):
            return False
        moving = i > 0 and times[i] - times[i - 1] < JOINED_S
        return 0 < times[i + 1] - times[i] < (MISSED_S if moving else JOINED_S)

    def jumps(self, t):
        """Whether a knob is at another place just before t."""
        before, now = self.at(t - 1e-6), self.at(t)
        return any(abs(before[key] - now[key]) > 1e-4 for key in now)

    def at(self, t):
        out = {}
        for key, (times, values) in self.tracks.items():
            i = bisect.bisect_right(times, t) - 1
            if i < 0:
                out[key] = values[0] if values else {"color_parameter": 0.5}.get(key, 0.0)
            elif key != "time_ms" and self.joined(times, i):
                part = (t - times[i]) / (times[i + 1] - times[i])
                out[key] = values[i] + (values[i + 1] - values[i]) * part
            else:
                out[key] = values[i]
        return out


def moves(spec, knobs, end):
    """{parameter: [(t, value)]} of an effect over the set, with two points where a value jumps."""
    out = {name: [] for name in dict(COMMON, **spec["laws"])}
    spans = knobs.spans(end)

    after = spec.get("after") or {}

    def put(t, inputs, on):
        since = next((a for a, b in spans if a <= t < b), t)
        for name, points in out.items():
            v = value(spec["laws"].get(name, COMMON.get(name)), inputs)
            waits = name in after and t < since + inputs[after[name]] / 1000
            points.append((t, value(spec["off"][name], inputs) if name in spec["off"] and (waits or not on) else v))

    changes = sorted(set(knobs.times()))
    edges = [0.0] + [t for span in spans for t in span] + [end]
    for n, (a, b) in enumerate(zip(edges, edges[1:])):
        on = n % 2 == 1
        if b <= a:
            continue
        inside = [t for t in changes if a < t < b]
        waits = [t for name in after for t in [a + knobs.at(a)[after[name]] / 1000] if t < b] if on else []
        holds = [t - 1e-6 for t in inside if t - 1e-6 > a and knobs.jumps(t)] + [t - 1e-6 for t in waits]
        inside = inside + waits
        times = sorted({a, b - 1e-6, *inside, *holds})
        sweep = spec.get("sweep") if on else None
        if not sweep:
            for t in times:
                put(t, dict(knobs.at(t), sweep=(spec.get("sweep") or {}).get("from", 0)), on)
            continue
        if "open" in sweep or "slows" in sweep:
            for t, v in (gated if "open" in sweep else slowed)(sweep, knobs, a, b):
                put(t, dict(knobs.at(t), sweep=v), on)
            continue
        t = a
        phase = (a - knobs.sweeps_from(a)) * 1000 / max(knobs.at(a)[sweep["period"]], 10)   # 0 and 1 are where it began
        while t < b:
            inputs = knobs.at(t)
            period = max(inputs[sweep["period"]] / 1000, 0.01)
            way = 1 - abs(2 * (phase % 1) - 1)
            put(t, dict(inputs, sweep=way if not sweep["from"] else 1 - way), on)
            step = max(period / SWEEP_POINTS, SWEEP_S)
            t, phase = t + step, phase + step / period
    return out


def line(table, x):
    """The height at x of a line through the points of the table, held at its ends."""
    if x <= table[0][0]:
        return table[0][1]
    for (x0, y0), (x1, y1) in zip(table, table[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return table[-1][1]


def without_mix(kinds, found):
    """The moves of an effect for a plugin that has no mix: "mix" is 0 or 1, and the other knobs make up for it."""
    out = dict(found, mix=[], hz=[], damping=[])
    for (t, mix), (_, kind), (_, hz), (_, damping) in zip(*(found[key] for key in ("mix", "kind", "hz", "damping"))):
        how = kinds[int(kind)]
        if mix and "hz" in how:
            hz, damping = hz * line(how["hz"], mix), damping * mix + line(how["damping"], mix)
        for key, v in (("mix", float(mix >= how["on_from"])), ("hz", hz), ("damping", damping)):
            out[key].append((t, v))
    return out


def gated(sweep, knobs, a, b):
    """[(t, 0..1)] of a gate from a to b, with two points for each time it opens or shuts."""
    fade, out = sweep["fade_ms"] / 1000, [(a, 1.0)]

    def turn(t, to):
        """From t on it moves to `to`, from where it is by then."""
        for at, v in ((t, 1.0 - to), (t + fade, to)):
            if out[-1][0] < at < b:
                out.append((at, v))

    start, beat = a, knobs.sweeps_from(a)       # the first time is as long as it takes to be on the beat after it
    while start < b:
        inputs = knobs.at(start)
        period = max(inputs[sweep["period"]] / 1000, 0.01)
        period += beat - start if start == a else 0
        turn(start, 1.0)
        turn(start + period * value(sweep["open"], inputs), 0.0)
        start += period
    return out + [(b - 1e-6, out[-1][1])]


def slowed(sweep, knobs, a, b):
    """[(t, speed)] of a deck that is stopped from a on, up to b."""
    out, t, speed = [(a, 1.0)], a, 1.0
    while speed > 0 and t < b:
        inputs = knobs.at(t)
        if speed > sweep["slow_end"]:
            falls = (1 - sweep["slow_end"]) / value(sweep["slows"], inputs) / max(inputs[sweep["period"]] / 1000, 0.01)
            step = min(SWEEP_S, (speed - sweep["slow_end"]) / falls)
            speed -= step * falls
            speed = sweep["slow_end"] if speed - sweep["slow_end"] < 1e-9 else speed
        else:
            step = min(SWEEP_S, speed * sweep["end_s"] / sweep["slow_end"])
            speed = max(0.0, speed - step * sweep["slow_end"] / sweep["end_s"])
            speed = 0.0 if speed < 1e-9 else speed
        t += step
        out.append((t, speed))
    return [(t, v) for t, v in out if t < b] + [(b - 1e-6, out[-1][1])]


def lanes(spec, plugin, knobs, tempo, end):
    """{parameter: [(t, 0..1 of the lane)]} for the plugin's knobs, and "mix" and "level" as they are."""
    found, out = moves(spec, knobs, end), {}
    if "without_mix" in plugin:
        found = without_mix(plugin["without_mix"], found)
    for name, knob in plugin["knobs"].items():
        if name not in found:
            continue
        points = found[name]
        if "times" in knob:
            points = [(t, v * w) for (t, v), (_, w) in zip(points, found[knob["times"]])]
        if "lowered_by" in knob:
            points = [(t, v / math.sqrt(1 - w * w)) for (t, v), (_, w) in zip(points, found[knob["lowered_by"]])]
        out[name] = [(t, on_lane(knob, number(knob, v, tempo.per_beat(t)))) for t, v in points]
    return dict(out, **{name: found[name] for name in COMMON})


def on_lane(knob, n):
    low = knob.get("from", 0)
    return (n - low) / (knob["full"] - low)


def off_lane(knob, x):
    low = knob.get("from", 0)
    return round(low + x * (knob["full"] - low))


def number(knob, v, per_beat):
    """What the plugin stores for a value of a parameter. `per_beat` is seconds in a beat of the project."""
    if knob.get("beats"):
        v = v / 1000 / per_beat
    if "scale" in knob:
        n = v * knob["scale"]
    elif "curve" in knob:
        n = knob["one"] * math.log1p(max(v, 0) * math.expm1(knob["curve"])) / knob["curve"]
    else:
        table = sorted(knob["table"])
        i = min(max(bisect.bisect_right(table, [v, math.inf]) - 1, 0), len(table) - 2)
        (v0, n0), (v1, n1) = table[i:i + 2]
        v = min(max(v, table[0][0]), table[-1][0])
        if knob.get("words"):
            return n0 if v < v1 else n1
        n = n0 + (n1 - n0) * (math.log(v / v0) / math.log(v1 / v0) if knob.get("log") else (v - v0) / (v1 - v0))
    return min(max(n, knob.get("from", 0)), knob["full"])


def own(mixer, daw):
    """{(group, effect): what it does} of the effects of a player that this DAW has all the plugins for."""
    return {(group, name): dict(spec, knobs=group, name=name)
            for group, effects in (mixer.get("own_effects") or {}).items() for name, spec in effects.items()
            if all(part["block"] in (REPEAT, *daw.get("plugins", ())) for part in parts(spec))
            and not (daw.get("one_row") and side_by_side(spec))}


def side_by_side(spec):
    """Whether an effect needs more than one row of plugins; one that differs by side only does not."""
    ends = [part.get("to") for part in parts(spec) if "side" not in part["laws"]]
    return len(set(ends)) < len(ends)


def parts(spec):
    """What works side by side in an effect: itself, or each of its parts with what they have in common."""
    return [{**spec, **part, **{key: named({**spec.get(key, {}), **part.get(key, {})}, spec.get("shared", {}))
                                for key in ("laws", "off")}}
            for part in spec.get("parts") or [{}]]


def towards(spec):
    """The parts of an effect, each after the one it goes into."""
    left, out = parts(spec), []
    while left:
        out += [part for part in left if "to" not in part or part["to"] in [p["part"] for p in out]]
        left = [part for part in left if part not in out]
    return out
