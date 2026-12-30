#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""A stand-in mixer for the decks' ON AIR light, in software.

A DJM mixer on the Pro DJ Link network tells every player whether its channel
can be heard; a player with ON AIR DISPLAY on in its UTILITY menu then turns
the light round its jog red. This plays that part of a mixer on the decks'
multicast segment (see tempo_master.py, which it shares its packets with):

  - announces itself with keep-alive packets (UDP 50000, type 0x06) as a
    mixer, device number 33,
  - broadcasts which of the channels 1-4 are on air (UDP 50001, type 0x03),
    again and again, as a mixer does,
  - answers ARP for its own address.

It passes no sound and has no faders: the channels are the ones named here.

  ./setup.sh --djlink on                                # once: Pro DJ Link on
  ./start.sh                                            # the deck is player 1
  python3 scripts/net/on_air_mixer.py 239.77.77.1:45000 --on 1 --control 47001
  python3 scripts/net/on_air_mixer.py --tell 47001 off 1

  usage: on_air_mixer.py GROUP:PORT [--on 1,3] [--name NAME] [--ip IP]
                         [--mac MAC] [--control PORT] [--seconds S]
         on_air_mixer.py --tell PORT COMMAND

Runtime commands, one per UDP datagram to 127.0.0.1:PORT (--control), which
--tell sends: "on 1", "off 1,2" (channels), "quit".

Packet layouts: the public Pro DJ Link research by Deep Symmetry, "DJ Link
Ecosystem Analysis" (https://djl-analysis.deepsymmetry.org/).
"""
import argparse
import signal
import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path[: not sys.flags.safe_path] = [str(Path(__file__).resolve().parents[2])]
from scripts.net import tempo_master as tm
from scripts.net.segment import arp_reply, udp_frame

MIXER = 33                          # the device number of every mixer
MIXER_ROLE = 2                      # keep-alive bytes 0x25 and 0x34
ON_AIR = 0x03
CHANNELS = (1, 2, 3, 4)
ON_AIR_EVERY = 0.5                  # seconds


def on_air_packet(name, on):
    """UDP 50001 type 0x03: a byte for each channel, 1 on air, then five zeros."""
    flags = bytes(int(c in on) for c in CHANNELS) + bytes(5)
    return tm.header(ON_AIR, name, MIXER) + len(flags).to_bytes(2, 'big') + flags


def channels(text):
    """The channels of "1,3"; ValueError if one is not 1-4."""
    got = {int(c) for c in text.split(',') if c}
    if not got <= set(CHANNELS):
        raise ValueError('channels are 1 to 4, not %s' % text)
    return got


class Mixer:
    """The mixer's state. receive() and tick() return the Ethernet frames to
    put on the segment; no I/O here."""

    def __init__(self, on=(), name='DJM-900nexus', ip=None, mac=None, now=0.0):
        self.on, self.name = set(on), name
        self.ip = ip or tm.default_ip(MIXER)
        self.mac = mac or tm.default_mac(MIXER)
        self.next_alive = self.next_on_air = now

    def broadcast(self, port, payload):
        return udp_frame(self.mac, tm.BROADCAST_MAC, self.ip, tm.broadcast_of(self.ip), port, port, payload)

    def tick(self, now):
        out = []
        if now >= self.next_alive:
            out.append(self.broadcast(tm.ANNOUNCE_PORT, tm.keep_alive_packet(
                self.name, MIXER, self.mac, self.ip, 0, MIXER_ROLE, MIXER_ROLE)))
            self.next_alive = now + tm.KEEP_ALIVE_EVERY
        if now >= self.next_on_air:
            out.append(self.broadcast(tm.BEAT_PORT, on_air_packet(self.name, self.on)))
            self.next_on_air = now + ON_AIR_EVERY
        return out

    def receive(self, frame):
        reply = arp_reply(frame, self.ip, self.mac)
        return [reply] if reply else []

    def command(self, line):
        """Apply "on 1,2" or "off 1"; ValueError if it is neither."""
        word, _, rest = line.partition(' ')
        if word not in ('on', 'off') or not rest.strip():
            raise ValueError('unknown command %r' % line)
        named = channels(rest.strip())
        self.on = self.on | named if word == 'on' else self.on - named
        self.next_on_air = 0.0


def run(mixer, link, commands=None, seconds=0.0, clock=time.monotonic, say=print):
    """Serve until `seconds` have passed (0 = until stopped) or a quit command."""
    end = clock() + seconds if seconds else None
    while tm.running and (end is None or clock() < end):
        frame = link.recv(0.05)
        for out in mixer.receive(frame) if frame else []:
            link.send(out)
        for line in tm.pending(commands):
            if line == 'quit':
                return
            try:
                mixer.command(line)
                say('on air: %s' % (', '.join(map(str, sorted(mixer.on))) or 'none'))
            except ValueError as error:
                say('command %r: %s' % (line, error))
        for out in mixer.tick(clock()):
            link.send(out)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('segment', nargs='?', metavar='GROUP:PORT', help='the decks\' multicast segment')
    parser.add_argument('--tell', type=int, metavar='PORT',
                        help='send the rest of the command line to a running mixer\'s --control PORT and exit')
    parser.add_argument('--on', type=channels, default=set(), metavar='1,3', help='the channels on air (default none)')
    parser.add_argument('--name', default='DJM-900nexus', help='device name in the packets (default DJM-900nexus)')
    parser.add_argument('--ip', help='own address (default DHCP_NET.53, DHCP_NET=192.168.50 as dhcp_server.py)')
    parser.add_argument('--mac', type=lambda text: bytes.fromhex(text.replace(':', '')), help='own MAC')
    parser.add_argument('--control', type=int, metavar='PORT', help='take commands on 127.0.0.1:PORT')
    parser.add_argument('--seconds', type=float, default=0.0, help='stop after this long (default 0: until stopped)')
    parser.add_argument('command', nargs='*', help=argparse.SUPPRESS)
    args = parser.parse_args(argv[1:])
    if args.tell is not None:
        # The first word of the command lands in `segment`.
        tm.tell(args.tell, ([args.segment] if args.segment else []) + args.command)
        return 0
    if not args.segment or args.command:
        parser.error('one GROUP:PORT is needed')
    signal.signal(signal.SIGTERM, tm.stop)
    signal.signal(signal.SIGINT, tm.stop)
    mixer = Mixer(args.on, args.name, args.ip, args.mac)
    link = tm.Segment(args.segment)
    try:
        commands = tm.control_socket(args.control) if args.control else None
    except OSError as error:
        sys.exit('on_air_mixer: cannot take commands on 127.0.0.1:%d (%s); pick another port'
                 % (args.control, error.strerror or error))
    print('on_air_mixer: %s at %s on %s, on air: %s' % (
        mixer.name, mixer.ip, args.segment, ', '.join(map(str, sorted(mixer.on))) or 'none'), flush=True)
    run(mixer, link, commands, args.seconds)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
