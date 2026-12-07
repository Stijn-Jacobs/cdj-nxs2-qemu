# SPDX-License-Identifier: GPL-2.0-or-later
"""The update file's structure as validate.py reads it, parsed here without the
encoders: the section table, S-record sections with their CRC-16 trailer, and
the length + stream + sum16 blocks of the packed images."""

import struct

import modelfw

LABEL_SIZE = 32
ADDRESS_BYTES = {b'0': 2, b'1': 2, b'2': 3, b'3': 4, b'7': 4, b'8': 3, b'9': 2}


def _crc_table():
    table = []
    for byte in range(256):
        crc = byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
        table.append(crc)
    return table


CRC_TABLE = _crc_table()


def crc16(data):
    """CRC-16/XMODEM."""
    crc = 0
    for byte in data:
        crc = ((crc << 8) & 0xFFFF) ^ CRC_TABLE[(crc >> 8) ^ byte]
    return crc


def sum16(data):
    return sum(data) & 0xFFFF


class Upd:
    def __init__(self, data, fw):
        self.data = data
        if fw.bare:
            self.sizes, self.header = [len(data)], 0
        else:
            self.sizes, self.header = modelfw.parse_manifest(data)
        self.sections, pos = [], self.header
        for size in self.sizes:
            self.sections.append(data[pos:pos + size])
            pos += size
        self.trailer = data[pos:]
        self.complete = pos <= len(data)


def section_kind(section):
    """'srec' (Motorola records with a CRC-16 trailer), 'blob' (big-endian
    length, LZSS stream, CRC-16) or 'opaque'."""
    body = section[LABEL_SIZE:LABEL_SIZE + 2]
    if body[:1] == b'S' and body[1:2].isdigit():
        return 'srec'
    if len(section) >= LABEL_SIZE + 6 and struct.unpack_from('>I', section, LABEL_SIZE)[0] + LABEL_SIZE + 6 == len(section):
        return 'blob'
    return 'opaque'


class Srec:
    """A section of S-record lines, parsed from its bytes."""

    def __init__(self, section):
        self.label = section[:LABEL_SIZE]
        self.errors = []
        self.crc_ok = crc16(section[:-2]) == struct.unpack('<H', section[-2:])[0]
        body = section[LABEL_SIZE:-2]
        if not body.endswith(b'\r\n'):
            self.errors.append('body does not end with a line break')
        self.lines = body.split(b'\r\n')[:-1]
        self.data = []          # (address, bytes, line) for S1-S3
        self.addrs = []         # per line: its address if it carries data
        for line in self.lines:
            before = len(self.data)
            self._record(line)
            self.addrs.append(self.data[-1][0] if len(self.data) > before else None)

    def _record(self, line):
        kind = line[1:2]
        try:
            rec = bytes.fromhex(line[2:].decode('ascii'))
        except ValueError:
            self.errors.append('not hex: %r' % line[:20])
            return
        if line[:1] != b'S' or kind not in ADDRESS_BYTES:
            self.errors.append('unknown record %r' % line[:6])
        elif rec[0] != len(rec) - 1:
            self.errors.append('length byte wrong: %r' % line[:20])
        elif sum(rec) & 0xFF != 0xFF:
            self.errors.append('checksum wrong: %r' % line[:20])
        elif kind in (b'1', b'2', b'3'):
            n = ADDRESS_BYTES[kind]
            self.data.append((int.from_bytes(rec[1:1 + n], 'big'), rec[1 + n:-1], line))

    def in_front(self, off):
        """Every line that is not part of the packed application at `off`."""
        return [line for line, addr in zip(self.lines, self.addrs) if addr is None or addr < off]

    def run(self, off):
        """(bytes of the packed application, errors): the records from `off`
        up, which must follow each other without a gap."""
        out, pos = bytearray(), off
        for addr, data, _ in self.data:
            if addr < off:
                continue
            if addr != pos:
                return bytes(out), ['packed run has a gap or overlap at %#x' % addr]
            out += data
            pos += len(data)
        return bytes(out), []

    def prefix(self, off):
        """The bytes of everything below `off`, 0xFF where nothing is written."""
        flat = bytearray(b'\xff' * off)
        for addr, data, _ in self.data:
            if addr < off:
                flat[addr:addr + len(data)] = data
        return bytes(flat)


def stream_fields(flat, off):
    """(length word, stored sum, computed sum) of a length + stream + sum16
    block at `off` of a flat flash buffer, or None if it runs off the end."""
    if off + 4 > len(flat):
        return None
    length = struct.unpack_from('<I', flat, off)[0]
    end = off + 4 + length
    if end + 2 > len(flat):
        return None
    return length, struct.unpack_from('<H', flat, end)[0], sum16(flat[off:end])
