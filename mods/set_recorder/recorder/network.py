# SPDX-License-Identifier: GPL-2.0-or-later
"""Recording linked decks, from what they send on their network.

The tcnet mod (mods/tcnet) has each deck broadcast its play position, track
length and play state every 20 ms, with its own clock, and its track's
rekordbox id once a second. A listener on the decks' segment writes that down
as set.jsonl (SETLOG.md), with copies of the tracks, for all decks at once. The
mixer is not on the network, so there are no faders and no master.wav.

The keys held together for a second on any deck start a recording and the next
time stop it. They are read from the log of the deck's MAIN QEMU, which names
every key it takes, whether the window, the app or a controller sent it. With a
folder named at the start the recording goes on from then to the end instead.

In the player's record.json:

  keys          {"held": the two keys}
  keylock_lamp  the lamp that is lit while key lock is on
  knobs         the knobs of the tcnet mod that make the decks send this
  tcnet_name    a deck's name in its packets, up to its player number
"""
import os
import re
import socket
import statistics
import struct
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from launcher.beside import Beside
from launcher.chain import nonempty, say
from launcher.wire import udp_payload

from . import players, setfolder

HOLD_S = 1.0

STATUS_PORT, TCNET_PORT, TCNET_TIME_PORT = 50002, 60000, 60001
OPT_IN, STATUS, TIME = 2, 5, 254    # TCNet's message types
LOOPING, CUED, CUE_PLAY = 4, 6, 7   # its layer states
UPTIME_WRAP = 12 * 3600

# The DSP and MAIN run in turns of up to LATE_S, so a position is up to that old.
LATE_S = 0.016
JUMP_S = 0.045      # a position this far from where the deck was going was moved, not played
STILL_S = 0.06      # a deck whose position has not changed for this long stands
SMOOTH_S = 0.15     # a position is the line through those this far around it
POS_S = 0.05        # between two pos lines
SHORT_S = 0.06      # a move shorter than this is no playing
TRACK_S = 3.0       # how long after a track changes its id may come, so how long a line waits
SILENT_S = 2.0      # a deck not heard for this long no longer gives the set its clock
OFFSET_S = 0.005    # what two decks' clocks may shift against each other before it counts
SLIP_S = 0.06       # and while the deck plays; more than JUMP_S


class DeckClock:
    """A deck's clock in seconds, from the microseconds into its second that every
    packet carries and the whole seconds in its Opt-IN."""

    def __init__(self):
        self.second = self.at = self.heard = self.base = None
        self.lags = deque(maxlen=100)

    def time(self, micros, now):
        part = micros / 1e6
        if self.at is None:
            self.second = 0
        else:
            self.second = round(self.at + now - self.heard - part)
        self.at, self.heard = self.second + part, now
        self.lags.append(now - self.at)
        return self.at

    def uptime(self, seconds):
        """The whole seconds of the packet time() was last given: after a long gap
        the host's clock may have named the wrong one."""
        if self.base is None:
            self.base = seconds - self.second
        off = (seconds - self.second - self.base + UPTIME_WRAP // 2) % UPTIME_WRAP - UPTIME_WRAP // 2
        if off:
            self.second += off
            self.at += off
            self.lags.clear()
            self.lags.append(self.heard - self.at)

    def lag(self):
        """How far it is behind the host's clock, over its last two seconds."""
        return statistics.median(self.lags)

    def packet(self, data, now):
        """Any TCNet packet of the deck."""
        self.time(struct.unpack_from("<I", data, 20)[0], now)
        if data[7] == OPT_IN and len(data) >= 30:
            self.uptime(struct.unpack_from("<H", data, 28)[0])


class SetClock:
    """The set's time: the clock of one deck, the one the recording was started on,
    with the others' laid on it by what arrives together.

    A deck that plays keeps the place it got when it began: its own clock is exact,
    and how soon its packets arrive is not. Only a deck that is SLIP_S off was
    really held up, and that is a jump."""

    def __init__(self, clocks, deck=None):
        self.clocks, self.deck, self.begun = clocks, deck, None
        self.offsets = {}
        self.heard = None

    def time(self, deck, now, moving=False):
        """The set time of the packet the deck's clock was last given, None while the
        set has not begun."""
        own = self.clocks[deck].at
        if self.begun is None:
            self.begun = now
        if self.heard is None:
            if self.deck not in (None, deck) and now - self.begun < SILENT_S:
                return None
            self.deck, self.offsets[deck] = deck, -own
        elif deck != self.deck and now - self.heard > SILENT_S and deck in self.offsets:
            self.deck = deck
        if deck == self.deck:
            self.heard = now
        else:
            offset = self.offsets[self.deck] + self.clocks[deck].lag() - self.clocks[self.deck].lag()
            if deck not in self.offsets or abs(offset - self.offsets[deck]) > (SLIP_S if moving else OFFSET_S):
                self.offsets[deck] = offset
        return own + self.offsets[deck]


class Run:
    """Positions of a deck that moved without a jump."""

    def __init__(self, t, position, came_from=None):
        self.points = [(t, position)]
        self.states = set()
        self.came_from = came_from  # where a deck that played was going when it jumped here
        self.told = None            # the set time of its last pos line
        self.next = 0

    def at(self, t):
        return self.line(t)[0]

    def line(self, t):
        """(where it was, its speed) at `t`, by the line through the positions around it."""
        near = [p for p in self.points if abs(p[0] - t) <= SMOOTH_S]
        if len(near) < 3:
            return min(self.points, key=lambda p: abs(p[0] - t))[1], 0.0
        mx, my = statistics.fmean(x for x, _ in near), statistics.fmean(y for _, y in near)
        spread = sum((x - mx) ** 2 for x, _ in near)
        speed = sum((x - mx) * (y - my) for x, y in near) / spread
        return my + (t - mx) * speed, speed


class DeckLog:
    """One deck's play, pos, jump and stop lines. `line`(t, event, value) takes them."""

    def __init__(self, line):
        self.line = line
        self.run = None
        self.last = None            # (set time, position) of the last packet
        self.still = None           # since when the position is the same
        self.length = self.state = None
        self.changed = None         # when its track last changed: a new length, or no track

    def time(self, t, position, length, state):
        """A Time packet: position and length in seconds."""
        if self.last and t <= self.last[0]:
            return
        if length != self.length or (state == 0 and self.state != 0):
            self.changed = t
        if length != self.length:
            self.end()
            self.last = None
        self.length, self.state = length, state
        if self.last is None:
            self.last, self.still = (t, position), t
            self.line(t, "pos", round(position, 4))
            return
        last_t, last = self.last
        self.last = t, position
        if position != last:
            self.still = t
        if self.run is None:
            self._standing(t, position, last_t, last)
        else:
            self._moving(t, position, last_t, last)
        if self.run:
            self.run.states.add(state)
            self._tell(t - SMOOTH_S)

    def _standing(self, t, position, last_t, last):
        moved = position - last
        if abs(moved - (t - last_t)) > JUMP_S and moved:
            self.line(t, "pos", round(position, 4))
        elif moved:
            # It began between the two packets.
            self.run = Run(max(last_t, t - abs(moved)), last)
            self.run.points.append((t, position))

    def _moving(self, t, position, last_t, last):
        run = self.run
        if t - self.still > STILL_S:
            run.points = [p for p in run.points if p[0] <= self.still]
            self.end()
            return
        speed = 1.0
        if t - last_t > 2 * SMOOTH_S:       # packets were lost: the speed counts
            before = last_t - SMOOTH_S
            speed = run.line(before)[1] if run.points[0][0] < before else 1.0
        goes_to = last + speed * (t - last_t)
        if position != last and abs(position - goes_to) > JUMP_S:
            came_from = run.at(last_t) + speed * (t - last_t)
            self._tell(None)
            self.run = Run(t, position, None if run.told is None else came_from)
        else:
            run.points.append((t, position))

    def _tell(self, until):
        """The lines of the run up to `until`, all of it with None."""
        run = self.run
        while run.next < len(run.points):
            t = run.points[run.next][0]
            if until is not None and t > until:
                break
            if run.told is None:
                if run.came_from is None and run.points[-1][0] - run.points[0][0] < SHORT_S:
                    break
                self._begin(t)
            elif t - run.told >= POS_S:
                self.line(t, "pos", round(run.at(t), 4))
                run.told = t
            run.next += 1
        if run.next > 200:
            # The far past is told and no longer needed.
            keep = run.next - 100
            run.points, run.next = run.points[keep:], 100

    def _begin(self, t):
        run, to = self.run, round(self.run.at(t), 4)
        if run.came_from is not None:
            why = "?"
            if run.states & {CUED, CUE_PLAY}:
                why = "cue"
            elif to < run.came_from and LOOPING in run.states:
                why = "loop"
            self.line(t, "jump", {"from": round(run.came_from, 4), "to": to, "why": why})
        else:
            self.line(t, "play", to)
        run.told = t

    def end(self):
        """The deck stands, has another track or is not heard any more."""
        if self.run:
            self._tell(None)
            run, self.run = self.run, None
            t, position = run.points[-1]
            if run.told is None:
                self.line(t, "pos", round(position, 4))
                return
            # The last position is exact, those before it were a little old: it ends where their line gets there.
            at, speed = run.line(t)
            if speed > 0.5:
                t = max(run.told, t + min(max((position - at) / speed, -LATE_S), LATE_S))
            self.line(t, "stop", round(position, 4))


class LinkLog:
    """The packets of all decks as set.jsonl. `track`(id, seconds) gives a load line's
    value, off this thread; `starter` is the deck whose clock the set has. `clocks`
    are those of the decks heard before it began; `name` is what tcnet_deck() takes."""

    def __init__(self, player, write, track, name, starter=None, clocks=None):
        self.lines, self.track, self.name = setfolder.Lines(write), track, name.encode()
        self.own = {} if clocks is None else clocks
        self.clock = SetClock(self.own, starter)
        self.decks, self.now = {}, {}
        self.loaded, self.told, self.sources = {}, {}, {}
        self.reader = ThreadPoolExecutor(1)
        self.last = 0.0
        self.line(0, 0, "set", {"version": 1, "clock": "deck", "player": player}, before=True)

    def line(self, t, deck, event, value, before=False):
        t = max(t, 0.0)
        self.lines.add(t, {"t": round(t, 6), "deck": deck, "event": event, "value": value}, before)

    def packet(self, port, data, now):
        if port == STATUS_PORT:
            self._link_status(data, now)
        elif port in (TCNET_PORT, TCNET_TIME_PORT):
            deck = tcnet_deck(data, self.name)
            if deck:
                self._tcnet(deck, data, now)

    def _tcnet(self, deck, data, now):
        self.own.setdefault(deck, DeckClock()).packet(data, now)
        kind, layer = data[7], deck - 1
        if kind == STATUS and len(data) >= 300:
            self._status(deck, struct.unpack_from("<I", data, 50 + 4 * layer)[0], now)
        elif kind == TIME and len(data) >= 162:
            t = self.clock.time(deck, now, deck in self.decks and self.decks[deck].run is not None)
            if t is None:
                return
            if deck not in self.decks:
                self.decks[deck] = DeckLog(lambda t, event, value: self.line(t, deck, event, value))
            position, length = (struct.unpack_from("<I", data, o + 4 * layer)[0] / 1000 for o in (24, 56))
            self.now[deck], self.last = t, max(self.last, t)
            self.decks[deck].time(t, position, length, data[96 + layer])
            self.lines.write_until(self.last - TRACK_S)

    def _status(self, deck, number, now):
        """The rekordbox id of the deck's track, 0 for none."""
        log = self.decks.get(deck)
        if not log:
            return
        source = self.sources.get(deck)
        if source and now - source[2] > SILENT_S:
            source = None           # there is no other player to send it to
        if source and source[1] != number:
            return                  # it is still of the track before
        track = (source[0] if source else deck, number) if log.length else None
        if track == self.loaded.get(deck):
            return
        self.loaded[deck] = track
        t = log.changed if self.now[deck] - log.changed < TRACK_S else self.now[deck]
        if track:
            value = self.reader.submit(self._track, track, log.length)
            for _key, line in self.lines.waiting:
                if line["deck"] == deck and line["event"] == "load" and line["t"] >= round(t, 6):
                    line["value"] = value       # the length was the new track's already, the id not yet
                    return
        self.line(t, deck, "load" if track else "unload", value if track else None, before=True)

    def _track(self, track, seconds):
        player, number = track
        if number and player in self.decks:
            return self.track(number, seconds)
        return {"file": "track %d of player %d" % (number, player) if number else "a track that is not in the stick's database",
                "duration": seconds}

    def _link_status(self, data, now):
        """A player's Pro DJ Link status: the player its track is loaded from, and its pitch."""
        if len(data) < 0xA8 or data[:10] != b"Qspt1WmJOL" or data[10] != 0x0A or data[0x24] not in self.decks:
            return
        deck = data[0x24]
        self.sources[deck] = data[0x28] or deck, struct.unpack_from(">I", data, 0x2C)[0], now
        self.tell(deck, "rate", round(struct.unpack_from(">I", data, 0x8C)[0] / 0x100000, 6))

    def tell(self, deck, event, value):
        """A line when the value is another than the last."""
        if deck in self.now and self.told.get((deck, event)) != value:
            t = self.now[deck] if (deck, event) in self.told else 0.0
            self.told[deck, event] = value
            self.line(t, deck, event, value)

    def close(self):
        for log in self.decks.values():
            log.end()
        self.lines.write_until(None)
        self.reader.shutdown()


def tcnet_deck(data, name):
    """The player number of a deck's TCNet packet, None when it is not from a
    deck of that name."""
    number = 8 + len(name)
    if len(data) < 24 or data[4:7] != b"TCN" or data[8:number] != name:
        return None
    return data[number] - 0x30 if 0x31 <= data[number] <= 0x34 else None


class HeldKeys:
    """Whether `keys`, (byte, bit) of the panel report each, have been held together
    for HOLD_S, from the lines of a deck's MAIN log."""

    LINE = re.compile(rb"panel: live key '(\w+):(\w+):(\d+)(?::(\w+))?' at \d+ ms")

    def __init__(self, keys):
        self.keys = keys
        self.down = {}              # key: when it lapses, None while held
        self.since, self.fired = None, False

    def lines(self, lines, now):
        for line in lines:
            m = self.LINE.search(line)
            if not m:
                continue
            key, op = (int(m[1], 0), int(m[2], 0)), m[4] or b"or"
            if key not in self.keys:
                continue
            if op == b"hold":
                self.down[key] = None
            elif op == b"rel":
                self.down.pop(key, None)
            elif op == b"or":
                self.down[key] = now + (int(m[3]) or 120) / 1000

    def poll(self, now):
        """True once for each time they are held."""
        self.down = {key: until for key, until in self.down.items() if until is None or now < until}
        if len(self.down) < len(self.keys):
            self.since, self.fired = None, False
        elif self.since is None:
            self.since = now
        elif now - self.since >= HOLD_S and not self.fired:
            self.fired = True
            return True
        return False


class Tail:
    """The whole lines a file gets from now on. It is not kept open, so that the
    program that writes it can also replace it."""

    def __init__(self, path):
        self.path, self.at, self.left = path, 0, b""

    def lines(self):
        try:
            size = os.path.getsize(self.path)
            if size < self.at:
                self.at, self.left = 0, b""
            if size == self.at:
                return []
            with open(self.path, "rb") as f:
                f.seek(self.at)
                data = f.read()
        except OSError:
            return []
        self.at += len(data)
        *lines, self.left = (self.left + data).split(b"\n")
        return lines


class LinkRecorder:
    """Listens while the decks run, and records when asked to. `tags` are the decks'
    names in order, `folder` the one to record into from the start on."""

    def __init__(self, player, group, tags, stick, logs, relay_port, scripts, tmp, folder="", base=""):
        spec = players.load(player.id)
        self.title, self.group, self.tags, self.stick = player.title, group, tags, stick
        self.name, self.how = spec["tcnet_name"], spec["how"]
        self.key_lock_lamp = players.lamp(player.id, spec["keylock_lamp"])
        held = [players.key(player.id, name) for name in spec["keys"]["held"]]
        self.relay_port, self.scripts, self.tmp = relay_port, scripts, tmp
        self.folder, self.base = folder, base
        self.keys = [] if folder else [(HeldKeys([(k.off, k.mask) for k in held]), Tail(log)) for log in logs]
        self.log = self.file = self.since = None
        self.into, self.closing = "", []
        self.clocks = {}            # each deck's DeckClock
        self.numbers = {}           # the player number of each deck heard, by its place
        self.key_lock = {}          # and its MASTER TEMPO lamp
        self.lock = threading.RLock()
        self.closed = False
        self.sock = None
        self.threads = [threading.Thread(target=t, daemon=True) for t in (self._listen, self._lamps, self._watch)]

    def start(self):
        for path in [tail.path for _keys, tail in self.keys]:
            if os.path.exists(path):        # an earlier start's
                os.remove(path)
        sys.path[:0] = [os.path.join(self.scripts, "net"), os.path.join(self.scripts, "run")]
        import segment
        self.sock = segment.join_group(*segment.split_group(self.group))
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        self.sock.settimeout(0.5)
        if self.folder:
            self._begin(self.folder, None)
        else:
            say("to record the set: %s" % self.how)
        for thread in self.threads:
            thread.start()

    def _listen(self):
        while not self.closed:
            try:
                got = udp_payload(self.sock.recv(65535))
            except socket.timeout:
                continue
            except OSError:
                return
            if got and got[0] in (STATUS_PORT, TCNET_PORT, TCNET_TIME_PORT):
                self.packet(got[0], got[1], time.monotonic())

    def packet(self, port, data, now):
        with self.lock:
            deck = tcnet_deck(data, self.name.encode()) if port != STATUS_PORT else None
            if deck and deck not in self.numbers.values():
                # With two decks each has its place's number; one deck has any.
                self.numbers[deck - 1 if len(self.tags) > 1 else 0] = deck
            if self.log:
                self.log.packet(port, data, now)
                self._tell_lamps()
            elif deck:
                self.clocks.setdefault(deck, DeckClock()).packet(data, now)

    def _tell_lamps(self):
        for place, lit in self.key_lock.items():
            if place in self.numbers:
                self.log.tell(self.numbers[place], "keylock", lit)

    def _lamps(self):
        """The key lock lamp, from the relay every panel frame passes."""
        byte, bit = self.key_lock_lamp
        while not self.closed:
            try:
                with socket.create_connection(("127.0.0.1", self.relay_port), timeout=2) as s:
                    s.settimeout(None)
                    for line in s.makefile("rb"):
                        words = line.split()
                        if (len(words) == 4 and words[1:3] == [b"state", b"pnl"] and len(words[3]) >= 2 * byte + 2
                                and words[0].decode() in self.tags):
                            lit = bool(int(words[3][2 * byte:2 * byte + 2], 16) & bit)
                            self.key_lock[self.tags.index(words[0].decode())] = lit
            except (OSError, ValueError):
                pass
            time.sleep(1)

    def _watch(self):
        """The keys, and the time shown in the app."""
        shown = None
        while not self.closed:
            now = time.monotonic()
            for place, (keys, tail) in enumerate(self.keys):
                keys.lines(tail.lines(), now)
                if keys.poll(now):
                    self.press(place)
            seconds = int(now - self.since) if self.log else None
            if seconds != shown:
                self._show("off" if seconds is None else "%d link 0 0" % seconds)
                shown = seconds
            time.sleep(0.05)

    def _show(self, what):
        import cdj_panelsock
        try:
            cdj_panelsock.send("%s/cdj-panel-state-%s.sock" % (self.tmp, self.tags[0]), "rec " + what)
        except OSError:
            pass

    def press(self, place):
        """The keys were held on the deck at that place: every deck's recording starts, or stops."""
        with self.lock:
            if self.log:
                self._end()
                return
            try:
                os.makedirs(self.base, exist_ok=True)
                self._begin(setfolder.new_folder(self.base), self.numbers.get(place))
            except OSError as e:
                say("cannot record: %s" % e)

    def _begin(self, folder, starter):
        os.makedirs(folder, exist_ok=True)
        self.file = open(os.path.join(folder, setfolder.LOG), "w", 1, encoding="utf-8", newline="\n")
        self.log = LinkLog(self.title, setfolder.writer(self.file), setfolder.Tracks(folder, [("", self.stick)]).by_id,
                           self.name, starter, self.clocks)
        self.into, self.since = folder, time.monotonic()
        say("recording to %s" % folder)

    def _end(self):
        log, file, folder = self.log, self.file, self.into
        self.log = None

        def finish():
            log.close()
            file.close()
            if not log.decks:
                say("nothing was recorded: no deck was heard on the network")
                return
            say("the set is in %s: %s" % (folder, time.strftime("%H:%M:%S", time.gmtime(log.last))))
            setfolder.export(folder)
        # Writing the project takes a while, and the decks play on.
        closing = threading.Thread(target=finish, name="record close")
        closing.start()
        self.closing.append(closing)

    def close(self):
        """Once the decks have ended."""
        self.closed = True
        with self.lock:
            if self.log:
                self._end()
        for thread in self.closing:
            thread.join()
        if self.sock:
            self.sock.close()


class Network(Beside):
    """The recorder of a start, for all its decks."""

    def __init__(self, start):
        self.given, self.recorder = start, None
        # What the decks need to be heard.
        start.conf["CDJ_DJLINK"] = "1"
        start.env.update({knob: "1" for knob in players.load(start.player.id)["knobs"]})

    @staticmethod
    def problem(start):
        """Why the decks of this start cannot be recorded, or ""."""
        if start.conf["CDJ_DJLINK"] not in ("0", "1"):
            return "a set is recorded from the decks' own network only, not with CDJ_DJLINK=%s" % start.conf["CDJ_DJLINK"]
        return ""

    def start(self, running):
        lay, c, env = self.given.lay, self.given.conf, self.given.env
        tags = ["%s%d" % (c["CDJ_NAME"], n) for n in range(1, int(c["CDJ_DECKS"]) + 1)]
        logs = [os.path.join(nonempty(env, "LOGDIR", lay.tmp), "bridge-main-%s.log" % tag) for tag in tags]
        if nonempty(env, "MEDIA_MODE", "img") == "img":
            stick = nonempty(env, "MEDIA_IMG_SRC", lay.usb_image)
        else:
            stick = nonempty(env, "MEDIADIR", os.path.join(lay.extract, "usbmedia3"))
        self.recorder = LinkRecorder(self.given.player, env["GROUP"], tags, stick, logs, int(env["RELAY_PORT"]),
                                     lay.scripts, lay.tmp, self.given.option, setfolder.folder_base(env))
        self.recorder.start()

    def close(self):
        if self.recorder:
            self.recorder.close()
