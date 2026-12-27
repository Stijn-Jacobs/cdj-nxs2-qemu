# SPDX-License-Identifier: GPL-2.0-or-later
"""The booth's audio bus: up to four emulated decks in, one mixer DSP out.

Each deck QEMU started with CDJ_BOOTH=127.0.0.1:<port>[:<channel>] sends its
PCM here (hw/dj/common/cdj_booth_tap.h has the wire). The hub joins the decks
into the frame c6747run's -pcmlink takes, up to four stereo pairs of little-endian
32-bit full-scale samples, pair k from the deck on channel k, and writes the
frames the DSP returns to a WAV.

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

    booth_hub.py --listen 41900 --dsp 41870 --decks 2 --wav out.wav
    booth_hub.py ... --tone 1:1000:-20      channel 1 is a sine instead of a deck
"""
import argparse
import array
import math
import signal
import socket
import struct
import sys
import threading
import time
import wave

MAGIC = b"CBTH"
HELLO = struct.Struct("<4sBBH")
BLOCK = struct.Struct("<IHH")
CHANNELS = 4
FRAME_BYTES = 4                 # one deck frame: int16 left, right
STEP = 256                      # frames per frame-group sent to the DSP
HOLD = 16 * STEP                # frames a deck may be ahead before its socket is left unread


class DeckStream:
    """One deck's bytes in, its frames out. The hello and the blocks arrive in
    pieces of any size."""

    def __init__(self):
        self.raw = bytearray()
        self.channel = None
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
            if magic != MAGIC or version != 1 or channel >= CHANNELS:
                raise ValueError("not a booth deck: %r version %d channel %d" % (magic, version, channel))
            self.channel, self.rate = channel, rate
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


class Lockstep:
    """The decks on their channels, and the frame groups they make together."""

    def __init__(self, expect=1, pairs=CHANNELS, record=None):
        self.expect = expect        # decks to wait for before the first group
        self.pairs = pairs          # stereo pairs in a frame: the DSP's -pcmin lanes / 2
        self.record = record        # called with (channel, pcm) for what each deck contributes to a group
        self.lock = threading.Condition()
        self.decks = {}
        self.started = False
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
        it."""
        end = None if timeout is None else time.monotonic() + timeout
        with self.lock:
            while True:
                live = [d for d in self.decks.values() if not d.closed or d.have() >= n]
                if not self.started and len(self.decks) >= self.expect:
                    self.started = True
                if self.started:
                    if not live:
                        return None
                    if all(d.have() >= n for d in live):
                        break
                left = None if end is None else end - time.monotonic()
                if left is not None and left <= 0:
                    return b""
                self.lock.wait(left)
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
            out[channel * 2::width] = array.array("i", [s << 16 for s in samples[0::2]])
            out[channel * 2 + 1::width] = array.array("i", [s << 16 for s in samples[1::2]])
        if sys.byteorder == "big":
            out.byteswap()
        return out.tobytes()


def serve_deck(conn, bus, tones_taken):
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
            if deck.channel is not None and not registered:
                if deck.channel in tones_taken:
                    raise ValueError("channel %d is a tone" % deck.channel)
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


def read_out(dsp, writer, lanes, stats):
    """The DSP's frames out, `lanes` int32 samples each, written 16-bit."""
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
                words = struct.unpack("<%di" % (whole // 4), buf[:whole])
                if writer:
                    writer.writeframes(struct.pack("<%dh" % len(words), *[w >> 16 for w in words]))
                stats["out"] += whole // size
                del buf[:whole]
    except OSError:
        pass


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

    def record(channel, pcm):
        if channel not in copies:
            copies[channel] = wave.open("%s-deck%d.wav" % (args.deck_wav, channel), "wb")
            copies[channel].setparams((2, 2, 44100, 0, "NONE", "not compressed"))
        copies[channel].writeframes(pcm)
    bus = Lockstep(args.decks, args.pairs, record if args.deck_wav else None)
    tones = []
    for spec in args.tone:
        channel, hz, db = spec.split(":")
        tones.append(Tone(int(channel), float(hz), float(db)))
        bus.add(tones[-1])
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((args.bind, args.listen))
    listener.listen(CHANNELS)
    listener.settimeout(0.2)
    dsp = connect(args.dsp, args.wait, stop)
    if not dsp:
        return 0
    dsp.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    print("booth hub: mixer connected", file=sys.stderr, flush=True)
    writer = None
    if args.wav:
        writer = wave.open(args.wav, "wb")
        writer.setnchannels(args.lanes)
        writer.setsampwidth(2)
        writer.setframerate(44100)
    stats = {"out": 0}
    reader = threading.Thread(target=read_out, args=(dsp, writer, args.lanes, stats), daemon=True)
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
            threading.Thread(target=serve_deck, args=(conn, bus, taken), daemon=True).start()
    threading.Thread(target=accept, daemon=True).start()
    sent = 0
    answered = time.monotonic()
    seen = 0
    try:
        while not stop.is_set() and (not args.frames or sent < args.frames):
            if stats["out"] != seen:
                seen, answered = stats["out"], time.monotonic()
            if args.window and sent - stats["out"] > args.window:
                if time.monotonic() - answered > args.stall:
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
            if args.progress and sent % args.progress < STEP:
                print("booth hub: %.2f s, %d frames to the DSP, %d back" % (time.time(), sent, stats["out"]),
                      file=sys.stderr, flush=True)
    except OSError:
        pass
    stop.set()
    time.sleep(args.drain)
    dsp.close()
    reader.join(1)
    if writer:
        writer.close()
    for copy in copies.values():
        copy.close()
    print("booth hub: %d frames to the DSP, %d back" % (sent, stats["out"]), file=sys.stderr)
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
    ap.add_argument("--wav", help="write the DSP's output here, 16 bit, one channel a lane")
    ap.add_argument("--deck-wav", metavar="PREFIX", help="also write what each deck sent, as PREFIX-deck<channel>.wav")
    ap.add_argument("--tone", action="append", default=[], metavar="CH:HZ:DB", help="a sine on a channel")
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
