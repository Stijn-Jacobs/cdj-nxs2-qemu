# SPDX-License-Identifier: GPL-2.0-or-later
"""Lays the logs of linked decks together. Every deck has a clock of its own, and
notes the beats and the beat numbers it hears from the others: the logs are put
beside the first one's by those.

A deck here has `player`, its number; `lines` and `heard`, set.jsonl's lines of
what it did and of what it heard, by its own clock; and beat_times(), the beats it
played as [(t, number of the beat in the track, beat in the bar)].
"""
import bisect
import statistics

STATUS_S = 0.3              # a player's status comes five times a second


def heard_late(sender, hearer):
    """How much later than on `sender`'s clock its beats are on `hearer`'s:
    (seconds, how far the beats are from that, how many), or None."""
    played = sender.beat_times()
    when = {}
    for t, number, _ in played:
        when.setdefault(number, []).append(t)
    rough = []
    for line in hearer.heard:
        value = line["value"]
        if value["player"] == sender.player and value.get("playing"):
            rough += [line["t"] - t for t in when.get(value.get("beat_number"), [])]
    if not rough:
        return None
    # A beat played twice gives a wrong difference as well as the right one: the
    # right ones are together. A status is up to STATUS_S old.
    rough.sort()
    start = max(rough, key=lambda a: bisect.bisect(rough, a + STATUS_S) - bisect.bisect_left(rough, a))
    fine = []
    for line in hearer.heard:
        value = line["value"]
        if value["player"] == sender.player and value["what"] == "beat":
            near = [line["t"] - t for t, _, beat in played if beat == value["beat"]]
            fine += [d for d in near if start - STATUS_S <= d <= start + STATUS_S]
    if not fine:
        return start, STATUS_S, 0
    middle = statistics.median(fine)
    return middle, statistics.median(abs(d - middle) for d in fine), len(fine)


def lay_together(decks):
    """Puts every deck's lines on the first one's clock. The decks that have
    nothing to go by keep their own and are returned."""
    placed, left = [(decks[0], 0.0)], decks[1:]
    while left:
        best = None
        for deck in left:
            for other, start in placed:
                late = heard_late(other, deck)
                early = heard_late(deck, other)
                for found, sign in ((late, -1), (early, 1)):
                    if found and (best is None or found[1:] < best[0][1:] and found[2]):
                        best = found, deck, start + sign * found[0]
        if best is None:
            break
        found, deck, start = best
        print("player %d starts %+.3f s from player %d, within about %.0f ms (%d beats)"
              % (deck.player, start, decks[0].player, 1000 * found[1], found[2]))
        placed.append((deck, start))
        left.remove(deck)
    first = min(start for _, start in placed)
    for deck, start in placed:
        for line in deck.lines[1:] + deck.heard:
            line["t"] = round(line["t"] + start - first, 6)
    return left
