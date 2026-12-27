# SPDX-License-Identifier: GPL-2.0-or-later
"""The checksums of the packed images: the CRC-16/XMODEM trailer of an
S-record or GUI section, and the 16-bit byte sum after a packed stream."""


def _crc_table():
    table = []
    for byte in range(256):
        crc = byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
        table.append(crc)
    return table


CRC_TABLE = _crc_table()


def crc16_xmodem(data):
    crc = 0
    for byte in data:
        crc = ((crc << 8) & 0xFFFF) ^ CRC_TABLE[(crc >> 8) ^ byte]
    return crc


def sum16(data):
    return sum(data) & 0xFFFF
