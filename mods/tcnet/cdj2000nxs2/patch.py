# SPDX-License-Identifier: GPL-2.0-or-later
"""tcnet on the CDJ-2000NXS2's MAIN 1.87: Opt-IN and Status once a second,
Time every 20 ms, and the listener that answers Metrics and MetaData."""
from players.cdj2000nxs2.firmware import (ARTIST, DEVICE, DJCONT_PASS, PLAY_POSITION, PLAYER_RECORDS, STATUS_SEND, TICK,
                                          TICK_GETTER, TITLE, TRACK_LENGTH, UDP_SND_DAT, UDP_WRAP)
from sigfind import Anchor
from sigpatch import Mod

UDP_VCRE_CEP = (0x08233A22, Anchor(sig=[0xEE03, 0xD477, 0x4E18, 0xD777, 0x7EFC, 0xE014], index=3, literal=True))  # udp_vcre_cep
UDP_RCV_DAT = (0x0823415E, Anchor(sig=[0x0009, 0x6EF3, 0xDD2C, 0xEA00, 0x2FA6, 0x65E3], index=2, literal=True))   # udp_rcv_dat

TCNET_COMMON = (TICK, TICK_GETTER, UDP_WRAP, DEVICE)
TCNET_RECORDS = (PLAYER_RECORDS, PLAY_POSITION, TRACK_LENGTH)

MODS = {
    'tcnet': Mod(
        what='TCNet Opt-IN and Status, once a second (UDP 60000)',
        target='main',
        fw_versions=('1.87',),
        imports=TCNET_COMMON,
        hook=True,
        **STATUS_SEND,
    ),
    'tcnettime': Mod(
        what='TCNet Time packets, every 20 ms (UDP 60001)',
        target='main',
        fw_versions=('1.87',),
        imports=TCNET_RECORDS + TCNET_COMMON,
        hook=True,
        **DJCONT_PASS,
    ),
    'tcnetdata': Mod(
        what='TCNet listener (UDP 65023): Metrics and MetaData to requesting nodes',
        target='main',
        fw_versions=('1.87',),
        imports=TCNET_RECORDS + TCNET_COMMON + (TITLE, ARTIST, UDP_VCRE_CEP, UDP_RCV_DAT, UDP_SND_DAT),
        hook=True,
        **DJCONT_PASS,
    ),
}
