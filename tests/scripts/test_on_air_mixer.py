# SPDX-License-Identifier: GPL-2.0-or-later
"""on_air_mixer: the packets of the stand-in mixer, when it sends them, and its
commands, without a segment or an emulator."""
import queue

import pytest

from scripts.net import on_air_mixer as oam, score_link, tempo_master as tm


def sent(frames):
    got = [score_link.parse(f) for f in frames]
    return [(g['dport'], g['payload']) for g in got]


def test_the_keep_alive_is_a_mixers():
    mixer = oam.Mixer()
    port, packet = sent(mixer.tick(0.0))[0]
    assert port == 50000 and len(packet) == 0x36 and packet[:0x0b] == b'Qspt1WmJOL\x06'
    assert packet[0x24] == 33 and packet[0x25] == 2 and packet[0x34] == 2
    assert packet[0x26:0x2c] == mixer.mac


def test_the_on_air_packet_has_a_flag_for_each_channel():
    packet = oam.on_air_packet('DJM-900nexus', {1, 3})
    assert len(packet) == 0x2d and packet[0x0a] == 0x03 and packet[0x21] == 33
    assert packet[0x22:0x24] == b'\x00\x09'
    assert packet[0x24:] == bytes([1, 0, 1, 0]) + bytes(5)


def test_a_command_is_sent_at_once_and_repeated():
    mixer = oam.Mixer()
    mixer.tick(0.0)
    assert mixer.tick(0.1) == []
    mixer.command('on 1,2')
    mixer.command('off 2')
    flags = [p[0x24:0x28] for port, p in sent(mixer.tick(0.2) + mixer.tick(0.2 + oam.ON_AIR_EVERY)) if port == 50001]
    assert flags == [bytes([1, 0, 0, 0])] * 2


@pytest.mark.parametrize('line', ['on 5', 'on', 'on x', 'play 1'])
def test_a_wrong_command_changes_nothing(line):
    mixer = oam.Mixer({1})
    with pytest.raises(ValueError):
        mixer.command(line)
    assert mixer.on == {1}


def test_run_answers_arp_and_ends_on_quit():
    mixer = oam.Mixer()
    deck, commands = bytes.fromhex('020000000001'), queue.Queue()
    request = b'\xff' * 6 + deck + bytes.fromhex('08060001080006040001') + deck + bytes([192, 168, 50, 10]) \
        + bytes(6) + bytes([192, 168, 50, 53])
    frames, out = [request], []

    class Link:
        send = staticmethod(out.append)

        @staticmethod
        def recv(_timeout):
            if frames:
                return frames.pop()
            commands.put('quit')
            return None
    oam.run(mixer, Link, commands, clock=lambda: 0.0)
    assert out[0][:6] == deck and out[0][12:14] == b'\x08\x06' and out[0][28:32] == bytes([192, 168, 50, 53])
    assert [port for port, _ in sent(out[1:])] == [tm.ANNOUNCE_PORT, tm.BEAT_PORT]
