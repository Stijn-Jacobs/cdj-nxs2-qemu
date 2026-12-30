# SPDX-License-Identifier: GPL-2.0-or-later
"""A Linux player's panel port for more than one client: the virtual deck app
and the controller bridge at once.

QEMU's port takes one connection. PanelShare holds that one and listens on a
port of its own: every client's lines go to the player, and the player's
(lamps, jog pictures) to every client. A level one client sets also goes to
the others, as "<tag> sent <field>:<val>:<op>", so the app draws the fader a
controller moved and the controller knows where the app put it.

The player releases the keys held on its port when the connection drops
(linux/standin/kinds/framelink.c); a client that leaves has its own released
here. One that does not read holds up neither the player nor the others, and is
hung up on after a few seconds (scripts/run/client_line.py). While the player's port is away no client is connected either, so each
reconnects as it would to the port itself.
"""
import re
import socket
import threading
import time

from scripts.run.client_line import ClientLine

RETRY_S = 1.0
# A client's queue: room for some pictures of the on-jog display.
QUEUE_BYTES = 4 << 20
KEY = re.compile(rb"(\S+ [a-z]\w*:\w+):(hold|rel)$")
LEVEL = re.compile(rb"(\S+) ([a-z]\w*:\w+:(?:w\w+|f0x\w+))$")


def _lines(sock):
    """The whole lines the player brings until it closes."""
    left = b""
    while True:
        try:
            data = sock.recv(65536)
        except OSError:
            return
        if not data:
            return
        *lines, left = (left + data).split(b"\n")
        yield lines


def _close(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    sock.close()


class PanelShare:
    def __init__(self, panel_port):
        self.panel = ("127.0.0.1", int(panel_port))
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen()
        self.port = self.listener.getsockname()[1]
        self.player = None
        self.clients = set()            # each one's ClientLine
        self.lock = threading.Lock()
        self.closed = False

    def start(self):
        threading.Thread(target=self._serve, name="panel player", daemon=True).start()
        threading.Thread(target=self._accept, name="panel clients", daemon=True).start()

    def close(self):
        self.closed = True
        self.listener.close()
        if self.player:
            _close(self.player)

    def _serve(self):
        while not self.closed:
            try:
                player = socket.create_connection(self.panel, timeout=2)
            except OSError:
                time.sleep(RETRY_S)
                continue
            player.settimeout(None)
            player.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.player = player
            for lines in _lines(player):
                self._tell(lines, lamp=True)
            with self.lock:
                self.player = None
                clients, self.clients = self.clients, set()
            _close(player)
            for client in clients:
                client.close()
            time.sleep(RETRY_S)

    def _accept(self):
        while not self.closed:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            with self.lock:
                here = self.player is not None
                if here:
                    client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    line = ClientLine(client, QUEUE_BYTES)
                    self.clients.add(line)
            if here:
                threading.Thread(target=self._client, args=(line,), daemon=True).start()
            else:
                client.close()

    def _client(self, client):
        held = set()
        for lines in client.lines():
            for line in lines:
                key = KEY.match(line)
                if key:
                    (held.add if key[2] == b"hold" else held.discard)(key[1])
            self._send(lines)
            moved = [b"%s sent %s" % level.groups() for level in map(LEVEL.match, lines) if level]
            if moved:
                self._tell(moved, client)
        with self.lock:
            self.clients.discard(client)
        client.close()
        client.sock.close()
        self._send([key + b":rel" for key in sorted(held)])

    def _send(self, lines):
        """Lines for the player, in one write."""
        with self.lock:
            if self.player and lines:
                try:
                    self.player.sendall(b"\n".join(lines) + b"\n")
                except OSError:
                    # _serve sees it close.
                    pass

    def _tell(self, lines, sender=None, lamp=False):
        """Lines for every client but the one they come from."""
        with self.lock:
            clients = [c for c in self.clients if c is not sender]
        for client in clients:
            for line in lines:
                client.put(line + b"\n", lamp)
