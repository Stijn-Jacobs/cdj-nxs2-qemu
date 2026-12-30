# SPDX-License-Identifier: GPL-2.0-or-later
"""One started machine in the app's window: its face, its line to the panel and
a view for each of its decks. The window has one for a player (with one or two
equal decks), and one for every unit of a booth."""

import os

from app import face as FACE
from app.face_view import ConsoleView, FaceDeckView
from app.frames import FrameFile, Screen
from app.mixer_wait import MixerWait
from app.panel_link import PanelLink
from app.relay_link import DeckLink, RelayLink
from launcher.booth import RUNNING, STARTING
from app.rfb import RfbClient


class Machine:
    """`args` are the app's arguments for it (virtual_deck.parse_args). A unit
    of a booth has its channel as its `channel`, 0 for the mixer, and is drawn
    before it has started: `attached` is False until its ports are known."""

    def __init__(self, args, on_hover, on_popup, channel=None, attached=True):
        self.args, self.channel, self.attached = args, channel, attached
        self.told = ""                  # what the launcher says of it (launcher/booth.py's words)
        # An older one-deck player has a panel port of its own, or a relay when
        # a controller plays it too; the NXS2's keys go over the relay, and so
        # do those of a console face (a player with its decks in one unit),
        # whose relay is the player's panel port.
        self.face = FACE.load(args.model)
        console = isinstance(self.face, FACE.Console)
        if self.face.link == "panel" and args.panel_port:
            self.relay = PanelLink(args.panel_port, args.state_port)
        else:
            host, _, port = args.relay.partition(":")
            self.relay = RelayLink(host, int(port))
        self.dock = FACE.named(self.face.dock)() if self.face.dock and channel is None else None
        self.decks = []
        for n in range(1, args.decks + 1):
            tag = f"{args.prefix}{n}"
            link = self.relay if console or isinstance(self.relay, PanelLink) else DeckLink(self.relay, tag)
            screen = self._screen(n, tag, link)
            number = n if channel is None else channel
            if console:
                jogs = {}
                for spec in args.jog_screen:
                    deck, _, port = spec.partition("=")
                    jogs[int(deck)] = RfbClient(args.vnc_host, int(port), f"jog{deck}")
                self.decks.append(ConsoleView(self.face, number, self.face.tag, self.relay, screen, on_hover, jogs,
                                              on_popup))
            else:
                self.decks.append(FaceDeckView(self.face, number, tag, link, screen, on_hover, on_popup))
        self.mixer_wait = None
        if args.mixer_wait:
            self.mixer_wait = MixerWait(self.relay.state(f"{self.face.tag}mix"), args.mixer_wait)

    def _screen(self, n, tag, link):
        args = self.args
        frames = (FrameFile(os.path.join(args.frame_dir, f"cdj-lcd-{tag}.bin"))
                  if args.frame_dir else None)
        # With the frame dir the launcher also publishes the port each
        # display board's VNC server took there (boot_deck.py).
        port_file = (os.path.join(args.frame_dir, f"cdj-vnc-{tag}.port")
                     if args.frame_dir else None)
        if getattr(self.face, "display", ""):
            # The face's display class draws the screen from MAIN's panel
            # frame (the CDJ-400's VFD has no framebuffer), or over the
            # glass the deck's VNC server shows (the CDJ-900).
            cls = FACE.named(self.face.display)
            return (cls(link, (args.vnc_host, args.vnc_base + n), port_file)
                    if getattr(cls, "framebuffer", False) else cls(link))
        return Screen(RfbClient(args.vnc_host, args.vnc_base + n, f"deck{n}", port_file), frames)

    @property
    def name(self):
        """What a unit of a booth is called."""
        return f"Deck {self.channel}" if self.channel else self.face.title

    def health(self):
        """(name, state, whether that is the normal one) of each deck."""
        if self.channel is None:
            return [d.health() for d in self.decks]
        if self.told != RUNNING:
            return [(self.name, self.told or STARTING, False)]
        words, ok = self.decks[0].health()[1:]
        if not ok:
            return [(self.name, words, False)]
        return [(self.name, "playing" if self.channel and self.decks[0].playing() else RUNNING, True)]

    def start(self):
        if self.attached:
            self.relay.start()
            for d in self.decks:
                d.screen.start()

    def close(self):
        for d in self.decks:
            d.close()
            d.screen.close()
        self.relay.close()
