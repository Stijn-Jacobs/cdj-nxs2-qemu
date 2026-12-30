#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hand the decks' OSC messages (the osc mod) to desktop OSC apps.

On a real network the deck's OSC datagrams reach every machine on its subnet.
Here they travel inside QEMU's `-netdev socket,mcast=GROUP:PORT` segment as raw
Ethernet frames, which no OSC app can read, so this unwraps every UDP datagram
sent to the OSC port and sends its payload on to a normal UDP address.

  usage: python3 scripts/net/osc_relay.py [group:port] [to-host:to-port]
         defaults 239.77.77.1:45000 and 127.0.0.1:50010
"""
import socket
import struct
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path[: not sys.flags.safe_path] = [str(Path(__file__).resolve().parents[2])]
from scripts.net.segment import join_group, split_group

OSC_PORT = 50010


def main(argv):
    if argv[1:2] in (['-h'], ['--help']):
        print(__doc__)
        return 0
    group, port = split_group(argv[1] if len(argv) > 1 else '239.77.77.1:45000')
    to_host, _, to_port = (argv[2] if len(argv) > 2 else '127.0.0.1:%d' % OSC_PORT).partition(':')
    dest = (to_host, int(to_port))

    sock = join_group(group, port)
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    print('osc_relay: %s:%d port %d -> %s:%d' % (group, port, OSC_PORT, *dest))

    while True:
        frame, _ = sock.recvfrom(65535)
        # IPv4 carrying UDP, addressed to the OSC port
        if len(frame) < 42 or frame[12:14] != b'\x08\x00' or frame[23] != 17:
            continue
        udp = 14 + (frame[14] & 0x0F) * 4
        if struct.unpack_from('>H', frame, udp + 2)[0] == OSC_PORT:
            out.sendto(frame[udp + 8:], dest)


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv))
    except KeyboardInterrupt:
        pass
