# SPDX-License-Identifier: GPL-2.0-or-later
"""The Linux players' panel port (linux/standin/kinds/framelink.c) on the
XDJ-AZ's own stand-in rows: a controller bridge's lines change the sub-MCU
frames the player reads, a press is never lost to a quick release, a bridge
that goes away leaves nothing held or turning, and the deck lamps go back the
way midi/bridge.py reads them. Built on the host from tests/linux/standin_panel.c."""
import os
import shutil
import subprocess
import sys

import pytest

EMU = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if EMU not in sys.path:
    sys.path.insert(0, EMU)

from linux import image  # noqa: E402

CC = shutil.which("gcc") or shutil.which("cc")

# The rows in table order: the two decks, the ErP, the mixer, then the panel.
DECK_L, DECK_R, ERP, MIXER = range(4)


@pytest.fixture(scope="module")
def runner(tmp_path_factory):
    if not CC or os.name == "nt":
        pytest.skip("no C compiler with POSIX sockets and threads")
    out = str(tmp_path_factory.mktemp("standin") / "standin_panel")
    subprocess.run([CC, "-O1", "-Wall", "-o", out, os.path.join(EMU, "tests", "linux", "standin_panel.c"), "-lpthread"],
                   check=True)
    return out


def crc_x25(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return ~crc & 0xFFFF


class Az:
    """The XDJ-AZ's four links, open; steps are queued, then run() plays them
    and returns each read's frame (its CRC checked) and each lamp line."""

    def __init__(self, runner):
        self.runner = runner
        table = image.standin_table(image.family_dir("rk3399-pdj"), ["subucom", "panel_xdjaz"])
        rows = table.splitlines()
        self.crc_at = [int(dict(a.split("=", 1) for a in r.split()[3:])["crc"], 0) for r in rows[:4]]
        self.steps = ["row " + r for r in rows] + ["open %d" % u for u in range(4)]
        self.reads = []

    def line(self, text):
        self.steps.append("line " + text)

    def read(self, unit):
        self.steps.append("read %d" % unit)
        self.reads.append(unit)

    def tx(self, unit, frame):
        self.steps.append("tx %d %s" % (unit, frame.hex()))

    def gone(self):
        self.steps.append("gone")

    def run(self):
        out = subprocess.run([self.runner], input="\n".join(self.steps) + "\n", capture_output=True, text=True,
                             check=True).stdout.splitlines()
        lamps = [line for line in out if " state " in line]
        frames = [bytes.fromhex(line) for line in out if " state " not in line]
        assert len(frames) == len(self.reads)
        for frame, unit in zip(frames, self.reads):
            at = self.crc_at[unit]
            assert int.from_bytes(frame[at:at + 2], "little") == crc_x25(frame[:at])
        return frames, lamps


@pytest.fixture
def az(runner):
    return Az(runner)


def test_a_tap_shorter_than_one_frame_is_still_read_once(az):
    az.line("az1 e2:0x02:hold")
    az.line("az1 e2:0x02:rel")
    az.read(ERP)
    az.read(ERP)
    (pressed, released), _ = az.run()
    assert pressed[0x0A] & 0x02 and not released[0x0A] & 0x02


def test_a_key_already_read_releases_at_once(az):
    az.line("az2 e2:0x04:hold")
    az.read(ERP)
    az.line("az2 e2:0x04:rel")
    az.read(ERP)
    (pressed, released), _ = az.run()
    assert pressed[0x12] == 0x04 and released[0x12] == 0


def test_the_fields_reach_the_mixer_and_each_deck(az):
    az.line("az1 m0x0a:200:w8")
    az.line("az1 m0x22:-3:add16")
    az.line("az2 d0x10:0x3ff:w10")
    az.line("az1 d0x0c:555:w16")
    az.read(MIXER)
    az.read(DECK_R)
    az.read(DECK_L)
    (mixer, right, left), _ = az.run()
    assert mixer[0x0A] == 200
    assert int.from_bytes(mixer[0x22:0x24], "little") == 0xFFFD
    assert right[0x10] == 0xFF and right[0x11] & 3 == 3
    assert int.from_bytes(left[0x0C:0x0E], "little") == 555
    assert int.from_bytes(right[0x0C:0x0E], "little") == 0xFFFF


def test_a_big_endian_counter_moves_by_one_a_step_across_its_byte_boundary(az):
    az.line("az1 m0x22:0:w8")
    az.line("az1 m0x23:0:w8")
    az.line("az1 m0x22:255:add16be")
    az.line("az1 m0x22:2:add16be")
    az.line("az1 m0x30:0:w8")
    az.line("az1 m0x31:0:w8")
    az.line("az1 m0x30:-1:add16be")
    az.read(MIXER)
    (mixer,), _ = az.run()
    assert int.from_bytes(mixer[0x22:0x24], "big") == 257
    assert int.from_bytes(mixer[0x30:0x32], "big") == 0xFFFF


def test_a_level_step_stops_at_either_end_of_its_byte(az):
    az.line("az1 m0x0a:240:w8")
    az.line("az1 m0x0a:26:add8")
    az.line("az1 m0x0a:26:add8")
    az.line("az1 m0x0b:10:w8")
    az.line("az1 m0x0c:0x40:w8")
    az.line("az1 m0x0b:-26:add8")
    az.read(MIXER)
    (mixer,), _ = az.run()
    assert (mixer[0x0A], mixer[0x0B], mixer[0x0C]) == (0xFF, 0, 0x40)


def test_a_switch_writes_its_bit_field_and_leaves_the_rest_of_the_byte(az):
    az.line("az1 m0x0a:0xff:w8")
    az.line("az1 m0x0a:1:f0x30")
    az.line("az1 m0x0b:0:w8")
    az.line("az1 m0x0b:5:f0x1c")
    az.line("az1 m0x0b:2:f0xc0")
    az.line("az1 m0x0b:0x1f:f0x03")
    az.read(MIXER)
    (mixer,), _ = az.run()
    assert mixer[0x0A] == 0xDF
    assert mixer[0x0B] == 0x80 | 5 << 2 | 3


def test_a_bit_field_op_needs_a_mask_of_one_byte(az):
    az.line("az1 m0x0a:0x55:w8")
    az.read(MIXER)
    for op in ("f", "f0", "f0x100", "fx"):
        az.line("az1 m0x0a:0:%s" % op)
    az.read(MIXER)
    (before, after), _ = az.run()
    assert after == before


def test_the_bit_lines_still_work_beside_the_bridge(az):
    az.line("3 6 3 0")
    az.read(MIXER)
    (mixer,), _ = az.run()
    assert not mixer[6] & 0x08


def test_a_bridge_that_goes_away_leaves_no_key_held_and_no_jog_turning(az):
    az.line("az1 e2:0x02:hold")
    az.line("az1 m0x0a:200:w8")
    az.read(ERP)
    az.line("az1 d0x0c:600:w16")
    az.line("az1 d0x09:0x02:hold")
    az.line("az1 d0x09:0x04:rel")
    az.read(DECK_L)
    az.gone()
    az.read(ERP)
    az.read(DECK_L)
    az.read(MIXER)
    (_, turning, erp, deck, mixer), _ = az.run()
    assert turning[0x09] == 0x02 and int.from_bytes(turning[0x0C:0x0E], "little") == 600
    assert not erp[0x0A] & 0x02
    assert deck[0x09] == 0x04 and int.from_bytes(deck[0x0C:0x0E], "little") == 0xFFFF
    # A fader stays where it was left.
    assert mixer[0x0A] == 200


def test_the_deck_lamps_go_back_when_they_change(az):
    sent = bytearray(0x80)
    sent[0x08 + 3] = 0x02
    sent[0x40 + 3] = 0x08
    az.tx(ERP, bytes(sent))
    az.tx(ERP, bytes(sent))
    az.steps.append("wait 50")
    sent[0x40 + 3] = 0x0A
    az.tx(ERP, bytes(sent))
    _, lamps = az.run()
    left, right = bytearray(0x38), bytearray(0x38)
    left[3], right[3] = 0x02, 0x08
    first = ["az1 state pnl " + left.hex(), "az2 state pnl " + right.hex()]
    assert lamps[:2] == first
    right[3] = 0x0A
    assert lamps[-1] == "az2 state pnl " + right.hex()
    # Unchanged lamps go again only with the once-a-second report.
    assert all(line in first or line.startswith("az1 ") for line in lamps[2:-1])


def test_the_mixer_lamps_go_back_with_both_decks(runner):
    # The XDJ-RX3's mixer lamps (byte 0x13) are not in either deck's 4-byte
    # block: its row adds them to the end of each, then the pad LEDs, which come
    # from another unit's frame and read zero until that unit has sent one.
    row = image.standin_table(image.family_dir("imx6-pdj"), ["subucom_eup_rx3"]).splitlines()[0]
    sent = bytearray(0x64)
    sent[0x01], sent[0x05], sent[0x13] = 0x40, 0x20, 0x40
    out = subprocess.run([runner], input="row %s\nopen 0\ntx 0 %s\n" % (row, sent.hex()), capture_output=True,
                         text=True, check=True).stdout.splitlines()
    shared = sent[0x13:0x14] + bytes(0x30) + bytes(5 + 1 + 8)
    assert out == ["rx31 state pnl " + (sent[0:4] + shared).hex(), "rx32 state pnl " + (sent[4:8] + shared).hex()]


def _lamp_blocks(runner, names, frames, writes=()):
    """Each deck's last block, after `frames` (unit -> TX frame, the reporting
    unit 0 last) and the player's levels on GPIO output pins."""
    rows = image.standin_table(image.family_dir("imx6-pdj"), names).splitlines()
    steps = ["row " + r for r in rows] + ["open %d" % u for u in range(len(rows))]
    steps += ["row gpiodrv /dev/gpiodrv gpio byte0=1"]
    for n, (pin, level) in enumerate(writes):
        steps += ["gpio %d %d" % (len(rows), pin), "gwrite %d %d" % (len(rows), level)]
    steps += ["tx %d %s" % (u, f.hex()) for u, f in sorted(frames.items(), reverse=True)]
    out = subprocess.run([runner], input="\n".join(steps) + "\n", capture_output=True, text=True,
                         check=True).stdout.splitlines()
    return {line.split()[0][-1]: bytes.fromhex(line.split()[-1]) for line in out if " state pnl " in line}


def test_a_lamp_blocks_ranges_step_to_the_right_decks_bytes_and_take_gpio_pins(runner):
    # The XDJ-RX2's: the channel meters are channel 2's first in the frame, the
    # LOOP keys' bytes the right deck's first, and its key lamps on GPIO pins.
    eup, sub = bytes(range(1, 0x65)), bytes(range(0x80, 0x100))
    blocks = _lamp_blocks(runner, ["subucom_eup_rx", "subucom_sub"], {0: eup, 1: sub}, [(162, 1), (161, 0), (116, 1)])
    keys = bytes([1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1])
    for deck, meter, leds, loop in (("1", 0x0E, 0x00, 0x63), ("2", 0x0C, 0x30, 0x62)):
        base = 4 * (int(deck) - 1)
        assert blocks[deck] == (eup[base:base + 4] + eup[meter:meter + 2] + eup[0x08:0x0A] + eup[0x0A:0x0B]
                                + eup[0x13:0x14] + sub[leds:leds + 0x30] + sub[loop:loop + 1] + keys), deck


def test_another_mcus_lamps_stay_lit_through_one_dark_frame(runner):
    # The XDJ-XZ's PLAY, CUE and LOOP lamps are byte 5 of the frame to a deck's
    # jog CPU, some of them off in one frame now and then. Off for good, they
    # go out a report later.
    rows = image.standin_table(image.family_dir("imx6-pdj"), ["subucom"]).splitlines()
    unit3 = next(n for n, row in enumerate(rows) if " unit=3 " in row)

    def report(lamps):
        return ["wait 50", "tx %d %s" % (unit3, (bytes(5) + bytes([lamps]) + bytes(0x8E)).hex()), "tx 0 " + bytes(0x74).hex()]

    steps = ["row " + r for r in rows] + ["open 0", "open %d" % unit3]
    for lamps in (0x0F, 0x03, 0x0F, 0x0C, 0x0C, 0x0D):
        steps += report(lamps)
    out = subprocess.run([runner], input="\n".join(steps) + "\n", capture_output=True, text=True, check=True).stdout
    seen = [bytes.fromhex(line.split()[-1])[0x36] for line in out.splitlines() if line.startswith("xz1 ")]
    # Once a second a report goes out unchanged.
    assert [b for n, b in enumerate(seen) if n == 0 or b != seen[n - 1]] == [0x0F, 0x0C, 0x0D]


def test_a_decks_lamps_go_out_at_most_thirty_times_a_second(runner):
    row = image.standin_table(image.family_dir("imx6-pdj"), ["subucom_eup_rr"]).splitlines()[0]
    steps = ["row " + row, "open 0"] + ["tx 0 %s" % (bytes([n]) + bytes(0x63)).hex() for n in range(1, 30)]
    out = subprocess.run([runner], input="\n".join(steps + ["wait 50", "tx 0 " + (bytes([99]) + bytes(0x63)).hex()]) + "\n",
                         capture_output=True, text=True, check=True).stdout.splitlines()
    left = [line.split()[-1][:2] for line in out if line.startswith("rr1 ")]
    assert left[0] == "01" and left[-1] == "63" and len(left) < 10


def test_the_opusquads_lamps_come_from_three_mcus_frames(runner):
    # Rows: the left and right deck MCU, the ErP, the mixer's. The deck MCUs'
    # bytes are each deck's own unit's, the mixer's the deck's turn of four.
    rows = image.standin_table(image.family_dir("rk3399-pdj"), ["subucom_opus"]).splitlines()
    left, right, mixer, erp = (bytes([base + i % 0x40 for i in range(size)])
                               for base, size in ((0x40, 0xC0), (0x80, 0xC0), (0xC0, 0x80), (0x00, 0x80)))
    steps = ["row " + r for r in rows] + ["open %d" % u for u in range(4)]
    steps += ["tx %d %s" % (u, f.hex()) for u, f in ((0, left), (1, right), (3, mixer), (2, erp))]
    out = subprocess.run([runner], input="\n".join(steps) + "\n", capture_output=True, text=True,
                         check=True).stdout.splitlines()
    assert out == ["op1 state pnl " + (erp[0x08:0x18] + left[:0x2E] + mixer[0x1C:0x20]).hex(),
                   "op2 state pnl " + (erp[0x18:0x28] + right[:0x2E] + mixer[0x20:0x24]).hex()]


def test_lines_the_panel_cannot_place_are_dropped(az):
    az.read(ERP)
    az.read(MIXER)
    az.line("az1 x0x02:1:hold")
    az.line("az1 e2:1:spin")
    az.line("az1 m0x5f:0xffff:w16")
    az.read(ERP)
    az.read(MIXER)
    (erp, mixer, erp_after, mixer_after), _ = az.run()
    assert (erp_after, mixer_after) == (erp, mixer)


def test_a_gpio_key_pulls_its_pin_low_and_its_tap_is_read_once(runner):
    steps = ["row gpiodrv /dev/gpiodrv gpio byte0=1", "gpio 0 0x95",
             "row gpiodrv /dev/gpiodrv gpio byte0=1", "gpio 1 0x92",
             "gread 0", "line rx1 g0x95:0x01:hold", "line rx1 g0x95:0x01:rel",
             "gread 1", "gread 0", "gread 0", "gread 0",
             "line rx1 g0x92:0x01:hold", "gone", "gread 1", "gread 1"]
    out = subprocess.run([runner], input="\n".join(steps) + "\n", capture_output=True, text=True,
                         check=True).stdout.splitlines()
    assert out == ["gpio 0 1",
                   # Another pin sees nothing; the tap is held until read, then let go.
                   "gpio 0 1", "gpio 1 0", "gpio 1 1", "gpio 0 1",
                   # A bridge that goes away lets its key go, once the press is read.
                   "gpio 1 0", "gpio 1 1"]


class Keys(Az):
    """The XDJ-AZ's links with its key table loaded, played from the keyboard."""

    def __init__(self, runner):
        super().__init__(runner)
        self.steps += ["keyrow " + row for row in image.cdj_actions.key_table("xdjaz").splitlines()]

    def key(self, name, value):
        self.steps.append("key %d %d" % (image.cdj_actions.KEY_CODES[name], value))

    def tick(self):
        self.steps.append("tick")


@pytest.fixture
def keys(runner):
    return Keys(runner)


def test_each_side_plays_from_its_own_key_and_both_at_once(keys):
    keys.key("X", 1)
    keys.key("DOT", 1)
    keys.read(ERP)
    keys.key("X", 0)
    keys.key("DOT", 0)
    keys.read(ERP)
    (pressed, released), _ = keys.run()
    assert pressed[0x0A] & 0x02 and pressed[0x12] & 0x02
    assert not released[0x0A] & 0x02 and not released[0x12] & 0x02


def test_a_browse_key_turns_the_encoder_on_each_press_and_repeat(keys):
    keys.key("DOWN", 1)
    keys.key("DOWN", 2)
    keys.key("DOWN", 0)
    keys.key("UP", 1)
    keys.read(MIXER)
    (mixer,), _ = keys.run()
    assert int.from_bytes(mixer[0x22:0x24], "little") == 1


def test_a_held_nudge_key_turns_the_platter_until_it_is_let_go(keys):
    keys.read(DECK_L)
    keys.key("S", 1)
    keys.tick()
    keys.read(DECK_L)
    keys.steps.append("key 42 1")  # Left Shift
    keys.tick()
    keys.read(DECK_L)
    keys.key("S", 0)
    keys.read(DECK_L)
    (idle, turning, faster, stopped), _ = keys.run()

    def word(frame, at):
        return int.from_bytes(frame[at:at + 2], "little")

    # The press and one tick, then one tick at twice the speed.
    assert (word(turning, 0x0A) - word(idle, 0x0A)) & 0xFFFF == 144 and turning[0x09] & 0x04
    assert word(turning, 0x0C) == 556
    assert (word(faster, 0x0A) - word(turning, 0x0A)) & 0xFFFF == 144 and word(faster, 0x0C) == 278
    assert word(stopped, 0x0C) == 0xFFFF


@pytest.mark.skipif(os.name == "nt", reason="needs a pty")
def test_the_mixer_panels_controls_go_out_on_its_port_and_its_lamps_come_back(runner):
    """The XDJ-XZ's mixpanel row: a field of the panel row's x unit sets bytes of
    the controls frame the host reads whole, knobs start centred and faders at the top, and a lamp
    frame the host writes is published as the state page the row names."""
    import pty
    import select
    import tty

    master, slave = pty.openpty()
    tty.setraw(slave)
    table = image.standin_table(image.family_dir("imx6-pdj"), ["subucom", "panel_xdjxz", "mixpanel_xdjxz"]).splitlines()
    table = [r.replace("/dev/virtio-ports/cdj.mixpanel", os.ttyname(slave)) for r in table]
    steps = ["row " + r for r in table] + ["open 0", "line xz1 x0x10:0x40:w8", "line xz1 x0x53:0x04:hold"]
    proc = subprocess.Popen([runner], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        proc.stdin.write("\n".join(steps) + "\n")
        proc.stdin.flush()
        got = b""
        for _ in range(100):
            if select.select([master], [], [], 0.1)[0]:
                got += os.read(master, 4096)
            if len(got) >= 92 and got[-92:][0x10] == 0x40 and got[-92:][0x53] == 0x04:
                break
        controls = got[-92:]
        assert len(got) % 92 == 0 and controls[0:36] == bytes([0x80]) * 16 + bytes([0x40]) + bytes([0x80]) * 15 + b"\xff" + bytes([0x80]) * 3
        assert controls[0x53] == 0x04
        # The crossfader (byte 36) starts centred and the four channel faders (37-40) at the
        # top: a closed fader writes zero to the D810 and mutes the deck.
        assert controls[36] == 0x80 and controls[37:41] == bytes([0xFF]) * 4
        # The BEAT FX selectors rest at PING PONG and channel 1; MASTER LEVEL (32) at full.
        assert controls[41:0x53] == bytes(33) + bytes([2, 15]) + bytes(0x53 - 76)
        lamps = bytes(range(96))
        os.write(master, lamps)
        line = proc.stdout.readline()
        assert line == "xzmix state pnl " + lamps[:24].hex() + "\n"
    finally:
        proc.kill()
        proc.wait()
        os.close(master)
        os.close(slave)


def test_the_browse_keys_reach_the_mixer_mcu_that_reads_them_itself(runner):
    """The XDJ-XZ's rows: with its mixer MCU running, the player reads that MCU's
    answer instead of the stand-in's frame, so the keys go to its own inputs."""
    with open(os.path.join(EMU, "linux", "families", "imx6-pdj", "standins.tbl"), encoding="utf-8") as f:
        rows = [line for line in f if line.startswith(("panel_xdjxz ", "mixpanel_xdjxz "))]
    lines = ["row " + " ".join(row.split()) for row in rows]
    lines += ["line xz1 m0x13:0x01:hold", "line xz1 m0x12:0x10:hold", "line xz1 m0x16:3:add16", "line xz1 m0x05:0xff:w8",
              "controls", "line xz1 m0x13:0x01:rel", "line xz1 x0x24:7:w8", "controls"]
    r = subprocess.run([runner], input="\n".join(lines) + "\n", capture_output=True, text=True, check=True, timeout=30)
    held, released = (bytes.fromhex(s) for s in r.stdout.split())
    assert held[41:47] == bytes([3, 0, 0, 0, 0x10, 0x01]) and held[5] == 0x80
    assert released[46] == 0 and released[45] == 0x10 and released[36] == 7
