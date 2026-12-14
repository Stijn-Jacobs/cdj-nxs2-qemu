# SPDX-License-Identifier: GPL-2.0-or-later
"""The XDJ-AZ mixer MCU's two input boards, fed with the user's controls:
what its panel MCU (MPNL) and its fader board would send it for the knobs,
buttons and faders as they are set. This carries input only; the MCU's own
firmware turns it into the mixer's state and the DSP's words.

The controls come from the stand-in (framelink controls=) in the layout the
MCU answers the player in, 0x80 bytes a frame. The MCU takes the panel
frame from those bytes at a fixed shift, as its firmware forwards them:
buttons 0x14-0x1b from panel bytes 0x08-0x0f, touch 0x1c-0x1e from 0x40-0x42
and the knobs 0x24-0x53 from 0x10-0x3f. BEAT FX SELECT is the exception:
the MCU answers the effect's number (0x55 bits 7:4) for the switch position
it reads in panel byte 0x0a bits 7:4. The panel frame carries FE CA at 4
and a CRC-16/X-25 over 0x44 bytes at 0x44. It clocks one 0x80-byte exchange
per falling edge of the panel's request line (GPIO2_IO03), sent here every
20 ms. The emulated LPSPI shifts a 32-bit word most significant byte first,
so each word's bytes go out last to first to land in the MCU's RAM in
order. The fader board's 8-byte frame, every 10 ms: faders 1-4 and the
crossfader, the frame's 0x0a-0x10, and byte 7 the inverted
end-around-carry sum of bytes 0-6.

The MCU's own keys are the rotary push (the frame's 0x1f bit 0), active low
on GPIO2_IO00, and the matrix of the browse and LOAD keys (0x20-0x21), eight
columns of two rows it scans every 8 ms; the machine's key matrix takes the
keys held, a byte for each row.

  usage: mixer_panel.py <controls port> <panel SPI port> <request pin port> <fader serial port>
                        <rotary push pin port> <key matrix port>
"""
import selectors
import socket
import sys
import time

FRAME = 0x80
# The SELECT position the MCU reads as each effect, by the effect's number, as
# the player counts them: 0 DELAY, ECHO, PING PONG, SPIRAL, HELIX, REVERB,
# FLANGER, PHASER, FILTER, TRIPLET FILTER, TRANS, ROLL, TRIPLET ROLL, MOBIUS.
SELECT = (8, 3, 2, 6, 7, 5, 4, 12, 13, 15, 14, 10, 11, 9, 0, 0)
# The key on each column of the matrix: its bit in 0x20, and in 0x21.
ROWS = ((7, 6, 5, 4, 3, 2, 1, 0), (1, 0, 3, 2, 5, 4, 6, 7))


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


def panel_frame(controls):
    f = bytearray(FRAME)
    f[4:6] = b"\xFE\xCA"
    f[0x08:0x10] = controls[0x14:0x1C]
    f[0x0A] = f[0x0A] & 0x0F | SELECT[controls[0x55] >> 4] << 4
    f[0x10:0x40] = controls[0x24:0x54]
    f[0x40:0x43] = controls[0x1C:0x1F]
    f[0x44:0x46] = crc_x25(f[:0x44]).to_bytes(2, "little")
    return bytes(f[i ^ 3] for i in range(FRAME))


def fader_frame(controls):
    f = bytearray(controls[0x0A:0x10]) + bytes([(controls[0x10] & 3) << 6, 0])
    total = sum(f[:7])
    total = (total & 0xFF) + (total >> 8)
    total = (total & 0xFF) + (total >> 8)
    f[7] = ~total & 0xFF
    return bytes(f)


def held_keys(controls):
    return bytes(sum((keys >> bit & 1) << column for column, bit in enumerate(row))
                 for keys, row in zip(controls[0x20:0x22], ROWS))


def main():
    cport, kport, rport, fport, pport, mport = map(int, sys.argv[1:7])
    panel, request, faders = connect(kport), connect(rport), connect(fport)
    push, matrix = connect(pport), connect(mport)
    pushed = held = None
    controls_link = connect(cport)
    controls, pending, clocked = bytes(FRAME), b"", 0
    sel = selectors.DefaultSelector()
    sel.register(controls_link, selectors.EVENT_READ, "controls")
    sel.register(panel, selectors.EVENT_READ, "panel")
    panel.sendall(panel_frame(controls))
    due, tick = time.monotonic(), 0
    while True:
        for key, _ in sel.select(max(0.0, due - time.monotonic())):
            data = key.fileobj.recv(65536)
            if not data:
                return
            if key.data == "controls":
                pending += data
                whole = len(pending) // FRAME * FRAME
                if whole:
                    controls = pending[whole - FRAME:whole]
                    pending = pending[whole:]
            else:
                clocked += len(data)
                while clocked >= FRAME:
                    clocked -= FRAME
                    panel.sendall(panel_frame(controls))
        if pushed != controls[0x1F] & 1:
            pushed = controls[0x1F] & 1
            push.sendall(b"0" if pushed else b"1")
        if held != held_keys(controls):
            held = held_keys(controls)
            matrix.sendall(held)
        if time.monotonic() >= due:
            faders.sendall(fader_frame(controls))
            request.sendall(b"10"[tick & 1:(tick & 1) + 1])
            tick += 1
            due += 0.010


if __name__ == "__main__":
    main()
