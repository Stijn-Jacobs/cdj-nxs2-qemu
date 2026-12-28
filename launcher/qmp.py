# SPDX-License-Identifier: GPL-2.0-or-later
"""QMP over a connected socket, one command at a time. The caller picks the
transport: a TCP port on loopback or the driver's own monitor socket."""

import json
import socket


class Qmp:
    def __init__(self, sock):
        self.sock = sock
        self.io = sock.makefile("rw")
        try:
            self.io.readline()
            self.call("qmp_capabilities")
        except BaseException:
            # QEMU serves one client at a time: left open, this connection
            # would keep the port from the next try.
            self.close()
            raise

    @classmethod
    def tcp(cls, port, timeout=10):
        return cls(socket.create_connection(("127.0.0.1", port), timeout))

    def call(self, name, **args):
        self.io.write(json.dumps({"execute": name, "arguments": args}) + "\n")
        self.io.flush()
        while True:
            reply = json.loads(self.io.readline() or '{"error": {"desc": "closed"}}')
            if "error" in reply:
                raise OSError("%s: %s" % (name, reply["error"].get("desc", reply["error"])))
            if "return" in reply:
                return reply["return"]

    def close(self):
        # The socket stays open until the file made from it is closed as well.
        try:
            self.io.close()
        except OSError:
            pass
        self.sock.close()
