# SPDX-License-Identifier: GPL-2.0-or-later
"""The booth's audio bus: up to four emulated decks in, one mixer DSP out.

Each deck QEMU started with CDJ_BOOTH=127.0.0.1:<port>[:<channel>] sends its
PCM here (hw/dj/common/cdj_booth_tap.h has the wire). The hub joins the decks
into the frame c6747run's -pcmlink takes, up to four stereo pairs of little-endian
32-bit full-scale samples, pair k from the deck on channel k, and writes the
frames the DSP returns to a WAV, and its master to the mixer's board, which
plays it (--speakers), and its headphones as well (--phones).

Lockstep, the only clock mode: a frame goes to the DSP once every connected
deck has delivered it, and no more than --window frames go out that the DSP
has not yet answered (it takes one frame in for each it sends out). A deck
that is ahead stalls on its socket until the slowest one, the DSP included,
catches up, so the booth runs at the slowest part's speed and the output does
not depend on how the host schedules the processes. Without the window a DSP
slower than the decks would only drop what it cannot take (c6747run skips
input that is more than 22050 frames behind). Start c6747run with -pcmwait -1
so it waits for a frame as long as the hub is there: by default it runs on
with silence after 20 ms, and the frames it then puts out have no input. A channel
nobody is on carries silence; a deck that connects after the start joins at
the frame the booth is at, and one that hangs up is dropped once its last
frames are used.

With --silence nobody has to be there: while no deck is, the hub sends silence
at real time (--rate frames a second), so that a mixer without players starts
and runs as one with players; the first deck takes over the pace, and when the
last one goes the silence does again.

    python3 . launcher.booth_hub --listen 41900 --dsp 41870 --decks 2 --wav out.wav
    ... --tone 1:1000:-20      channel 1 is a sine instead of a deck
    ... --silence --rate 96000     a mixer that runs at 96 kHz, players or not

With --trims the hub is also the wire from the players to the converters of a
mixer whose TRIM knobs sit on it (its mixer_panel.json has a "line_trim").
"""
import argparse
import array
import json
import math
import os
import signal
import socket
import struct
import sys
import threading
import time
import wave

from launcher.mixer_relay import initial, moved

MAGIC = b"CBTH"
HELLO = struct.Struct("<4sBBH")
BLOCK = struct.Struct("<IHH")
TAKEN = struct.Struct("<I")
CHANNELS = 4
FRAME_BYTES = 4                 # one deck frame: int16 left, right
STEP = 256                      # frames per frame-group sent to the DSP
CATCH_UP = 0.05                 # seconds of silence the hub makes up for after it was held up
HOLD = 16 * STEP                # frames a deck may be ahead before its socket is left unread
# What the system may hold of a deck's socket, 93 ms. Left to themselves macOS and
# Linux let it grow to megabytes: a deck beside a mixer slower than real time then
# runs on, and its sound comes seconds late. macOS holds 320 KB all the same, so a
# deck also hears how many of its frames the hub has had (TAKEN).
SOCKET_BYTES = 16384
RECORD_S = 30                   # seconds of sound a recording keeps while its file takes none


class DeckStream:
    """One deck's bytes in, its frames out. The hello and the blocks arrive in
    pieces of any size."""

    def __init__(self):
        self.raw = bytearray()
        self.channel = None
        self.version = None
        self.rate = None
        self.frames = bytearray()
        self.first = None           # the deck's own count of the first frame it sent
        self.next = None            # the count the next block must start at
        self.lost = 0               # frames the deck counted that never arrived
        self.sent = 0
        self.closed = False

    def feed(self, data):
        self.raw += data
        if self.channel is None:
            if len(self.raw) < HELLO.size:
                return
            magic, version, channel, rate = HELLO.unpack_from(self.raw)
            if magic != MAGIC or version not in (1, 2) or channel >= CHANNELS:
                raise ValueError("not a booth deck: %r version %d channel %d" % (magic, version, channel))
            self.channel, self.version, self.rate = channel, version, rate
            del self.raw[:HELLO.size]
        while len(self.raw) >= BLOCK.size:
            first, count, _ = BLOCK.unpack_from(self.raw)
            end = BLOCK.size + count * FRAME_BYTES
            if len(self.raw) < end:
                return
            if self.next is None:
                self.first = first
            elif first != self.next:
                self.lost += (first - self.next) & 0xFFFFFFFF
            self.next = (first + count) & 0xFFFFFFFF
            self.frames += self.raw[BLOCK.size:end]
            self.sent += count
            del self.raw[:end]

    def have(self):
        return len(self.frames) // FRAME_BYTES

    def take(self, n):
        out = bytes(self.frames[:n * FRAME_BYTES])
        del self.frames[:n * FRAME_BYTES]
        return out


class Tone:
    """A sine on a channel in place of a deck, always as far ahead as asked."""

    def __init__(self, channel, hz, db, rate=44100):
        self.channel, self.rate = channel, rate
        self.amp = 32767 * 10 ** (db / 20)
        self.step = 2 * math.pi * hz / rate
        self.at = 0
        self.sent = 0
        self.lost = 0
        self.closed = False

    def have(self):
        return 1 << 30

    def take(self, n):
        out = bytearray()
        for k in range(self.at, self.at + n):
            s = int(round(self.amp * math.sin(self.step * k)))
            out += struct.pack("<hh", s, s)
        self.at += n
        self.sent += n
        return bytes(out)


def trim_table(image):
    """The gains by which a mixer's DSP program turns its digital inputs up
    and down, one for each of TRIM's 256 steps, found in the program's image by
    their shape: they never fall, begin at 0, end at exactly 1 and have the
    centre 9 dB under that, the +9 dB of the knob's scale. None if there is not
    exactly one such row."""
    size, top, found = struct.calcsize("<256f"), struct.pack("<2f", 1, 1), set()
    at = image.find(top)
    while at >= 0:
        start = at + len(top) - size
        if start >= 0 and image[start:start + 4] == bytes(4):
            row = struct.unpack_from("<256f", image, start)
            if all(low <= high for low, high in zip(row, row[1:])) and abs(20 * math.log10(row[128] or 1) + 9) < 0.5:
                found.add(row)
        at = image.find(top, at + 1)
    return found.pop() if len(found) == 1 else None


class LineTrims:
    """What the TRIM knobs of a mixer do to a player's sound before its
    converters, by the layout's "line_trim" (launcher/mixer_panel.py) and the
    table of the mixer's own program (trim_table). They turn as the user turns
    them: the relay (mixer_relay.py) tells this as it tells a window."""

    FULL = 1 << 16              # a 16-bit sample as the high half of a word

    def __init__(self, lay, table):
        self.spec, self.table = lay["line_trim"], table
        self.fields = {f["name"]: f for f in lay["fields"]}
        self.controls = initial(lay)
        self.scales = self.work_out()

    def work_out(self):
        return [self.scale(n + 1) for n in range(CHANNELS)]

    def scale(self, n):
        source, knob = self.fields["ch%d_input" % n], self.fields["ch%d_trim" % n]
        if self.controls[source["at"]] & source["mask"] not in self.spec["inputs"]:
            return self.FULL
        # A knob has no steps: between two of the table's it is in between.
        first, last = self.spec["travel"]
        reading = int.from_bytes(self.controls[knob["at"]:knob["at"] + 2], "little")
        place = (reading - first) * (len(self.table) - 1) / (last - first)
        place = min(max(place, self.spec["from_step"]), len(self.table) - 1)
        step = min(int(place), len(self.table) - 2)
        return round(self.FULL * (self.table[step] + (self.table[step + 1] - self.table[step]) * (place - step)))

    def hear(self, line):
        """A line of the relay's: <tag> sent p<off>:<val>:<op>."""
        words = line.split()
        if len(words) == 3 and words[1] == "sent":
            self.turn(moved(self.controls, words[2]))

    def turn(self, controls):
        """The mixer's controls frame as it is now."""
        self.controls = controls
        self.scales = self.work_out()

    def follow(self, port, stop):
        """Hears the relay for as long as the hub runs."""
        while not stop.is_set():
            try:
                with socket.create_connection(("127.0.0.1", port)) as s, s.makefile("r", encoding="ascii", errors="replace") as lines:
                    for line in lines:
                        self.hear(line)
            except OSError:
                pass
            stop.wait(0.5)


def line_trims(lay, image):
    """The LineTrims of a mixer of that layout with the DSP program in that
    file; None for a mixer without them, or when the program has no table."""
    if "line_trim" not in lay:
        return None
    with open(image, "rb") as f:
        table = trim_table(f.read())
    if not table:
        print("no TRIM table in %s: TRIM does nothing on LINE and PHONO" % image, flush=True)
    return LineTrims(lay, table) if table else None


class Lockstep:
    """The decks on their channels, and the frame groups they make together."""

    def __init__(self, expect=1, pairs=CHANNELS, record=None, silence=0, trims=None):
        self.expect = expect        # decks to wait for before the first group
        self.pairs = pairs          # stereo pairs in a frame: the DSP's -pcmin lanes / 2
        self.record = record        # called with (channel, pcm) for what each deck contributes to a group
        self.silence = silence      # frames a second of silence while no deck is there; 0 = wait for the decks
        self.trims = trims          # LineTrims, or None: the players' sound as it is
        self.due = None             # when the next group of silence goes out
        self.lock = threading.Condition()
        self.decks = {}
        self.started = bool(silence)
        self.groups = 0

    def add(self, deck):
        with self.lock:
            if deck.channel in self.decks:
                raise ValueError("channel %d is taken" % deck.channel)
            self.decks[deck.channel] = deck
            self.lock.notify_all()

    def drop(self, deck):
        with self.lock:
            deck.closed = True
            self.lock.notify_all()

    def room(self, deck):
        """May the deck's socket be read: it is not further ahead than HOLD."""
        return deck.have() < HOLD

    def wake(self):
        with self.lock:
            self.lock.notify_all()

    def pull(self, n=STEP, timeout=None):
        """The next n frames as the DSP takes them, 4 * CHANNELS * 2 bytes a
        frame, or None when there are no decks left to wait for. Waits until
        every deck present has n frames, or has hung up with fewer, which ends
        it; with silence and no deck, until the group is due."""
        end = None if timeout is None else time.monotonic() + timeout
        with self.lock:
            while True:
                live = [d for d in self.decks.values() if not d.closed or d.have() >= n]
                if not self.started and len(self.decks) >= self.expect:
                    self.started = True
                now = time.monotonic()
                due = None
                if self.started:
                    if not live and not self.silence:
                        return None
                    if not live and self.due is not None and now < self.due:
                        due = self.due - now
                    elif all(d.have() >= n for d in live):
                        break
                left = None if end is None else end - now
                if left is not None and left <= 0:
                    return b""
                self.lock.wait(min((t for t in (left, due) if t is not None), default=None))
            if self.silence:
                late = self.due is not None and not live
                self.due = (max(self.due, now - CATCH_UP) if late else now) + n / self.silence
            pairs = {d.channel: d.take(n) for d in live}
            for d in [d for d in self.decks.values() if d not in live]:
                del self.decks[d.channel]
            self.groups += 1
        if self.record:
            for channel, pcm in pairs.items():
                self.record(channel, pcm)
        return self.join(pairs, n)

    def join(self, pcm_by_channel, n):
        width = self.pairs * 2
        out = array.array("i", bytes(n * width * 4))
        for channel, pcm in pcm_by_channel.items():
            if channel >= self.pairs:
                continue            # the DSP has no lane for this deck
            samples = array.array("h", pcm)
            scale = self.trims.scales[channel] if self.trims else LineTrims.FULL
            out[channel * 2::width] = array.array("i", [s * scale for s in samples[0::2]])
            out[channel * 2 + 1::width] = array.array("i", [s * scale for s in samples[1::2]])
        if sys.byteorder == "big":
            out.byteswap()
        return out.tobytes()


def serve_deck(conn, bus, tones_taken, rate):
    deck = DeckStream()
    registered = False
    try:
        while True:
            while not bus.room(deck):
                time.sleep(0.002)
            data = conn.recv(65536)
            if not data:
                break
            deck.feed(data)
            if deck.version == 2:
                conn.sendall(TAKEN.pack(deck.sent & 0xFFFFFFFF))
            if deck.channel is not None and not registered:
                if deck.channel in tones_taken:
                    raise ValueError("channel %d is a tone" % deck.channel)
                if deck.rate != rate & 0xFFFF:      # the hello has 16 bits for it
                    raise ValueError("channel %d sends %d frames a second, the mixer takes %d"
                                     % (deck.channel, deck.rate, rate))
                bus.add(deck)
                registered = True
                # What launcher/booth_run.py takes for the player being up.
                print("booth hub: deck %d connected" % deck.channel, file=sys.stderr, flush=True)
            bus.wake()
    except (OSError, ValueError) as e:
        print("booth hub: deck dropped: %s" % e, file=sys.stderr)
    finally:
        conn.close()
        if registered:
            bus.drop(deck)
            print("booth hub: deck %d done, %d frames, %d lost" % (deck.channel, deck.sent, deck.lost),
                  file=sys.stderr)


class Speakers:
    """An output, two of the lanes, as S16 stereo to the board that plays
    it (hw/dj/common/cdj_speaker_chr.h). Playing never holds up the mixing: a
    board that is not there yet, or takes too little, misses what came by."""

    def __init__(self, port, wait, stop, what="speakers", lane=0):
        self.what, self.lane = what, lane
        self.sock = None
        self.lock = threading.Lock()
        self.rest = b""
        self.missed = 0
        threading.Thread(target=self.reach, args=(port, wait, stop), daemon=True).start()

    def reach(self, port, wait, stop):
        end = time.monotonic() + wait
        while not stop.is_set() and time.monotonic() < end:
            try:
                sock = socket.create_connection(("127.0.0.1", port))
            except OSError:
                time.sleep(0.2)
                continue
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.setblocking(False)
            with self.lock:
                self.sock = sock
            print("booth hub: %s connected" % self.what, file=sys.stderr, flush=True)
            return
        if not stop.is_set():
            print("booth hub: nothing plays the %s on port %d" % (self.what, port), file=sys.stderr, flush=True)

    def play(self, pcm):
        """pcm: whole frames, 4 bytes each. The rest of a frame that was sent
        in part always goes first."""
        with self.lock:
            if not self.sock:
                return
            data = self.rest + pcm
            try:
                sent = self.sock.send(data)
            except (BlockingIOError, InterruptedError):
                sent = 0
            except OSError:
                self.sock = None
                return
            whole = -(sent - len(self.rest)) % 4 if sent >= len(self.rest) else len(self.rest) - sent
            self.rest = data[sent:sent + whole]
            self.missed += (len(data) - sent - whole) // 4


class Recording(threading.Thread):
    """A 16-bit WAV that a thread of its own writes: a disk or a virus scanner
    that holds the file never holds up the sound. Past RECORD_S of sound that
    wait for the file the recording has silence, as long as what it misses."""

    def __init__(self, path, channels, rate):
        super().__init__(daemon=True)
        self.path, self.channels, self.rate = path, channels, rate
        self.most = RECORD_S * rate * channels * 2
        self.lock = threading.Condition()
        self.parts = []             # what waits for the file: PCM, or the number of bytes missed
        self.waiting = 0            # bytes of PCM among them
        self.missed = 0
        self.ended = self.failed = False
        self.start()

    def put(self, pcm):
        """Never waits. `pcm` is whole frames."""
        with self.lock:
            if self.failed:
                return
            if self.waiting + len(pcm) <= self.most:
                self.parts.append(pcm)
                self.waiting += len(pcm)
            else:
                self.missed += len(pcm)
                if self.parts and isinstance(self.parts[-1], int):
                    self.parts[-1] += len(pcm)
                else:
                    self.parts.append(len(pcm))
            self.lock.notify()

    def run(self):
        try:
            with wave.open(self.path, "wb") as out:
                out.setparams((self.channels, 2, self.rate, 0, "NONE", "not compressed"))
                while True:
                    with self.lock:
                        while not self.parts and not self.ended:
                            self.lock.wait()
                        if not self.parts:
                            return
                        parts, self.parts = self.parts, []
                    for part in parts:
                        self._write(out, part)
        except (OSError, wave.Error) as e:
            with self.lock:
                self.failed, self.parts = True, []
            print("booth hub: %s is not recorded any further: %s" % (self.path, e), file=sys.stderr, flush=True)

    def _write(self, out, part):
        if isinstance(part, int):
            second = self.rate * self.channels * 2
            for at in range(0, part, second):
                out.writeframes(bytes(min(second, part - at)))
            return
        out.writeframes(part)
        with self.lock:
            self.waiting -= len(part)

    def close(self):
        """Waits until the file has everything."""
        with self.lock:
            self.ended = True
            self.lock.notify()
        self.join()
        if self.missed:
            print("booth hub: %.1f s of %s are silence, its file was held for too long"
                  % (self.missed / (2 * self.channels * self.rate), self.path), file=sys.stderr)


def read_out(dsp, recording, lanes, stats, *speakers):
    """The DSP's frames out, `lanes` int32 samples each, recorded 16-bit and
    played by `speakers`."""
    size = lanes * 4
    buf = bytearray()
    try:
        while True:
            data = dsp.recv(65536)
            if not data:
                break
            buf += data
            whole = len(buf) // size * size
            if whole:
                if recording or speakers:
                    # The high half of each little-endian word.
                    halves = array.array("h", bytes(buf[:whole]))[1::2]
                if recording:
                    recording.put(halves.tobytes())
                for s in speakers:
                    pair = array.array("h", bytes(whole // size * 4))
                    pair[0::2], pair[1::2] = halves[s.lane::lanes], halves[s.lane + 1::lanes]
                    s.play(pair.tobytes())
                stats["out"] += whole // size
                del buf[:whole]
    except OSError:
        pass


def listen(bind, port):
    """The socket the decks come to. The size goes for every deck it accepts, and
    counts only when it is set before."""
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, SOCKET_BYTES)
    listener.bind((bind, port))
    listener.listen(CHANNELS)
    return listener


def connect(port, wait, stop):
    """The DSP's socket, or None when the hub is to stop before it is there."""
    end = time.monotonic() + wait
    while not stop.is_set():
        try:
            return socket.create_connection(("127.0.0.1", port))
        except OSError:
            if time.monotonic() > end:
                raise SystemExit("booth hub: nothing listening on the DSP's port %d" % port)
            time.sleep(0.1)


def run(args, stop):
    copies = {}
    # With a converter in front of the DSP, `up` frames come back for every
    # `down` that go out. Both counted whole, so that it never drifts.
    dsp_rate = args.dsp_rate or args.rate
    common = math.gcd(dsp_rate, args.rate)
    up, down = dsp_rate // common, args.rate // common

    def record(channel, pcm):
        if channel not in copies:
            copies[channel] = Recording("%s-deck%d.wav" % (args.deck_wav, channel), 2, args.rate)
        copies[channel].put(pcm)
    trims = None
    if args.trims:
        path, _, port = args.trims.rpartition(":")
        with open(path, encoding="utf-8") as f:
            trims = line_trims(json.load(f), args.trim_image)
        if trims:
            threading.Thread(target=trims.follow, args=(int(port), stop), daemon=True).start()
    bus = Lockstep(args.decks, args.pairs, record if args.deck_wav else None, args.rate if args.silence else 0, trims)
    tones = []
    for spec in args.tone:
        channel, hz, db = spec.split(":")
        tones.append(Tone(int(channel), float(hz), float(db), args.rate))
        bus.add(tones[-1])
    listener = listen(args.bind, args.listen)
    listener.settimeout(0.2)
    dsp = connect(args.dsp, args.wait, stop)
    if not dsp:
        return 0
    dsp.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    print("booth hub: mixer connected", file=sys.stderr, flush=True)
    recording = Recording(args.wav, args.lanes, dsp_rate) if args.wav else None
    stats = {"out": 0}
    speakers = [Speakers(port, args.wait, stop, what, lane) for port, what, lane in
                ((args.speakers, "speakers", 0), (args.phones, "headphones", args.lanes - 2)) if port]
    reader = threading.Thread(target=read_out, args=(dsp, recording, args.lanes, stats, *speakers), daemon=True)
    reader.start()
    taken = {t.channel for t in tones}

    def accept():
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=serve_deck, args=(conn, bus, taken, args.rate), daemon=True).start()
    threading.Thread(target=accept, daemon=True).start()
    sent = 0
    answered = time.monotonic()
    seen = 0
    behind = 0      # frames the DSP has yet to answer, times up; what it puts out unasked does not count
    try:
        # The reader ends when the DSP has hung up.
        while not stop.is_set() and reader.is_alive() and (not args.frames or sent < args.frames):
            if stats["out"] != seen:
                out = stats["out"]
                behind, seen, answered = max(0, behind - (out - seen) * down), out, time.monotonic()
            if args.window and behind > args.window * up:
                # A mixer without players starts at its own time: its DSP
                # takes nothing before its program has set up its audio.
                if (seen or not args.silence) and time.monotonic() - answered > args.stall:
                    print("booth hub: the DSP has not answered for %g s, window off" % args.stall, file=sys.stderr)
                    args.window = 0
                time.sleep(0.001)
                continue
            group = bus.pull(STEP, timeout=0.5)
            if group is None:
                break
            if not group:
                continue
            dsp.sendall(group)
            sent += STEP
            behind += STEP * up
            if args.progress and sent % args.progress < STEP:
                print("booth hub: %.2f s, %d frames to the DSP, %d back" % (time.time(), sent, stats["out"]),
                      file=sys.stderr, flush=True)
    except OSError:
        pass
    stop.set()
    time.sleep(args.drain)
    dsp.close()
    reader.join(1)
    if recording:
        recording.close()
    for copy in copies.values():
        copy.close()
    print("booth hub: %d frames to the DSP, %d back" % (sent, stats["out"]), file=sys.stderr)
    for s in speakers:
        if s.missed:
            print("booth hub: %d frames the %s did not take" % (s.missed, s.what), file=sys.stderr)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--listen", type=int, required=True, help="port the decks' CDJ_BOOTH connects to")
    ap.add_argument("--dsp", type=int, required=True, help="port c6747run -pcmlink listens on")
    ap.add_argument("--bind", default="127.0.0.1", help="address the decks connect to; 0.0.0.0 for a deck on the other side of WSL")
    ap.add_argument("--decks", type=int, default=1, help="decks to wait for before the first frame")
    ap.add_argument("--pairs", type=int, default=CHANNELS, choices=range(1, CHANNELS + 1),
                    help="stereo pairs in a frame to the DSP (its -pcmin lanes / 2)")
    ap.add_argument("--lanes", type=int, default=2, help="samples per frame the DSP returns (its -pcmout)")
    ap.add_argument("--speakers", type=int, default=0, metavar="PORT",
                    help="port of the mixer's board that plays the master, the first two lanes")
    ap.add_argument("--phones", type=int, default=0, metavar="PORT",
                    help="port of the mixer's board that plays the headphones, the last two lanes")
    ap.add_argument("--trims", metavar="LAYOUT:PORT",
                    help="the mixer_panel.json of a mixer with TRIM knobs before its converters, and the port of its relay")
    ap.add_argument("--trim-image", metavar="FILE", help="with --trims: the image of the mixer's DSP program, which has the knobs' table")
    ap.add_argument("--wav", help="write the DSP's output here, 16 bit, one channel a lane")
    ap.add_argument("--deck-wav", metavar="PREFIX", help="also write what each deck sent, as PREFIX-deck<channel>.wav")
    ap.add_argument("--tone", action="append", default=[], metavar="CH:HZ:DB", help="a sine on a channel")
    ap.add_argument("--rate", type=int, default=44100, help="frames a second of the DSP and the decks, and of the WAVs")
    ap.add_argument("--dsp-rate", type=int, default=0, metavar="HZ",
                    help="the DSP's own rate, when a converter from --rate stands in front of it; the WAV has this rate")
    ap.add_argument("--silence", action="store_true",
                    help="wait for no deck: silence at real time while there is none, until the hub is stopped")
    ap.add_argument("--frames", type=int, default=0, help="stop after this many frames, 0 = when the decks are done")
    ap.add_argument("--window", type=int, default=2 * STEP,
                    help="frames the DSP may be behind before the hub waits for it, 0 = off (c6747run drops past 22050)")
    ap.add_argument("--stall", type=float, default=60, help="seconds without an answer after which the window is dropped")
    ap.add_argument("--progress", type=int, default=0, metavar="N", help="a line on stderr every N frames")
    ap.add_argument("--wait", type=float, default=60, help="seconds to wait for the DSP's port")
    ap.add_argument("--drain", type=float, default=1.0, help="seconds to keep reading the DSP after the last frame")
    stop = threading.Event()
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
    return run(ap.parse_args(argv), stop)


if __name__ == "__main__":
    sys.exit(main())
