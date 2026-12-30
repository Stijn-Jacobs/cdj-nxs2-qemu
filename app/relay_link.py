# SPDX-License-Identifier: GPL-2.0-or-later
"""The app's line to scripts/run/midi_relay.py: panel keys out, lamps back.

The app is one more client of the relay, exactly like midi/bridge.py: it sends
`<tag> <off>:<val>:<dur_ms>:<op>` lines and reads back the `<tag> state ...`
lines each deck publishes (see midi/README.md, "LEDs"), and the `<tag> jog ...`
pictures of a Linux player's on-jog display (linux/standin/kinds/joglcd.c). A controller bridge
can be connected at the same time; the relay fans the lamps out to both. On a
Linux player (launcher/panel_share.py) `<tag> sent ...` is a level the bridge set.
"""

import base64
import binascii
import os
import socket
import sys
import threading
import time
import types


HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "midi"))


def _import_leds():
    """midi/leds.py, which holds the lamp table and the state parser.

    It imports mido at the top for the controller's MIDI port, which the app
    never opens; a stand-in module lets the app reuse the table without making
    every app user install a MIDI library.
    """
    try:
        import leds
    except ModuleNotFoundError as e:
        if e.name != "mido":
            raise
        sys.modules["mido"] = types.ModuleType("mido")
        try:
            import leds
        finally:
            # Only leds may see the stand-in: anything that imports mido later
            # must still find it missing.
            del sys.modules["mido"]
    return leds


leds = _import_leds()
parse_state = leds.parse_state


class DeckState:
    """What one deck last published: its lamp frame and its heartbeat fields."""

    # A meter follows its audio, not a once-a-second lamp frame: a level this
    # old means the audio has stopped, so the meter falls back to nothing.
    VU_STALE_S = 0.5

    def __init__(self):
        self.pnl = None
        self.pages = {}                 # MAIN's further status pages: page -> (frame, when it came)
        self.frm = {}
        self.vu = (0.0, 0.0)
        self.seen = float("-inf")
        self.vu_seen = float("-inf")
        # The on-jog display's picture as the player last drew it: (format,
        # bytes, sequence number), the changed parts sent since, each (x, y,
        # bytes, sequence number), and the parts of the next one so far.
        self.jog = None
        self.jog_patches = []
        self.jog_parts = None
        # The light of the deck's jog (0 dark, 1 lit, 2 red) and its playback
        # position in milliseconds, for a player whose deck MCU draws that display
        # (`<tag> joglit`, `<tag> jogpos`); None from any other player.
        self.jog_lit = None
        self.jog_pos = None

    @property
    def live(self):
        return time.monotonic() - self.seen < leds.STALE_S

    def meter(self, side, meters=()):
        """The level a channel or master meter last published, 0-1: side 'l' or
        'r' (a channel meter publishes the same in both). A player that lights
        its meters itself gives them in `meters`: role -> (byte, steps), a bit
        a step from bit 0 of that byte of its lamp frame up."""
        if side in meters:
            if not self.live or self.pnl is None:
                return 0.0
            byte, steps = meters[side]
            return (int.from_bytes(self.pnl[byte:byte + 2], "little") & ((1 << steps) - 1)).bit_count() / steps
        if time.monotonic() - self.vu_seen > self.VU_STALE_S:
            return 0.0
        return self.vu[1] if side == "r" else self.vu[0]

    def lamp(self, role, lamps=leds.LAMPS):
        """True while the deck lights this lamp: a role of the NXS2's LAMPS, or
        of the `lamps` of a player that has its own."""
        if not self.live or self.pnl is None or role not in lamps:
            return False
        return leds.lamp_lit(self.pnl, role, lamps)

    def pointer_turns(self, byte, steps):
        """The centre display's pointer, one of `steps` positions in `byte`, as
        a fraction of a turn, or None."""
        if not self.live or self.pnl is None or len(self.pnl) <= byte:
            return None
        return (self.pnl[byte] % steps) / steps

    def ring(self, byte):
        """The jog ring light the player sends in `byte`, as (white, red)
        levels, each 0-3."""
        if not self.live or self.pnl is None or len(self.pnl) <= byte:
            return 0, 0
        b = self.pnl[byte]
        return (b >> 2) & 3, b & 3

    def bpm(self):
        v = self.frm.get("bpm") if self.live else None
        return v / 10 if v else None

    def jog_part(self, payload):
        """One part of a jog picture, `<format> <seq> <part> <parts> <base64>`;
        the picture is taken when its last part arrives after all the others.
        A `tga@<x>,<y>` picture is a changed part of the last whole one; one
        that does not follow on from the patches before it is dropped."""
        try:
            fmt, seq, part, parts, data = payload.split(" ", 4)
            seq, part, parts = int(seq), int(part), int(parts)
            data = base64.b64decode(data)
        except (ValueError, binascii.Error):
            return
        if part == 0:
            self.jog_parts = (fmt, seq, [data])
        elif self.jog_parts and self.jog_parts[1] == seq and len(self.jog_parts[2]) == part:
            self.jog_parts[2].append(data)
        else:
            self.jog_parts = None
            return
        if part == parts - 1:
            data = b"".join(self.jog_parts[2])
            self.jog_parts = None
            kind, _, at = fmt.partition("@")
            if not at:
                self.jog, self.jog_patches = (fmt, data, seq), []
                return
            last = self.jog_patches[-1][3] if self.jog_patches else self.jog and self.jog[2]
            if last is not None and seq == last + 1:
                x, _, y = at.partition(",")
                self.jog_patches = self.jog_patches + [(int(x), int(y), data, seq)]


class RelayLink:
    """A reconnecting TCP line to the relay, shared by every deck in the app."""

    RETRY_S = 1.0

    def __init__(self, host, port):
        self.addr = (host, port)
        self.sock = None
        self.lock = threading.Lock()
        self.states = {}
        self.moved = {}                 # tag -> what other clients sent since the last take()
        self.status = f"panel: waiting for the relay on {host}:{port}"
        self.closed = False
        self.thread = threading.Thread(target=self._run, name="relay", daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.closed = True
        s = self.sock
        if s:
            try:
                s.close()
            except OSError:
                pass

    @property
    def connected(self):
        return self.sock is not None

    def state(self, tag):
        return self.states.setdefault(tag, DeckState())

    def send(self, tag, datagram):
        """One panel datagram for one deck; dropped while the relay is away. A
        datagram of several lines, for a control that sets more than one field,
        goes out as one line each."""
        s = self.sock
        if s is None:
            return False
        with self.lock:
            try:
                s.sendall("".join(f"{tag} {line}\n" for line in datagram.split("\n")).encode())
                return True
            except OSError:
                return False

    KEY_OPS = ("hold", "rel", "or")

    def _sent(self, tag, datagram):
        """Keep the last word on each control another client works: a turning
        platter sends hundreds of lines a second, which push nothing out."""
        field, _, rest = datagram.partition(":")
        value, _, op = rest.partition(":")
        op = op.rpartition(":")[2]
        place = (field, value, "key") if op in self.KEY_OPS else (field, op)
        with self.lock:
            moved = self.moved.setdefault(tag, {})
            if op == "rot" and place in moved:      # detents add up
                datagram = "%s:%d:0:rot" % (field, int(value) + int(moved[place].split(":")[1]))
            moved[place] = datagram

    def take(self, tag):
        """The datagrams others sent this deck since the last call, one a control."""
        if tag not in self.moved:
            return []
        with self.lock:
            return list(self.moved.pop(tag).values())

    def _run(self):
        while not self.closed:
            try:
                s = socket.create_connection(self.addr, timeout=2)
                s.settimeout(None)
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.sock = s
                self.status = f"panel: relay {self.addr[0]}:{self.addr[1]}"
                for raw in s.makefile("rb"):
                    self._feed(raw.decode("ascii", "replace").strip())
            except OSError as e:
                if not self.closed:
                    self.status = (f"panel: relay {self.addr[0]}:{self.addr[1]} "
                                   f"unreachable ({e.strerror or e})")
            finally:
                s, self.sock = self.sock, None
                if s:
                    try:
                        s.close()
                    except OSError:
                        pass
            if not self.closed:
                time.sleep(self.RETRY_S)

    def _feed(self, line):
        tag, _, rest = line.partition(" ")
        word, _, payload = rest.partition(" ")
        if word == "jog":
            self.state(tag).jog_part(payload)
            return
        if word == "sent":
            self._sent(tag, payload)
            return
        if word == "joglit":
            self.state(tag).jog_lit = int(payload) if payload.isdigit() else None
            return
        if word == "jogpos":
            try:
                self.state(tag).jog_pos = int(payload)
            except ValueError:
                pass
            return
        if word != "state":
            return
        kind, value = parse_state(payload)
        if kind is None:
            return
        st = self.state(tag)
        st.seen = time.monotonic()
        if kind == "pnl":
            st.pnl = value
        elif leds.panel_page(kind):
            st.pages[leds.panel_page(kind)] = value, st.seen
        elif kind == "frm":
            st.frm = value
        elif kind == "vu":
            st.vu = value
            st.vu_seen = st.seen


class DeckLink:
    """One deck's line over a RelayLink, as FaceDeckView has a PanelLink."""

    def __init__(self, relay, tag):
        self.relay = relay
        self.state = relay.state(tag)

    def send(self, tag, datagram):
        return self.relay.send(tag, datagram)

    def take(self, tag):
        return self.relay.take(tag)

    def latest_frame(self, now, page=1):
        """MAIN's last panel frame, while the deck is still publishing."""
        if page > 1:
            frame, seen = self.state.pages.get(page, (None, float("-inf")))
            return frame if now - seen < leds.STALE_S else None
        return self.state.pnl if self.state.live else None

    def lit(self, off, mask, page=1):
        """True while MAIN's latest panel frame sets any bit of `mask` in byte `off`
        and, for a wider mask, those after it."""
        frame = self.latest_frame(time.monotonic(), page)
        return bool(frame and leds.holds(frame, off, mask))

    def trouble(self):
        """Why no lamps come, in a few words, or None."""
        if not self.relay.connected:
            return "Panel offline"
        return None if self.state.live else "Starting up"
