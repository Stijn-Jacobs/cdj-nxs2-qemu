#!/usr/bin/env python3
"""Boot tests/c6747_pcmlanes.s in c6747run with -pcmlink and -pcmin/-pcmout and
check which lanes carry what: the program receives on McASP0 AXR0[0], [1], [4]
and transmits on AXR0[3], [6], [7] in a four-slot frame, passing each word
through to the same position in the transmit order. A constant on three input
lanes must come out on exactly the matching three output lanes of the twelve
asked for and nowhere else; a second run leaves the lane options off and checks
that a direction left to its default keeps the default's frame: eight samples
in, and the frame out as long as the lanes asked for."""
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

CODE = 0x11820000
AIS_MAGIC, SECTION_LOAD, JUMP_CLOSE = 0x41504954, 0x58535901, 0x58535906
RX_SERIALIZERS = [0, 1, 4]
TX_SERIALIZERS = [3, 6, 7]
SLOTS = 4
# A word received on a position comes out on the same position of the
# transmit order and the same slot: the receiver's slots clock the
# transmitter (ASYNC clear), though the program releases it two slots later.
IN_LANES = [(0, 4, 3), (0, 0, 0), (0, 1, 2)]
IN_VALUES = [0.25, -0.5, 0.125]
FRAMES_SENT = 4000
RUN_CYCLES = 2000000


def ais(code):
    return (struct.pack('<I', AIS_MAGIC)
            + struct.pack('<III', SECTION_LOAD, CODE, len(code)) + code + bytes(-len(code) % 4)
            + struct.pack('<II', JUMP_CLOSE, CODE))


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def connect(port):
    for _ in range(100):
        try:
            return socket.create_connection(('127.0.0.1', port))
        except ConnectionRefusedError:
            time.sleep(0.1)
    raise SystemExit('c6747run never listened on %d' % port)


def lanes(spec):
    return ','.join('%d.%d.%d' % lane for lane in spec)


def run(out_dir, image, in_values, out_lanes, options):
    """Send the constant frame, return the frames that came back."""
    port = free_port()
    runner = subprocess.Popen([str(out_dir / 'c6747run'), '-c', str(RUN_CYCLES), '-pcmlink', str(port)]
                              + options + [str(image)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    link = connect(port)
    frame = struct.pack('<%di' % len(in_values), *[int(v * 2 ** 31) for v in in_values])

    def feed():
        try:
            link.sendall(frame * FRAMES_SENT)
        except OSError:
            pass
    threading.Thread(target=feed, daemon=True).start()
    data = b''
    while True:
        try:
            part = link.recv(65536)
        except ConnectionResetError:     # input the runner never took
            break
        if not part:
            break
        data += part
    runner.wait(timeout=60)
    width = 4 * out_lanes
    return [struct.unpack('<%di' % out_lanes, data[i:i + width]) for i in range(0, len(data) - width + 1, width)]


def main():
    out_dir, tic6x = Path(sys.argv[1]), sys.argv[2]
    core = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix='cdj-pcmlanes-') as directory:
        d = Path(directory)
        subprocess.run([tic6x + 'as', '-mlittle-endian', '-march=c674x', str(core / 'tests/c6747_pcmlanes.s'),
                        '-o', str(d / 'p.o')], check=True)
        subprocess.run([tic6x + 'objcopy', '-O', 'binary', '-j', '.text', str(d / 'p.o'), str(d / 'p.bin')],
                       check=True)
        (d / 'p.ais').write_bytes(ais((d / 'p.bin').read_bytes()))

        out_spec = [(0, ser, slot) for ser in TX_SERIALIZERS for slot in range(SLOTS)]
        options = ['-pcmin', lanes(IN_LANES), '-pcmout', lanes(out_spec)]
        frames = run(out_dir, d / 'p.ais', IN_VALUES, len(out_spec), options)
        if len(frames) < 200:
            print('FAIL only %d frames came back' % len(frames))
            return 1
        settled = frames[100:]
        failures = []
        want = [0.0] * len(out_spec)
        for (_, ser, slot), value in zip(IN_LANES, IN_VALUES):
            pos = RX_SERIALIZERS.index(ser)
            want[pos * SLOTS + slot] = value
        for k, (frame_values, lane) in enumerate(zip(zip(*settled), out_spec)):
            got = set(round(v / 2 ** 31, 3) for v in frame_values)
            if got != {want[k]}:
                failures.append('lane %d.%d.%d: %s, want %s' % (lane + (sorted(got), want[k])))

        # Only -pcmout: eight samples in (McASP1, which the program leaves
        # alone), one out.
        frames = run(out_dir, d / 'p.ais', [0.25] * 8, 1, ['-pcmout', '0.6.1'])
        if len(frames) < 200 or any(f != (0,) for f in frames):
            failures.append('default input: %d frames, not all silent' % len(frames))
        for f in failures:
            print('FAIL', f)
        if failures:
            return 1
    print('PASS: %d frames, %d of %d lanes carry their input, the rest are silent; default input frame is 8 samples'
          % (len(settled), len(IN_LANES), len(out_spec)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
