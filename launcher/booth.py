# SPDX-License-Identifier: GPL-2.0-or-later
"""A booth: a mixer with players on its channels, as cdj.conf keeps it
(CDJ_BOOTH_*). Setup asks for one, launcher/booth_run.py starts it; what both
need to know of it is here, the summary they show included."""

from . import headphones, model

NONE = "none"
# How a machine of a booth does, in the words the start and its window both use.
STARTING, RUNNING, FAILED, STOPPED = "starting", "running", "did not come up", "stopped"
MAX_CHANNELS = model.MAX_CHANNELS
CHANNEL_KEYS = tuple("CDJ_BOOTH_CH%d" % n for n in range(1, MAX_CHANNELS + 1))
KEYS = ("CDJ_BOOTH_MIXER",) + CHANNEL_KEYS + ("CDJ_BOOTH_MASTER", "CDJ_BOOTH_HEADPHONES", "CDJ_BOOTH_CONTROLLER")


class Booth:
    """`channels` holds the player on each of the mixer's channels, or None."""

    def __init__(self, mixer, channels, master=headphones.DEFAULT, phones=headphones.OFF, controller=NONE):
        self.mixer = mixer
        self.channels = (list(channels) + [None] * mixer.channels)[:mixer.channels]
        self.master, self.headphones, self.controller = master, phones, controller

    @property
    def players(self):
        """[(channel number, player)]: the channel's number is the player's too."""
        return [(n, m) for n, m in enumerate(self.channels, 1) if m]

    @property
    def linked(self):
        """The channels whose players share Pro DJ Link: it takes two."""
        able = [n for n, m in self.players if m.supports("djlink")]
        return able if len(able) > 1 else []

    def values(self):
        ids = [m.id if m else NONE for m in self.channels]
        ids += [NONE] * (MAX_CHANNELS - len(ids))
        return dict(zip(KEYS, [self.mixer.id] + ids + [self.master, self.headphones, self.controller]))


def saved(values):
    """The Booth in cdj.conf's `values`, or None; ModelError when it names a
    machine there is no profile of."""
    if not values.get("CDJ_BOOTH_MIXER"):
        return None
    ids = [values.get(k) or NONE for k in CHANNEL_KEYS]
    return Booth(model.load(values["CDJ_BOOTH_MIXER"]), [None if i == NONE else model.load(i) for i in ids],
                 values.get("CDJ_BOOTH_MASTER") or headphones.DEFAULT,
                 values.get("CDJ_BOOTH_HEADPHONES") or headphones.OFF,
                 values.get("CDJ_BOOTH_CONTROLLER") or NONE)


def why_not(m):
    """Why `m` goes on no channel, or "". The sound of a player with an
    emulated DSP leaves QEMU through cdj_booth_tap.c; a Linux player's does not."""
    if m.is_mixer:
        return "it is a mixer"
    if m.kind == "all-in-one":
        return "it has a mixer of its own"
    if m.is_linux or not m.has_audio:
        return "its sound cannot reach a mixer yet"
    return ""


def twice(m):
    """Whether two of this player run side by side."""
    return m.supports("two_decks")


def default_player(n, players, before, first=""):
    """The player to offer for channel `n` of a booth nobody chose yet, given
    those on the channels `before` it: `first` (an id) or else the first there
    is, the same again on channel 2 where two of it run, and then nobody."""
    if n == 1:
        return next((m for m in players if m.id == first), players[0])
    if n > 2:
        return None
    one = before[0]
    return one if one and twice(one) else next((m for m in players if m is not one), None)


def default_mixer(mixers):
    """The mixer to take of `mixers` when none is named: the newest that mixes
    a booth, else one that is listed, else the one furthest along."""
    return min(mixers, key=lambda m: (not m.mixes_a_booth, not m.listed, m.id != model.DEFAULT_MIXER), default=None)


def example(mixers):
    """The booth a dry run shows where none is saved."""
    mixer, player = default_mixer(mixers), model.load(model.DEFAULT)
    return mixer and Booth(mixer, [player] * min(2, mixer.channels))


def label(n, m):
    return "%s, player %d" % (m.title, n)


def sticks(booth):
    """{channel: where its music comes from}. There is one stick image; linked
    players browse it on the first of them, any other gets a copy."""
    out, seen, linked = {}, False, False
    for n, m in booth.players:
        if not m.has_stick:
            out[n] = "no USB stick"
            continue
        joins = n in booth.linked
        out[n] = "same stick, Pro DJ Link" if joins and linked else "own copy of the stick" if seen else "USB stick 1"
        seen, linked = True, linked or joins
    return out


def drawing(booth):
    """The booth in lines of text, under 60 columns but for a long device name."""
    music = sticks(booth)
    names = {n: label(n, m) for n, m in booth.players}
    width = max([len(s) for s in names.values()] or [0])
    lines = [booth.mixer.title]
    for n in range(1, booth.mixer.channels + 1):
        lines.append("  CH %d   " % n + ("%-*s   %s" % (width, names[n], music[n]) if n in names else "not connected"))
    return lines + ["  Master      %s" % booth.master, "  Headphones  %s" % booth.headphones,
                    "  Controller  %s" % booth.controller]


def _number(threads):
    return ("%.1f" % threads).replace(".0", "")


def load(booth, threads):
    """(whether it is too much, the lines that say so) for a computer of
    `threads` CPU threads. It counts measured loads only (MODEL_HOST_THREADS)
    and names the machines that have none."""
    machines = [booth.mixer] + [m for _n, m in booth.players]
    unknown = list(dict.fromkeys(m.title for m in machines if not m.host_threads))
    total = sum(m.host_threads for m in machines)
    if total > threads:
        lines = ["This booth is too much for this computer: it takes",
                 "%s %s CPU threads, and there are %d."
                 % ("at least" if unknown else "about", _number(total), threads)]
        left, out = total, []
        for n, m in reversed(booth.players):
            if left <= threads or len(out) == len(booth.players) - 1:
                break
            if m.host_threads:
                left -= m.host_threads
                out.append("CH %d (%s)" % (n, m.title))
        if left <= threads:
            lines += ["Leave out %s:" % " and ".join(out),
                      "then it takes %s %s." % ("at least" if unknown else "about", _number(left))]
        else:
            lines.append("One player on this mixer is already too much.")
        return True, lines
    if unknown:
        return False, ["Can this computer carry it? Not known: the load was not", "measured yet for the:"] + [
            "  " + title for title in unknown] + ["If the sound stutters, take a player off a channel."]
    return False, ["Can this computer carry it? Yes, by what was measured: it",
                   "takes about %s of its %d CPU threads." % (_number(total), threads)]
