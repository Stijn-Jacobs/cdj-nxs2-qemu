# SPDX-License-Identifier: GPL-2.0-or-later
"""The line between the virtual deck app and a mixer's panel stand-in
(mixer_panel.py), for a mixer whose main CPU runs without a player beside it.

The app sends a line for each control that moves, as it does to a Linux
player's panel port (midi/cdj_actions.py):

    <tag> p<off>:<val>:<op>        e.g.  mx1 p0x60:0x3ff:w10

`off` is a byte of the player's controls frame (its mixer_panel.json).
This keeps that frame, as the layout's `initial` sets it, and sends it whole to
the panel stand-in when it connects and whenever it changes. Ops: w8 a byte,
w10 a 10-bit little-endian word, add16 adds to a 16-bit one, f<mask> the bits of the mask, hold and rel set
and clear bits.

The window and a controller's bridge can both be connected: each hears what the
other sends as `<tag> sent p<off>:<val>:<op>`, and one that connects gets the
last value of every knob, fader and switch the same way. The keys of one that
leaves are let go. One that does not read holds up nobody and is hung up on after
a few seconds (scripts/run/client_line.py).

The lamp frames the main CPU sends its panel come back on the same link and go
to the app as `<tag> state pnl <hex>`, repeated every second so that it knows
the mixer is still there: until the stand-in, which passes a frame on at least
once a second while the MCU sends, has been silent for STALE_S. A player whose lamp frame is not worked out has none
in its layout: what its main CPU sends the panel is then left alone.

  usage: python -m launcher.mixer_relay <player> <tag> <app port> <panel port>
"""
import re
import selectors
import socket
import sys
import time

from launcher.mixer_panel import build, layout
from scripts.run.client_line import ClientLine

REPEAT_S = 1.0
STALE_S = 5.0
LINE = re.compile(r"p(0x[0-9a-f]+):(0x[0-9a-f]+|-?\d+):(w8|w10|add16|hold|rel|f0x[0-9a-f]+)")


def initial(lay):
    """The controls frame before anything is moved."""
    size = lay["controls"]
    return build({"size": size, "fill": lay.get("initial", [])}, bytes(size))


def moved(controls, datagram):
    """The controls frame after one line's `<field>:<val>:<op>`; one this does
    not know, or past the frame's end, changes nothing."""
    m = LINE.fullmatch(datagram)
    if not m:
        return controls
    off, value, op = int(m[1], 16), int(m[2], 0), m[3]
    out = bytearray(controls)
    if off + (2 if op in ("w10", "add16") else 1) > len(out):
        return controls
    if op == "add16":
        out[off:off + 2] = (int.from_bytes(out[off:off + 2], "little") + value & 0xFFFF).to_bytes(2, "little")
        return bytes(out)
    if not 0 <= value <= (0x3FF if op == "w10" else 0xFF):
        return controls
    if op == "w10":
        out[off] = value & 0xFF
        out[off + 1] = out[off + 1] & 0xFC | value >> 8
    elif op == "w8":
        out[off] = value
    elif op == "hold":
        out[off] |= value
    elif op == "rel":
        out[off] &= ~value & 0xFF
    else:
        mask = int(op[1:], 16) & 0xFF
        out[off] = out[off] & ~mask & 0xFF | value & mask
    return bytes(out)


class Relay:
    def __init__(self, player, tag, app_port, panel_port):
        lay = layout(player)
        self.tag = tag
        self.controls = initial(lay)
        self.lamp_size = lay.get("lamps", {}).get("size", 0)
        self.lamps = None               # the last whole lamp frame, while the panel is connected
        self.repeat = 0.0
        self.heard = 0.0                # when that frame came
        self.levels = {}                # (offset, op) -> the datagram that set it last
        self.held = {}                  # each app: the keys it has down, as (offset, bits)
        self.pending = {}               # each connection: what it sent short of a whole line or frame
        self.sel = selectors.DefaultSelector()
        self.apps, self.panels = {}, set()      # each app's ClientLine by its socket; the panels' sockets
        for port, clients in ((app_port, self.apps), (panel_port, self.panels)):
            server = socket.create_server(("127.0.0.1", port))
            self.sel.register(server, selectors.EVENT_READ, clients)

    def run(self):
        while True:
            self.step(REPEAT_S)

    def step(self, timeout):
        for key, _ in self.sel.select(timeout):
            if key.data is not None:
                self._accept(key.fileobj, key.data)
            else:
                self._read(key.fileobj)
        for app in [s for s, line in self.apps.items() if line.gone]:
            self._drop(app)
        if self.lamps and time.monotonic() - self.heard >= STALE_S:
            self.lamps = None
        if self.lamps and time.monotonic() >= self.repeat:
            self._show()

    def _accept(self, server, clients):
        s, _ = server.accept()
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.pending[s] = b""
        self.sel.register(s, selectors.EVENT_READ, None)
        if clients is self.panels:
            clients.add(s)
            self._send(s, self.controls)
            return
        clients[s] = ClientLine(s)
        if self.levels:
            clients[s].put(b"".join(self._sent(d) for d in self.levels.values()))
        if self.lamps:
            self._show()

    def _sent(self, datagram):
        return f"{self.tag} sent {datagram}\n".encode()

    def _drop(self, s):
        if self.pending.pop(s, None) is None:
            return
        self.sel.unregister(s)
        if s in self.apps:
            self.apps.pop(s).close()
        self.panels.discard(s)
        s.close()
        if not self.panels:
            self.lamps = None
        for off, bits in sorted(self.held.pop(s, ())):
            self._take([f"{off}:{bits}:rel"], s)

    def _send(self, s, data):
        try:
            s.sendall(data)
        except OSError:
            self._drop(s)

    def _read(self, s):
        if s not in self.pending:
            return                      # dropped earlier in this step
        try:
            data = s.recv(65536)
        except OSError:
            data = b""
        if not data:
            self._drop(s)
            return
        data = self.pending[s] + data
        if s in self.panels:
            if not self.lamp_size:
                return
            whole = len(data) // self.lamp_size * self.lamp_size
            self.pending[s] = data[whole:]
            if whole:
                self.lamps = data[whole - self.lamp_size:whole]
                self.heard = time.monotonic()
                self._show()
            return
        *lines, self.pending[s] = data.split(b"\n")
        named = [line.decode("ascii", "replace").strip().partition(" ") for line in lines]
        self._take([datagram for tag, _, datagram in named if tag == self.tag], s)

    def _take(self, datagrams, sender):
        """What one app moves: into the frame, and to the other apps."""
        controls, told = self.controls, b""
        for datagram in datagrams:
            m = LINE.fullmatch(datagram)
            if not m:
                continue
            controls = moved(controls, datagram)
            told += self._sent(datagram)
            op = m[3]
            if op in ("hold", "rel") and sender in self.apps:
                held = self.held.setdefault(sender, set())
                (held.add if op == "hold" else held.discard)(("p" + m[1], m[2]))
            elif op.startswith(("w", "f")):
                self.levels[m[1], op] = datagram
        if told:
            for app, line in self.apps.items():
                if app is not sender:
                    line.put(told)
        if controls != self.controls:
            self.controls = controls
            for panel in list(self.panels):
                self._send(panel, controls)

    def _show(self):
        self.repeat = time.monotonic() + REPEAT_S
        for line in self.apps.values():
            line.put(b"%s state pnl %s\n" % (self.tag.encode(), self.lamps.hex().encode()), lamp=True)


if __name__ == "__main__":
    Relay(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])).run()
