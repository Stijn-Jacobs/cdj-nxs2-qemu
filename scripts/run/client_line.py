# SPDX-License-Identifier: GPL-2.0-or-later
"""What a relay sends one of its clients, so that a client which does not read
holds up neither the player nor the other clients.

put() only queues; a thread of the line's own sends. When the queue is full the
oldest lamp messages go, as the player sends newer ones. A client that has taken
nothing for GIVE_UP_S, or whose queue is full of anything else, is hung up on,
with one line in the log. Its own thread then sees the connection close, as with
any client that leaves, and lets go of the keys it held.
"""
import collections
import socket
import threading

GIVE_UP_S = 3.0
QUEUE_BYTES = 65536
WRITE_BYTES = 4096
SOCKET_BYTES = 65536     # Linux would let the system's own queue grow to megabytes of old lamps


class ClientLine:
    def __init__(self, sock, limit=QUEUE_BYTES):
        self.sock, self.limit = sock, limit
        self.queue = collections.deque()        # (data, whether it is a lamp message)
        self.size = 0
        self.gone = False
        self.ready = threading.Condition()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SOCKET_BYTES)
        sock.settimeout(GIVE_UP_S)              # of one send; lines() reads on after it
        threading.Thread(target=self._run, name="client line", daemon=True).start()

    def put(self, data, lamp=False):
        """Queues `data`, one or more whole lines."""
        with self.ready:
            if self.gone:
                return
            self.queue.append((data, lamp))
            self.size += len(data)
            if self.size > self.limit:
                self._make_room()
            full = self.size > self.limit
            self.ready.notify()
        if full:
            self._hang_up("its queue is full")

    def _make_room(self):
        kept = collections.deque()
        for data, lamp in self.queue:
            if lamp and self.size > self.limit:
                self.size -= len(data)
            else:
                kept.append((data, lamp))
        self.queue = kept

    def _run(self):
        while True:
            with self.ready:
                while not self.queue and not self.gone:
                    self.ready.wait()
                if self.gone:
                    return
                data = self._next()
                while self.queue and len(data) + len(self.queue[0][0]) <= WRITE_BYTES:
                    data += self._next()
            try:
                while data:
                    data = data[self.sock.send(data):]
            except TimeoutError:
                self._hang_up("it read nothing for %g s" % GIVE_UP_S)
            except OSError:
                self.close()

    def _next(self):
        data, _lamp = self.queue.popleft()
        self.size -= len(data)
        return data

    def _hang_up(self, why):
        if self.close():
            print(f"  hung up on a client: {why}", flush=True)

    def close(self):
        """Ends the line both ways; the socket is still its owner's to close.
        True the first time."""
        with self.ready:
            first, self.gone = not self.gone, True
            self.queue.clear()
            self.size = 0
            self.ready.notify()
        if first:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        return first

    def lines(self):
        """The whole lines the client sends, a list at a time, until it leaves
        or is hung up on. A last line without its end counts too."""
        left = b""
        while not self.gone:
            try:
                data = self.sock.recv(65536)
            except TimeoutError:
                continue
            except OSError:
                return
            if not data:
                break
            *whole, left = (left + data).split(b"\n")
            yield whole
        if left and not self.gone:
            yield [left]
