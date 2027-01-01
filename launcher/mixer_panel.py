# SPDX-License-Identifier: GPL-2.0-or-later
"""A mixer MCU's input boards, fed with the user's controls: what its panel
MCU and its fader board would send it for the knobs, buttons and faders as
they are set. This carries input only; the MCU's own firmware turns it into
the mixer's state and the DSP's words.

The controls come from the stand-in (framelink controls=) in the layout the
MCU answers the player in. Everything about the player's wiring is data, the
unit's own mixer_panel.json, which says:

  controls    the size of the controls frame
  pins        optional, for a mixer whose own board the panel is on: the
              machine's chardev id of each endpoint that is not called so there
  request     a line the panel raises for its exchanges: toggled every <every>
              seconds, <levels> being the levels it takes in turn
  frames      the frames sent to an endpoint (one of the MCU's pins), each with
              a size, how it is sent and how it is built from the controls:
                send "clocked"      one frame per frame's worth of bytes the
                                    MCU clocks out on that endpoint
                send {"every": s}   every s seconds; with "refresh": r, only
                                    when it differs from the last one sent or
                                    r seconds have passed. An MCU that runs
                                    slower than its links takes a serial
                                    port's frames late, and those it has not
                                    taken wait in front of the newest one
                wire_xor n          byte i goes out at i ^ n (a bus that
                                    shifts a word most significant byte first)
                fill                the ops that build it, in order: literal
                                    (hex at), copy (from controls), nibble
                                    (a 4-bit field replaced by a table entry
                                    for a field of the controls), bits (a
                                    masked, shifted controls byte), low10 (the
                                    low two bits, <shift> places up, of the
                                    10-bit reading an 8-bit level stands for:
                                    255 is the end of the travel, 1023),
                                    packed12 (<count> 10-bit words of the
                                    controls, each spread over <low> to
                                    <high>, as 12-bit readings behind each
                                    other, lowest bits first),
                                    levels10 (<count> 8-bit levels widened
                                    to 10-bit words, as a clocked serial link
                                    carries its knobs: the level << 2 at the
                                    word's own <order>), delta (how far
                                    the 16-bit count at <from> moved since
                                    the last frame sent there, a signed
                                    little-endian word), checksum
  initial     optional: ops of the same kinds that set the controls before the
              stand-in's first frame arrives
  lamps       optional: the frames the MCU sends an endpoint that carry its
              lamps (size, optional header to align on, at byte header_at of
              the frame, optional wire_xor and checksum as in the frames and
              fill: a frame that fails it is dropped), relayed whole back
              on the controls link, whenever they change, for the stand-in to
              publish; the endpoint may also be a "clocked" one
  level_keys  single keys, one pin level for down and one for up
  inputs      optional: the MCU's own analogue, counter and key inputs, which no
              panel link carries, each a chip pin (a chardev id) and the
              controls bytes it reads:
                reading   a controls byte <from>, <shift> places up: the
                          converter's result, sent as a little-endian 16-bit
                          word
                counter   the little-endian count in controls <from>, <sign>
                          times it, as the encoder's position the MCU's timer
                          counts: a little-endian 32-bit count and a 32-bit
                          word the timer does not read
                ladder    keys on one converter channel through a resistor
                          ladder: <keys> lists [controls byte, mask, reading]
                          from the lowest reading up, the first held one
                          wins, <idle> with none held; sent as a reading
                level     a pin that is <down> while a bit of <mask> is set in
                          the controls byte, else <up>
              each goes out when it changes, to the pin's port if the command
              line names one
  matrix      the key matrix: the controls byte of each row and the key on each
              of its eight columns, sent as a byte per row. A key is a bit
              of that byte, or [controls byte, mask] where the frame has a
              row's keys in more than one
  line_trim   optional, for a mixer whose TRIM knobs turn its LINE and PHONO
              inputs up and down before the converters, where neither its
              panel nor its DSP does it: <inputs>, the values of ch<n>_input
              it holds for, <travel>, the readings at the two ends of the
              knob's 256 steps, and <from_step>, the step below which the
              DSP turns them down after all. booth_hub.py applies it to the
              players' sound, with the table the mixer's own program has
  fields      optional: the names of the controls, for people and tools: where
              each is in the controls frame and what its values mean

  usage: python -m launcher.mixer_panel <player> <controls port> <endpoint>=<port> ...
  With controls port 0 nobody sends controls: they stay as `initial` sets them.
"""
import json
import os
import selectors
import socket
import struct
import sys
import time

from launcher import units


def layout_path(player):
    return os.path.join(units.folder(player), "mixer_panel.json")


def layout(player):
    """The player's mixer panel layout."""
    with open(layout_path(player), encoding="utf-8") as f:
        return json.load(f)


def endpoints(lay):
    """The endpoints (names of the MCU's pins) the layout sends to or reads."""
    names = {f["endpoint"] for f in lay["frames"]}
    names |= {key["endpoint"] for key in lay.get("level_keys", [])}
    for part in ("request", "matrix", "lamps"):
        if part in lay:
            names.add(lay[part]["endpoint"])
    return names


def inputs(lay):
    """The chip pins the layout's own inputs drive."""
    return [spec["pin"] for spec in lay.get("inputs", [])]


def readings(lay, controls):
    """What each of the MCU's own inputs reads for these controls, as the
    record its pin takes."""
    out = {}
    for spec in lay.get("inputs", []):
        if spec["kind"] == "reading":
            out[spec["pin"]] = struct.pack("<H", controls[spec["from"]] << spec["shift"] & 0xFFFF)
        elif spec["kind"] == "counter":
            count = struct.unpack_from("<H", controls, spec["from"])[0]
            out[spec["pin"]] = struct.pack("<iI", spec["sign"] * count, 0)
        elif spec["kind"] == "ladder":
            level = next((level for byte, mask, level in spec["keys"] if controls[byte] & mask), spec["idle"])
            out[spec["pin"]] = struct.pack("<H", level)
        elif spec["kind"] == "level":
            out[spec["pin"]] = (spec["down"] if controls[spec["from"]] & spec["mask"] else spec["up"]).encode()
        else:
            raise ValueError("mixer panel input '%s' is not one this knows" % spec["kind"])
    return out


def connect(port):
    while True:
        try:
            s = socket.create_connection(("127.0.0.1", port))
        except OSError:
            time.sleep(0.2)
            continue
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return s


def crc_x25(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = crc >> 1 ^ 0x8408 if crc & 1 else crc >> 1
    return ~crc & 0xFFFF


def sum8_carry_not(data):
    """The inverted end-around-carry sum of the bytes."""
    total = sum(data)
    total = (total & 0xFF) + (total >> 8)
    total = (total & 0xFF) + (total >> 8)
    return ~total & 0xFF


def sum16_not(data):
    """The inverted 16-bit sum of the bytes."""
    return ~sum(data) & 0xFFFF


CHECKSUMS = {"crc16_x25": crc_x25, "sum8_carry_not": sum8_carry_not, "sum16_not": sum16_not}


def build(frame, controls, before=None):
    """The frame's bytes as the MCU receives them, from the controls and, for
    what a frame says has moved, the controls the one before it was built from."""
    f = bytearray(frame["size"])
    for op in frame["fill"]:
        at, kind = op["at"], op["op"]
        if kind == "literal":
            data = bytes.fromhex(op["hex"])
            f[at:at + len(data)] = data
        elif kind == "copy":
            f[at:at + op["len"]] = controls[op["from"]:op["from"] + op["len"]]
        elif kind == "nibble":
            field = controls[op["from"]] >> op["from_shift"] & 0xF
            f[at] = f[at] & ~(0xF << op["shift"]) & 0xFF | op["table"][field] << op["shift"]
        elif kind == "levels10":
            for n in range(op["count"]):
                word = controls[op["from"] + n] << 2
                f[at + 2 * n:at + 2 * n + 2] = word.to_bytes(2, op.get("order", "big"))
        elif kind == "packed12":
            bits, span = 0, op["high"] - op["low"]
            for n in range(op["count"]):
                level = int.from_bytes(controls[op["from"] + 2 * n:op["from"] + 2 * n + 2], "little") & 0x3FF
                bits |= op["low"] + (level * span + 511) // 1023 << 12 * n
            size = (12 * op["count"] + 7) // 8
            f[at:at + size] = bits.to_bytes(size, "little")
        elif kind == "low10":
            f[at] |= controls[op["from"]] // 85 << op["shift"]
        elif kind == "delta":
            was, now = (int.from_bytes(c[op["from"]:op["from"] + 2], "little") for c in (before or controls, controls))
            f[at:at + 2] = (now - was & 0xFFFF).to_bytes(2, "little")
        elif kind == "bits":
            f[at] = (controls[op["from"]] & op["mask"]) << op["shift"]
        elif kind == "checksum":
            first, last = op["over"]
            value = CHECKSUMS[op["algo"]](f[first:last])
            f[at:at + op["size"]] = value.to_bytes(op["size"], op.get("order", "little"))
        else:
            raise ValueError("mixer panel op '%s' is not one this knows" % kind)
    xor = frame.get("wire_xor", 0)
    return bytes(f[i ^ xor] for i in range(len(f))) if xor else bytes(f)


def held_keys(matrix, controls):
    """The keys held, a byte for each row of the matrix."""
    def held(n, key):
        byte, mask = key if isinstance(key, list) else (matrix["at"] + n, 1 << key)
        return bool(controls[byte] & mask)

    return bytes(sum(held(n, key) << column for column, key in enumerate(row))
                 for n, row in enumerate(matrix["rows"]))


# The relay takes a mixer that has said nothing for a while as stopped, and the
# MCU's frame often stays as it is for longer than that.
LAMP_ALIVE_S = 1.0


def lamp_due(lamp, sent, sent_at, now):
    """True if a lamp frame just received is passed on: a changed one at once,
    an unchanged one once a second, as the sign that the MCU still sends."""
    return lamp != sent or now - sent_at >= LAMP_ALIVE_S


def lamp_frames(lamps, pending):
    """(the whole lamp frames in the bytes received so far, the rest). A frame
    that fails the layout's checksum is not one."""
    size, xor = lamps["size"], lamps.get("wire_xor", 0)
    header = [(lamps.get("header_at", 0) + n ^ xor, b) for n, b in enumerate(bytes.fromhex(lamps.get("header", "")))]
    frames = []
    while True:
        while pending and any(at < len(pending) and pending[at] != b for at, b in header):
            pending = pending[1:]
        if len(pending) < size:
            return frames, pending
        frame = bytes(pending[i ^ xor] for i in range(size))
        check = lamps.get("checksum")
        if check:
            first, last = check["over"]
            sent = int.from_bytes(frame[check["at"]:check["at"] + check["size"]], check.get("order", "little"))
            if CHECKSUMS[check["algo"]](frame[first:last]) != sent:
                frame = None
        if frame:
            frames.append(frame)
        pending = pending[size:]


def main():
    player, cport = sys.argv[1], int(sys.argv[2])
    ports = {name: int(port) for name, port in (arg.split("=") for arg in sys.argv[3:])}
    lay = layout(player)
    size = lay["controls"]
    links = {name: connect(port) for name, port in ports.items()}
    controls_link = connect(cport) if cport else None
    controls, pending, clocked, taken, lamp_bytes, lamp_sent = bytes(size), b"", {}, {}, b"", None
    lamp_at = 0.0
    if lay.get("initial"):
        controls = build({"size": size, "fill": lay["initial"]}, controls)
    inputs_sent = {}

    def push_inputs():
        for pin, word in readings(lay, controls).items():
            if pin in links and inputs_sent.get(pin) != word:
                inputs_sent[pin] = word
                links[pin].sendall(word)

    push_inputs()
    sel = selectors.DefaultSelector()
    if controls_link:
        sel.register(controls_link, selectors.EVENT_READ, ("controls", None))
    # What the MCU sends on an endpoint clocks its next frame, carries its
    # lamps, or both.
    heard = {}
    for frame in lay["frames"]:
        if frame["send"] == "clocked":
            heard.setdefault(frame["endpoint"], {})["clocked"] = frame
            clocked[frame["endpoint"]] = 0
            taken[frame["endpoint"]] = controls
            links[frame["endpoint"]].sendall(build(frame, controls))
    lamps = lay.get("lamps")
    if lamps:
        heard.setdefault(lamps["endpoint"], {})["lamps"] = lamps
    # What nobody asks for is read all the same: the MCU would wait for it.
    for name, link in links.items():
        sel.register(link, selectors.EVENT_READ, ("mcu", heard.get(name, {})))
    timers = [[time.monotonic(), f["send"]["every"], f] for f in lay["frames"] if f["send"] != "clocked"]
    request = lay.get("request")
    if request:
        timers.append([time.monotonic(), request["every"], request])
    tick = 0
    last_sent = {}
    levels = {key["endpoint"]: None for key in lay.get("level_keys", [])}
    held = None
    while True:
        due = min(t[0] for t in timers) if timers else time.monotonic() + 1
        for key, _ in sel.select(max(0.0, due - time.monotonic())):
            data = key.fileobj.recv(65536)
            if not data:
                return
            kind, parts = key.data
            if kind == "controls":
                pending += data
                whole = len(pending) // size * size
                if whole:
                    controls = pending[whole - size:whole]
                    pending = pending[whole:]
                    push_inputs()
                continue
            spec = parts.get("clocked")
            if spec:
                name = spec["endpoint"]
                clocked[name] += len(data)
                while clocked[name] >= spec["size"]:
                    clocked[name] -= spec["size"]
                    links[name].sendall(build(spec, controls, taken[name]))
                    taken[name] = controls
            if "lamps" in parts and controls_link:
                lamp_bytes += data
                whole, lamp_bytes = lamp_frames(parts["lamps"], lamp_bytes)
                for lamp in whole[-1:]:
                    now = time.monotonic()
                    if lamp_due(lamp, lamp_sent, lamp_at, now):
                        lamp_sent, lamp_at = lamp, now
                        controls_link.sendall(lamp)
        for spec in lay.get("level_keys", []):
            level = spec["down"] if controls[spec["at"]] & spec["mask"] else spec["up"]
            if levels[spec["endpoint"]] != level:
                levels[spec["endpoint"]] = level
                links[spec["endpoint"]].sendall(level.encode())
        if lay.get("matrix") and held != held_keys(lay["matrix"], controls):
            held = held_keys(lay["matrix"], controls)
            links[lay["matrix"]["endpoint"]].sendall(held)
        now = time.monotonic()
        for timer in timers:
            if now >= timer[0]:
                spec = timer[2]
                if spec is request:
                    links[spec["endpoint"]].sendall(spec["levels"][tick % len(spec["levels"])].encode())
                    tick += 1
                else:
                    name, refresh = spec["endpoint"], spec["send"].get("refresh", 0)
                    frame = build(spec, controls)
                    was, at = last_sent.get(name, (None, 0))
                    if frame != was or now - at >= refresh:
                        last_sent[name] = frame, now
                        links[name].sendall(frame)
                timer[0] += timer[1]


if __name__ == "__main__":
    main()
