# SPDX-License-Identifier: GPL-2.0-or-later
"""What a deck sends out, for the steps' "sends" condition: the UDP datagrams
on its Pro DJ Link segment and the packets on its rear USB port.

A step that expects "sends:<port>=<payload>" waits for a UDP datagram to that
port, on the deck's own multicast segment, holding the payload; "sends:usb=
<payload>" for a packet from the USB port holding it (a deck -> host transfer,
or the line the port's host writes about the deck, "configured vid=...").
<payload> is text, or bytes as 0x followed by hex digits.
"""

import random
import socket
import struct
import threading

from . import host

GROUP = "239.77.77.1"


def payload_bytes(text):
    """The bytes a "sends" payload stands for; ValueError for bad hex."""
    return bytes.fromhex(text[2:]) if text.startswith("0x") else text.encode()


def udp_payload(frame):
    """(destination port, payload) of an Ethernet frame holding IPv4 UDP, else
    None."""
    if len(frame) < 42 or frame[12:14] != b"\x08\x00" or frame[23] != 17:
        return None
    udp = 14 + (frame[14] & 0x0F) * 4
    return struct.unpack_from(">H", frame, udp + 2)[0], frame[udp + 8:]


def usb_payload(datagram):
    """The payload of a packet of the USB relay (hw/dj/common/usbf_host.c):
    byte 0 is the endpoint (0: a line of text, without the time), and a deck ->
    host packet has 8 bytes of virtual time before the payload."""
    return datagram[1:] if datagram[:1] == b"\x00" else datagram[9:]


class Wire:
    """Listens from its creation, on a segment and a USB port of its own; env()
    has a rig deck use them."""

    def __init__(self):
        self.packets = []       # (where, payload), where a UDP port number or "usb"
        self.closed = False
        net = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        net.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.gport = host.pick_udp_port(random.randrange(46000, 47000))
        net.bind(("", self.gport))
        net.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                       struct.pack("4s4s", socket.inet_aton(GROUP), socket.inet_aton("0.0.0.0")))
        usb = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        usb.bind(("127.0.0.1", 0))
        self.usb_port = usb.getsockname()[1]
        self.socks = (net, usb)
        for sock in self.socks:
            sock.settimeout(0.5)
            threading.Thread(target=self._listen, args=(sock, sock is usb), daemon=True).start()

    def env(self):
        return {"DJLINK": "1", "GROUP": "%s:%d" % (GROUP, self.gport), "CDJ_USBF_HOST": str(self.usb_port)}

    def _listen(self, sock, usb):
        while not self.closed:
            try:
                data = sock.recv(65535)
            except socket.timeout:
                continue
            except OSError:
                return
            if usb:
                self.packets.append(("usb", usb_payload(data)))
            else:
                got = udp_payload(data)
                if got:
                    self.packets.append(got)

    def heard(self, since, where, payload):
        """Whether a packet from index `since` on went to `where` ("usb" or a
        port) holding `payload`."""
        where = where if where == "usb" else int(where)
        return any(w == where and payload in p for w, p in self.packets[since:])

    def close(self):
        self.closed = True
        for sock in self.socks:
            sock.close()
