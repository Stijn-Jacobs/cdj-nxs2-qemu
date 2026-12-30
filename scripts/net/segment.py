# SPDX-License-Identifier: GPL-2.0-or-later
"""The decks' network as the tools here reach it: QEMU's `-netdev
socket,mcast=GROUP:PORT`, a multicast group that carries one raw Ethernet
frame per datagram, and the captures made of it."""
import socket
import struct
import sys


def split_group(text):
    group, _, port = text.partition(':')
    return group, int(port)


def share_port(sock):
    """Lets `sock` bind a port that the decks' QEMUs hold as well."""
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    # macOS: the QEMUs bind it with SO_REUSEPORT (see
    # hw/patches/net_socket.c.patch), and BSD shares a port only when every
    # socket on it sets that.
    if sys.platform == 'darwin':
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)


def join_group(group, port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    share_port(sock)
    sock.bind(('', port))
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                    struct.pack('4s4s', socket.inet_aton(group), socket.inet_aton('0.0.0.0')))
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
    return sock


def checksum(data):
    """The Internet checksum, of an IP header or a UDP datagram with its pseudo-header."""
    if len(data) % 2:
        data += b'\0'
    total = 0
    for i in range(0, len(data), 2):
        total += (data[i] << 8) | data[i + 1]
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return (~total) & 0xFFFF


def udp_frame(src_mac, dst_mac, src_ip, dst_ip, sport, dport, payload):
    src, dst = socket.inet_aton(src_ip), socket.inet_aton(dst_ip)
    udp_len = 8 + len(payload)
    udp = struct.pack('>HHHH', sport, dport, udp_len, 0) + payload
    pseudo = src + dst + bytes([0, 17]) + struct.pack('>H', udp_len)
    udp = udp[:6] + struct.pack('>H', checksum(pseudo + udp) or 0xFFFF) + udp[8:]
    ip = bytearray(struct.pack('>BBHHHBBH', 0x45, 0, 20 + udp_len, 0, 0, 64, 17, 0))
    ip += src + dst
    ip[10:12] = struct.pack('>H', checksum(bytes(ip)))
    return dst_mac + src_mac + b'\x08\x00' + bytes(ip) + udp


def arp_reply(request, our_ip, our_mac):
    """The reply to an ARP who-has for our_ip, or None."""
    if (len(request) < 42 or request[12:14] != b'\x08\x06' or request[20:22] != b'\x00\x01'
            or request[38:42] != socket.inet_aton(our_ip)):
        return None
    body = struct.pack('>HHBBH', 1, 0x0800, 6, 4, 2) + our_mac + socket.inet_aton(our_ip) \
        + request[22:28] + request[28:32]
    return request[6:12] + our_mac + b'\x08\x06' + body


def read_pcap(path):
    """(timestamp, frame) from a classic (non-ng) pcap file, the format of
    QEMU's filter-dump and of capture_link.py: a library for that alone would
    be a dependency for nothing."""
    with open(path, 'rb') as fh:
        head = fh.read(24)
        if len(head) < 24:
            raise ValueError('%s: too short to be a pcap' % path)
        endian = {b'\xd4\xc3\xb2\xa1': '<', b'\xa1\xb2\xc3\xd4': '>'}.get(head[:4])
        if endian is None:
            raise ValueError('%s: not a pcap (magic %s)' % (path, head[:4].hex()))
        while True:
            record = fh.read(16)
            if len(record) < 16:
                return
            sec, usec, caplen, _ = struct.unpack(endian + 'IIII', record)
            frame = fh.read(caplen)
            if len(frame) < caplen:
                return
            yield sec + usec / 1e6, frame
