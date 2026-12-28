# SPDX-License-Identifier: GPL-2.0-or-later
"""Deck state -> DJ-202 LEDs. The way back through the bridge.

The DJ-202 lights a button when it receives the SAME channel and note that
button sends, on its output port: velocity 127 on, 0 off (verified on PLAY,
CUE, pads, FX 1-3, TAP, SLIP and KEY LOCK). So an LED needs no map of its own;
it is addressed by its control's name in the controller profile
(controllers/<name>.json).

What to light comes from the deck. Each machine publishes its state through
scripts/run/midi_relay.py (see cdj_stateout_* in hw/dj/):

    <tag> state frm beat=3 bars=13 tempo=0 bpm=1280
    <tag> state pnl <80 hex chars>

`frm` is read off the MAIN->GUI heartbeat after every emulator patch, so the
beat is exactly the box the screen lights. `pnl` is MAIN's frame to the panel
micro, which carries the NXS2's own lamps. A board whose MAIN sends the panel
more than one status page publishes page N as `pnl<N>`.

A player other than the NXS2 names its face (bridge.py --face), and its roles
then light from the lamps measured on that face (FACE_KEYS below), each in
the status page the face gives it.

The NXS2's own lamps:

  pnl byte 0 bit 0   PLAY  slot 0x0B54C05C, setter 0x084DC2D8. Steady on while
                     playing; the instant PLAY paused the deck it began to
                     blink (1 s period in firmware time).
  pnl byte 0 bit 1   CUE   slot 0x0B54C060, setter 0x084DC2E0. Off while
                     playing, blinking at twice PLAY's rate once paused -- the
                     NXS2's "paused off the cue point". Named by behaviour: it
                     has not yet been seen go steady on the cue point.
  pnl byte 3 bit 0x02, byte 3 bit 0x20, byte 3 bit 0x80, byte 4 bit 0x80
                     SD, LINK, rekordbox (PC) and DISC source lamps. Each is
                     steady on while its source is selected and clears when
                     another source key is pressed. USB's own signal is not
                     yet measured -- it is not simply "none of the other
                     four" (that was tried and retracted; see the audit doc).
  pnl byte 2 bit 0x10
                     TEMPO RESET indicator, slot/setter not yet traced.
                     Toggles on press.
  pnl byte 5 bit 0x80, byte 5 bit 0x20
                     BROWSE and TAG LIST lamps, lit while their screen is up.
  pnl bytes 0x16-0x18
                     USB port indicator (separate from the USB source-select
                     key), as a colour: a dim grey (2, 2, 2) while nothing is
                     mounted, else brighter in white or the device's colour.
                     MAIN blinks it itself: while it reads a stick, and while
                     a track from the stick is loaded.

The frame builder is FUN_0844F808 (most of it was undefined in Ghidra); MAIN
toggles the bit itself to blink, so mirroring the bit reproduces the NXS2's
own blink rate with no timer here.

The scheme, per deck (roles bound to controls in the mapping's "leds"):

  play   mirrors the NXS2's PLAY lamp.
  cue    mirrors the NXS2's CUE lamp.
  slip   mirrors the NXS2's SLIP lamp (pnl byte 0 bit 7), on SLIP.
  master_tempo
         mirrors the NXS2's MASTER TEMPO lamp (pnl byte 1 bit 2), on KEY LOCK.
  ring   mirrors the NXS2's jog ring light (pnl byte 2, two 2-bit levels), on
         the headphone CUE buttons: lit at any level, so SLIP's flash shows.
  source_sd, source_disc, source_link, source_pc
         mirror the NXS2's SD/DISC/LINK/rekordbox source-select lamps. USB's
         is not wired here yet -- its signal has not been measured.
  tempo_reset
         mirrors the NXS2's TEMPO RESET indicator, on TEMPO RESET.
  browse, tag_list
         mirror the NXS2's BROWSE and TAG LIST lamps. Not on the DJ-202.
  usb_indicator
         mirrors the NXS2's USB port indicator (lit while a medium is
         mounted). Not on the DJ-202.
  beat   four LEDs (FX 1, FX 2, FX 3, TAP) show the firmware's beat in the
         bar, exactly as the screen's beat box does (held while paused). In
         the LAST BAR of a phrase (the deck's own Bars countdown <= 4) they
         FILL instead -- 1, 1-2, 1-2-3, all four -- so the phrase turn is
         visible before it lands.
  pads   a pad with a binding is lit, so the unit shows what it can do. On a
         player whose pad LEDs are known (RGB_LAMPS or LAMPS in its
         actions.py) a pad is lit while the player's own is, whatever its
         colour, and a pad bound to another key shows that key's lamp.
"""
import json
import os
import sys
import time

import mido

EMU = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if EMU not in sys.path:
    sys.path.append(EMU)
from launcher import units  # noqa: E402

# pnl byte, mask: the lamp is lit while any masked bit is set. A role mapped in
# the mapping but missing here stays dark -- SYNC, which needs a second deck
# to lock to before its lamp can be seen.
#
# The jog ring (JOGILM_W / JOGILM_R on the schematic) is two 2-bit levels in
# byte 2: bits 3:2 from slot 0x0B54C09C, bits 1:0 from 0x0B54C0A0 (getters
# 0x084DC640 / 0x084DC64A, packed at 0x0844F990). FUN_084DC768 sets them from
# the JOG BRIGHTNESS setting (*0x0A35F6E0). Bits 3:2 read 3 whenever a deck is
# up and flash on SLIP (the SLIP FLASHING setting); bits 1:0 have never been
# seen lit, so which field is white and which red is by behaviour. The
# headphone CUE LED has one colour, so it shows the ring lit at any level.
LAMPS = {
    "play": (0x00, 0x01),
    "cue": (0x00, 0x02),
    "slip": (0x00, 0x80),           # on at the 1st SLIP press, off at the 2nd
    "master_tempo": (0x01, 0x04),   # on at the 1st MT press, off at the 2nd
    "ring": (0x02, 0x0F),
    "source_sd": (0x03, 0x02),      # dev_sd
    "source_link": (0x03, 0x20),    # dev_link
    "source_pc": (0x03, 0x80),      # dev_rekordbox
    "source_disc": (0x04, 0x80),    # dev_disc
    "tempo_reset": (0x02, 0x10),
    "browse": (0x05, 0x80),
    "tag_list": (0x05, 0x20),
    "usb_indicator": (0x16, 0xFCFCFC),  # any of the three above the grey
}
# source_usb has no LAMPS entry: pressing dev_usb never set a bit anywhere in
# byte 3/4 (unlike dev_sd/dev_disc/dev_link, each its own bit there), and "USB
# is lit whenever none of the other three are" was tried and retracted -- it
# is an inference, not a measured signal, and this project wires only what
# the firmware is measured to send. usb_indicator above is a different lamp
# (the port indicator next to the slot, not the source-select key) and does
# have a measured signal.
ROLE_NAMES = tuple(LAMPS)
# The face key whose measured lamp (players/<model>/face.json) each role mirrors,
# on a player that names its face: its lamps are those the face lights.
FACE_KEYS = {
    "play": "PLAY/PAUSE",
    "cue": "CUE",
    "slip": "SLIP",
    "master_tempo": "MASTER TEMPO",
    "tempo_reset": "TEMPO RESET",
    "vinyl": "VINYL",
    "rev": "DIRECTION REV",
    "loop_in": "LOOP IN",
    "loop_out": "LOOP OUT",
    "reloop": "RELOOP/EXIT",
    "beat_1": "AUTO BEAT LOOP 1",
    "beat_2": "AUTO BEAT LOOP 2",
    "beat_4": "AUTO BEAT LOOP 4",
    "beat_8": "AUTO BEAT LOOP 8",
    "browse": "BROWSE",
    "tag_list": "TAG LIST",
    "info": "INFO",
    "menu": "MENU",
    "eject": "DISC EJECT",
    "standby": "STANDBY",
    "source_sd": "SD",
    "source_link": "LINK",
    "source_pc": "PC",
    "source_usb": "USB",
    "source_disc": "DISC",
    "usb_indicator": "USB ACTIVITY",
}
BLINK_S = 1.5           # a lamp dark for longer than this is off, not blinking
STALE_S = 3.0           # no state for this long: the deck is gone, go dark


def face_lamps(face):
    """{role: (byte, mask, page)} for the FACE_KEYS lamps players/<face>/face.json
    has measured."""
    with open(os.path.join(units.folder(face), "face.json"), encoding="utf-8") as f:
        lamps = {k["name"]: k["lamp"] for k in json.load(f)["keys"] if "lamp" in k}
    return {role: (int(lamps[key][0], 16), lamps[key][1], (lamps[key][2:] or [1])[0])
            for role, key in FACE_KEYS.items() if key in lamps}


def lamp_lit(frame, name, lamps=LAMPS):
    """True while the panel `frame` lights the named lamp. A mask wider than a
    byte goes on into the bytes after it, its low eight bits the first one's (a
    colour lamp, lit by any of its channels). A negative mask names bits the MCU sets while the lamp is dark (the XDJ-XZ's full-colour
    LEDs flag a dark LED, and their colour bytes stay dim rather than zero). A
    list of (byte, mask) is a lamp lit while all of them hold: one with a dim
    level the player flags in a bit of its own."""
    if isinstance(lamps[name], list):
        return all(holds(frame, *test) for test in lamps[name])
    return holds(frame, *lamps[name][:2])


def holds(frame, byte, mask):
    """One (byte, mask) test of lamp_lit."""
    if byte >= len(frame):
        return False
    if mask < 0:
        return not frame[byte] & -mask
    return bool(int.from_bytes(frame[byte:byte + (mask.bit_length() + 7) // 8], "little") & mask)


def lamp_page(lamps, name):
    """The status page the named lamp's bit is in."""
    return lamps[name][2] if isinstance(lamps[name], tuple) and len(lamps[name]) > 2 else 1


def panel_page(kind):
    """The status page a state line carries: `pnl` is page 1, `pnl<N>` page N."""
    if kind == "pnl":
        return 1
    if kind.startswith("pnl") and kind[3:].isdigit():
        return int(kind[3:])
    return None


def parse_state(payload):
    """'frm beat=3 bpm=1280' -> ('frm', {'beat': 3, 'bpm': 1280}); 'pnl <hex>' or
    'pnl<N> <hex>' -> bytes; 'vu <l> <r>' -> ('vu', (l, r)), each a level 0-1
    from a meter's per-thousand reading."""
    kind, _, rest = payload.partition(" ")
    if panel_page(kind):
        try:
            return kind, bytes.fromhex(rest.strip())
        except ValueError:
            return None, None
    if kind == "vu":
        try:
            l, r = (int(v) for v in rest.split()[:2])
        except ValueError:
            return None, None
        return kind, (l / 1000.0, r / 1000.0)
    if kind == "frm":
        fields = {}
        for item in rest.split():
            k, _, v = item.partition("=")
            try:
                fields[k] = int(v)
            except ValueError:
                pass
        return kind, fields
    return None, None


def _key(action, player):
    """The one of a binding's action names that the player has, or None."""
    names = [action] if isinstance(action, str) else action
    return next((n for n in names if n in player.ACTIONS), None)


class LedSurface:
    """The DJ-202's lamps. Sends only what changed; MIDI out is not free."""

    def __init__(self, controls, port_name, dry_run=False, show=False, layer_channels=None):
        self.controls = controls
        # On its second deck layer a unit's buttons, and so their LEDs, are on another channel.
        self.layer_channels = {int(k): v for k, v in (layer_channels or {}).items()}
        self.show = show            # print each change
        self.port = None if dry_run else mido.open_output(port_name)
        self.lit = {}

    def address(self, name):
        c = self.controls.get(name)
        if c is None or c["type"] != "note":
            return None
        return c["channel"], c["number"]

    def set(self, name, on):
        addr = self.address(name)
        if addr is None:
            return
        vel = 127 if on else 0
        if self.lit.get(addr) == vel:
            return
        self.lit[addr] = vel
        self._send(addr, vel)
        if self.show:
            print(f"light {name} {'on' if on else 'off'}")

    def forget(self, channel, note):
        """The unit drives a button's own LED on press/release, behind our
        back, so the next render must re-send it rather than trust the cache."""
        for own, layered in self.layer_channels.items():
            if channel == layered:
                self.lit.pop((own, note), None)
        self.lit.pop((channel, note), None)

    def _send(self, addr, vel):
        channel, note = addr
        if self.port:
            for ch in {channel, self.layer_channels.get(channel, channel)}:
                self.port.send(mido.Message("note_on", channel=ch, note=note, velocity=vel))

    def all_off(self):
        for addr in self.lit:
            self._send(addr, 0)
        self.lit.clear()

    def close(self):
        if self.port:
            self.port.close()


class DeckLeds:
    """One deck's state and the LEDs it drives."""

    def __init__(self, deck, tag, roles, surface, pads, lamps=LAMPS, player_pads=None, pad_lit=None,
                 key_pads=None):
        self.deck = deck
        self.tag = tag
        self.roles = roles
        self.surface = surface
        self.pads = pads
        self.player_pads = player_pads or {}    # control -> where the player's own LED is in its frame
        self.pad_lit = pad_lit
        self.key_pads = key_pads or {}          # control -> the lamp role it shows
        self.lamps = lamps
        self.shows = {}             # role -> the one shown in its place, on a second deck layer
        self.frm = {}
        self.pages = {}             # status page -> MAIN's latest panel frame
        self.seen = float("-inf")
        self.announced = False

    def update(self, kind, value, panel_diff=False):
        self.seen = time.time()
        if not self.announced:
            self.announced = True
            print(f"leds: {self.deck} ({self.tag}) is publishing state")
        if kind == "frm":
            self.frm = value
        elif panel_page(kind) is not None:
            page = panel_page(kind)
            if panel_diff and page in self.pages:
                self._print_panel_diff(value, self.pages[page], kind)
            self.pages[page] = value

    def lamp(self, name):
        if name not in self.lamps:
            return False
        frame = self.pages.get(lamp_page(self.lamps, name))
        return frame is not None and lamp_lit(frame, name, self.lamps)

    def _print_panel_diff(self, new, old, label):
        changes = [f"[{i:02x}] {a:02x}->{b:02x}"
                   for i, (a, b) in enumerate(zip(old, new)) if a != b]
        if changes:
            print(f"{label} {self.deck}: {'  '.join(changes)}")

    def render(self, now):
        live = now - self.seen < STALE_S

        # The beat box as the NXS2 screen draws it: no play gate. A gate on
        # "PLAY steadily lit" held the LEDs dark for 1.5 s after every
        # resume, which read on the controller as the bar restarting.
        beat_leds = self.roles.get("beat", [])
        beat = self.frm.get("beat", 0)
        bars = self.frm.get("bars", 0)
        in_bar = live and 1 <= beat <= len(beat_leds)
        fill = in_bar and 0 < bars <= len(beat_leds)
        for i, name in enumerate(beat_leds, start=1):
            self.surface.set(name, in_bar and (i <= beat if fill else i == beat))

        for role in self.lamps:
            if role in self.roles:
                self.surface.set(self.roles[role], live and self.lamp(self.shows.get(role, role)))
        for name in self.pads:
            self.surface.set(name, True)
        for name, at in self.player_pads.items():
            self.surface.set(name, live and self.pad_lit(self.pages.get(1, b""), at))
        for name, role in self.key_pads.items():
            self.surface.set(name, live and self.lamp(role))


class Leds:
    """Every deck's LEDs, fed from relay state lines."""

    def __init__(self, controls, mapping, port_name, dry_run=False,
                 panel_diff=False, lamps=LAMPS, player=None, show=False, layer_channels=None):
        self.surface = LedSurface(controls, port_name, dry_run, show, layer_channels)
        self.lamps = lamps
        self.in_mixer = getattr(player, "MIXER_LAMP_ROLES", ())
        self.panel_diff = panel_diff
        decks = {k: v for k, v in mapping["decks"].items()
                 if not k.startswith("_")}
        bound = {n: s for n, s in mapping["bindings"].items()
                 if not n.startswith("_")}
        led_roles = mapping.get("leds", {})
        rgb = getattr(player, "RGB_LAMPS", {})
        # A mixer MCU of its own publishes its lamps as a page beside the decks'.
        in_mixer = getattr(player, "MIXER_LAMP_ROLES", ())
        mixer_roles, mixer_pads = {}, {}
        if player:
            bound = {n: {**s, "action": _key(s["action"], player)} for n, s in bound.items()}
        self.by_tag = {}
        self.first = next(iter(decks.values()), None)
        self.switches = {}          # deck switch -> whether its side is on the second deck
        self.color_fx = [role for role in lamps if role.startswith("color_fx_")]
        self.color_fx_seen = None   # when one was last lit, or when they were first known
        for deck, tag in decks.items():
            roles = led_roles.get(deck, {})
            pads = sorted(n for n, s in bound.items()
                          if s.get("deck") == deck and "/pad_" in n and n not in roles.values()
                          and controls.get(n, {}).get("led")
                          and s["action"])
            player_pads = {n: rgb[bound[n]["action"]] for n in pads if bound[n]["action"] in rgb}
            player_pads.update((n, rgb[r]) for r, n in roles.items() if r in rgb and r not in lamps)
            key_pads = {n: bound[n]["action"] for n in pads
                        if player and n not in player_pads and bound[n]["action"] in lamps}
            mixer_roles.update((r, n) for r, n in roles.items() if r in in_mixer)
            mixer_pads.update((n, r) for n, r in key_pads.items() if r in in_mixer)
            self.by_tag[tag] = DeckLeds(
                deck, tag, {r: n for r, n in roles.items() if r not in in_mixer}, self.surface,
                [n for n in pads if n not in player_pads and n not in key_pads], lamps, player_pads,
                getattr(player, "pad_lit", None) or (lambda frame, at: any(player.pad_rgb(frame, at))),
                {n: r for n, r in key_pads.items() if r not in in_mixer})
        if in_mixer:
            # The decks' tags are the player's word and the deck's number.
            tag = next(iter(decks.values()))[:-1] + player.MIXER_LAMP_PAGE
            self.by_tag[tag] = DeckLeds("mixer", tag, mixer_roles, self.surface, [], lamps, key_pads=mixer_pads)

    def feed(self, tag, payload):
        deck = self.by_tag.get(tag)
        if deck is None:
            return
        kind, value = parse_state(payload)
        if kind:
            deck.update(kind, value, self.panel_diff)
            states = [self.lit(self.first, role) for role in self.color_fx]
            if any(states) or self.color_fx_seen is None and None not in states:
                self.color_fx_seen = time.time()

    def lit(self, tag, role):
        """Whether the player lights the role's lamp on this deck, or None while
        it is not known: a lamp the player does not send, or none sent lately."""
        if role in self.in_mixer:
            tag = next(t for t, d in self.by_tag.items() if d.deck == "mixer")
        deck = self.by_tag.get(tag)
        if role not in self.lamps or deck is None or time.time() - deck.seen > STALE_S \
                or lamp_page(self.lamps, role) not in deck.pages:
            return None
        return deck.lamp(role)

    def color_fx_dark(self):
        """Whether every SOUND COLOR FX lamp is out, and not only for the dark
        half of a blink. None while the lamps are not known."""
        states = [self.lit(self.first, role) for role in self.color_fx]
        if not states or None in states:
            return None
        return not any(states) and time.time() - self.color_fx_seen > BLINK_S

    def layer(self, switch, swap, on):
        """One side of the controller changed decks: its switch lights, and its
        channel CUE shows the other channel's."""
        self.switches[switch] = on
        for deck in self.by_tag.values():
            for here, there in swap.items():
                for role in deck.roles:
                    if role.startswith(here):
                        deck.shows[role] = there + role[len(here):] if on else role

    def render(self):
        now = time.time()
        for switch, on in self.switches.items():
            self.surface.set(switch, on)
        for deck in self.by_tag.values():
            deck.render(now)

    def hello(self):
        """A one-bar sweep across every beat LED: the bridge owns the lamps."""
        rows = [d.roles.get("beat", []) for d in self.by_tag.values()]
        for step in range(max((len(r) for r in rows), default=0)):
            for row in rows:
                for i, name in enumerate(row):
                    self.surface.set(name, i == step)
            time.sleep(0.12)
        self.surface.all_off()

    def close(self):
        self.surface.all_off()
        self.surface.close()
