# SPDX-License-Identifier: GPL-2.0-or-later
"""The microcontrollers a player's MODEL_MCU rows can name. A row is

    <virtio-serial port> <file in the decrypted image> <chip> <link> [marks]

where <chip> is a name in CHIPS, which says how that chip runs in QEMU: the
machine and its options, how the firmware image is given, how a pin is
written and how to tell that a QEMU has the machine. A deck whose MCUs use
chips listed here needs only its profile's rows; a new chip is one entry.

The marks, space separated:

  deck=<n>          the MCU belongs to deck n: the stand-in's link of that deck
  screen            its LCD is shown on VNC in the virtual deck app (needs deck=)
  display           it only draws its deck's display and has no controls
  high=<pin>        a pin the board ties high at reset (a strap), more than once
  icount=<shift>    its time passes by the instructions it runs, 2^shift ns each
  pace=<us>         with icount=: it is kept level with real time in steps of
                    this many microseconds. The host then wakes once a step for
                    all the timer interrupts due in it, where firmware with a
                    fast scan interrupt would wake it for each; a key takes up
                    to a step longer
  dsp=<link>:<pin>[+<link>:<pin>]
                    a mixer MCU that runs with a DSP program in c6747run, on
                    the link kinds (spi, ais, hpi) and the MCU pin each is on
  ready=<pin> panel=<pin> request=<pin> push=<pin> matrix=<keys> faders=serial<n>
  panelm=<port> pcmin=<lanes> pcmout=<lanes> dsphigh=<pins>
                    the rest of that mixer's wiring (mixer_dsp.py)
  dsprom=<pin>      the SPI that mixer's firmware boots its DSP over: the machine
                    answers there as the DSP's boot ROM. Firmware that stops
                    without the answers needs it, and with it the MCU also runs
                    with no DSP program behind it
  start=<pin>:<pin> the MCU's ready pin and the pin on which the player's SPI
                    raises an edge for each frame, of firmware that sets its
                    transfer going on that edge
"""
import re
import subprocess
from collections import namedtuple

# `qemu` is "" for a chip that runs in the player's own QEMU, else (program,
# the knob naming its build tree, that tree's default folder, the build.sh
# phase that makes it) of the QEMU that has its machine. `unavailable` is why a
# chip cannot run yet, or "".
Chip = namedtuple("Chip", "name machine options image_option probe pins qemu unavailable")

# Pins are written as the machine's chardev ids: what a row's marks and link
# must match to be a pin of the chip, by kind of pin.
_IMXRT_PINS = {"spi": r"lpspi\d", "gpio": r"gpio\d\.\d+", "serial": r"serial\d+",
               "matrix": r"\d+(\.\d+)+", "adc": r"adc\d\.\d+", "enc": r"enc\d", "dsprom": r"lpspi[1-4]",
               "start": r"gpio\d\.\d+:gpio\d\.\d+"}

# adc.<n> is the A/D converter's channel n (PH<n>), whose data register the
# pin sets, and mtu2.<n> the count of the multi-function timer's channel n
# (a quadrature encoder's phase counting).
_SH7269_PINS = {"spi": r"scif\d", "gpio": r"p[a-hj]\d{1,2}", "serial": r"scif\d",
                "ais": "aisboot", "hpi": "hpi", "adc": r"adc\.[0-7]", "mtu2": r"mtu2\.[0-4]"}

CHIPS = {chip.name: chip for chip in (
    # i.MX RT1050 and RT1060: the same machine in QEMU, the part chosen by an option.
    Chip("imxrt1050", "imxrt10xx", ("part=1050",), "-kernel", "imxrt10xx", _IMXRT_PINS, "", ""),
    Chip("imxrt1060", "imxrt10xx", ("part=1060",), "-kernel", "imxrt10xx", _IMXRT_PINS, "", ""),
    # The SH-2A of the XDJ-XZ's mixer MCU: a machine of the big-endian SH
    # build, not of the player's QEMU. -kernel is its serial flash image. Its
    # pins are chardev ids of that machine: SCIF ports carrying a link, the
    # D810's boot wire (aisboot) and host port (hpi), port pins
    # (p<port><bit>), converter channels and the timer's encoder.
    Chip("sh7269", "sh7269mixer", (), "-kernel", "sh7269mixer", _SH7269_PINS,
         ("qemu-system-sh4eb", "QEMU_EB_BUILD", "qemu-build-eb", "display"), ""),
)}

# The marks that take a value, and those that stand alone.
VALUED = ("deck", "high", "icount", "pace", "dsp", "ready", "panel", "request", "push", "matrix", "faders",
          "panelm", "pcmin", "pcmout", "dsphigh", "dsprom", "start")
FLAGS = ("screen", "display")

Row = namedtuple("Row", "name image chip link deck screen display straps icount marks")


class ChipError(ValueError):
    pass


# The DSPs a player's own board boots over an AIS link (MODEL_DSPS), each a
# c6747run of its own. A row is `<name> <image> <chip> <marks>`, the chip a
# name in DSP_CHIPS, the marks ais=<id> (the board's chardev for the DSP's
# boot wire, as the machine names it; required), hpi=<id> (the one for its
# host port), spiwords=<n> (the words in a frame the board's SPI master
# clocks), osc=<Hz> (its oscillator) and fs=<Hz> (its audio frame rate), the
# last three as c6747run's options of those names.
DSP_CHIPS = ("c6747",)
DSP_NUMBERS = ("spiwords", "osc", "fs")
DSP_MARKS = ("ais", "hpi") + DSP_NUMBERS

DspRow = namedtuple("DspRow", ("name", "image", "chip") + DSP_MARKS)


def parse_dsp_rows(text, where="MODEL_DSPS"):
    """The DspRows MODEL_DSPS says; ChipError for a row that cannot run."""
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        words = line.split()
        if len(words) < 3:
            raise ChipError("%s: '%s' needs <name> <image> <chip>" % (where, line.strip()))
        name, image, chip, *marks = words
        if chip not in DSP_CHIPS:
            raise ChipError("%s row %s: no DSP chip '%s'; known: %s" % (where, name, chip, ", ".join(DSP_CHIPS)))
        values = {}
        for item in marks:
            key, eq, value = item.partition("=")
            if key not in DSP_MARKS or not eq or not value or key in values:
                raise ChipError("%s row %s: bad mark '%s'; known: %s" % (where, name, item, " ".join(k + "=" for k in DSP_MARKS)))
            values[key] = value
        if "ais" not in values:
            raise ChipError("%s row %s: needs ais=<chardev id>" % (where, name))
        for key in DSP_NUMBERS:
            if not values.get(key, "0").isdigit():
                raise ChipError("%s row %s: %s= wants a number" % (where, name, key))
        rows.append(DspRow(name, image, chip, *(values.get(key, "") for key in DSP_MARKS)))
    return tuple(rows)


def pin_ok(chip, kind, pin):
    """Whether `pin` is written as a pin of that kind on `chip`."""
    pattern = chip.pins.get(kind)
    return bool(pattern) and re.fullmatch(pattern, pin) is not None


def _pin(row, chip, kind, pin, what):
    if not pin_ok(chip, kind, pin):
        raise ChipError("%s: %s '%s' is not a %s pin of the %s (one of: %s)"
                        % (row, what, pin, kind, chip.name, ", ".join(sorted(chip.pins)) or "none"))
    return pin


def parse_row(line, where="MODEL_MCU"):
    """The Row a MODEL_MCU line says; ChipError, naming the row and what is
    wrong with it, for one that cannot run."""
    words = line.split()
    if len(words) < 4:
        raise ChipError("%s: '%s' needs <port> <image> <chip> <link>" % (where, line.strip()))
    name, image, chip_name, link, *marks = words
    row = "%s row %s" % (where, name)
    chip = CHIPS.get(chip_name)
    if chip is None:
        raise ChipError("%s: no chip '%s'; known chips: %s" % (row, chip_name, ", ".join(CHIPS)))
    _pin(row, chip, "spi", link, "link")
    flags, straps, values = set(), [], {}
    for mark in marks:
        key, eq, value = mark.partition("=")
        if key in FLAGS and not eq:
            flags.add(key)
        elif key in VALUED and eq and value:
            if key == "high":
                straps.append(_pin(row, chip, "gpio", value, "strap"))
            elif key in values:
                raise ChipError("%s: mark '%s' twice" % (row, key))
            else:
                values[key] = value
        else:
            raise ChipError("%s: unknown mark '%s'; known: %s" % (
                row, mark, " ".join(FLAGS + tuple(k + "=" for k in VALUED))))
    for key in ("deck", "icount", "pace"):
        if key in values and not values[key].isdigit():
            raise ChipError("%s: %s= wants a number, not '%s'" % (row, key, values[key]))
    for key in ("dsprom", "start"):
        if key in values:
            _pin(row, chip, key, values[key], key)
    if "pace" in values and "icount" not in values:
        raise ChipError("%s: pace= needs icount=" % row)
    if "screen" in flags and "deck" not in values:
        raise ChipError("%s: a screen needs deck=<n>, the deck whose display it is" % row)
    deck = int(values.pop("deck")) if "deck" in values else None
    icount = values.pop("icount", "")
    return Row(name, image, chip, link, deck, "screen" in flags, "display" in flags, tuple(straps), icount,
               tuple(values.items()))


def parse_rows(text, where="MODEL_MCU"):
    return tuple(parse_row(line, where) for line in text.splitlines() if line.strip())


def mark(row, key, default=""):
    """The value of a mark of the row that the chain's code reads."""
    return dict(row.marks).get(key, default)


def has_machine(chip, qemu, env=None):
    """Whether that QEMU was built with the chip's machine."""
    try:
        machines = subprocess.run([qemu, "-M", "help"], capture_output=True, text=True, env=env).stdout
    except OSError:
        return False
    return chip.probe in machines


def machine_option(row):
    """The -M value that starts the row's chip, with its pins tied high, its
    DSP's boot ROM and its link's start line where it has them."""
    rom, start = mark(row, "dsprom"), mark(row, "start")
    if rom and mark(row, "ready"):
        rom += ":" + mark(row, "ready")
    return ",".join((row.chip.machine,) + row.chip.options + tuple("high=" + pin for pin in row.straps)
                    + (("dsprom=" + rom,) if rom else ())
                    + (("start=%s:%s" % (row.link, start),) if start else ()))
