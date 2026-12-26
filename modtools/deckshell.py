# SPDX-License-Identifier: GPL-2.0-or-later
"""The debug shell in the firmware of a player, over its rear USB-B port, with
only what livemem.py needs: open it, ask the version, read RAM, write one word
of RAM, and send one harmless command.

The shell is a HID device's: a command is one 64 byte report of text ending in
CR and NUL, and the answers come back as text in the player's own reports.
"$CDJ" opens it and is answered with "Welcome". After that a command is its
hex arguments, comma-separated, followed by two capitals:

    ?V                  the firmware's version
    <addr>,<n-1>LR      n words of memory
    <addr>,<word>LW     store a word; "R" when done
    0,0DJ               nothing but "R"

"E.." and a number answers a command it does not take. The protocol was first
described by Thomas Geraghty (github.com/Thomas-Geraghty/pioneer-dj-usb-shell);
the commands here were read again in the firmware's own handlers.

The shell itself stores any word anywhere, so the limits are here. Shell can
send the five lines above and no other: the shell's commands that erase or
write flash, restart the player or start an update have no way out of this
file. A write goes to the player's MAIN image in RAM or nowhere, and there
only to the ranges the caller has opened (allow()).
"""
import collections
import re
import socket
import time

# What a player's firmware.py gives for the memory way.
# usb       vendor and product id of its rear USB-B port
# ram       where MAIN's image may be written, physical (low, high)
# readable  the RAM that may be read, which also holds the task control blocks
# tasks     Anchor of the table of the task control blocks
# ntasks    its length, task 0 included
LiveMemory = collections.namedtuple('LiveMemory', 'usb ram readable tasks ntasks')

REPORT = 64
UNCACHED = 0xA0000000
PHYSICAL = 0x1FFFFFFF
HARMLESS = 'DJ'

LINES = re.compile(r'\$CDJ|\?V|0,0DJ|[0-9a-f]{1,8},[0-9a-f]{1,8}L[RW]')


class ShellError(Exception):
    """The player did not answer, or not as expected; nothing more is sent."""


class Refused(ShellError):
    """An address outside the ranges this program may touch."""


def physical(addr):
    """The physical address behind a cached (0x0.......) or uncached
    (0xA.......) one; every other segment holds registers or is translated."""
    if addr >> 29 not in (0, UNCACHED >> 29) or addr & 3:
        raise Refused('%#x is not a word of RAM' % addr)
    return addr & PHYSICAL


class Relay:
    """An emulated player started with CDJ_USBF_HOST=<port>: its USB-B port is
    relayed as datagrams, byte 0 the endpoint and, from the player, eight bytes
    of its time before the report (scripts/net/usb_hid_port.py)."""
    patience = 20.0

    def __init__(self, port):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(('127.0.0.1', port))
        self.peer = None
        self.ep_in = self.ep_out = 0
        until = time.monotonic() + self.patience
        while not self.ep_out:
            if time.monotonic() > until:
                raise ShellError('no emulated player on UDP port %d (start it with CDJ_USBF_HOST=%d)' % (port, port))
            self.read(1.0)

    def read(self, timeout):
        self.sock.settimeout(timeout)
        try:
            data, self.peer = self.sock.recvfrom(65535)
        except socket.timeout:
            return b''
        if data[0] == 0:
            line = dict(f.split('=', 1) for f in data[1:].decode('ascii', 'replace').split() if '=' in f)
            if 'hid_out' in line:
                self.ep_in, self.ep_out = int(line['hid_in'], 16), int(line['hid_out'], 16)
            return b''
        return data[9:] if data[0] == self.ep_in else b''

    def write(self, report):
        self.sock.sendto(bytes([self.ep_out]) + report, self.peer)

    def close(self):
        self.sock.close()


class Hid:
    """A real player on a USB cable, through the hidapi package."""
    patience = 3.0

    def __init__(self, vendor, product):
        try:
            import hid
        except ImportError:
            raise ShellError('this needs the hidapi package: python -m pip install hidapi')
        found = hid.enumerate(vendor, product)
        paths = {d['path'] for d in found}
        if not paths:
            raise ShellError('no player on USB (%04x:%04x): connect its rear USB-B port to this computer'
                             % (vendor, product))
        if len(paths) > 1:
            raise ShellError('more than one player on USB: leave only the one to change connected')
        self.dev = hid.device()
        try:
            self.dev.open_path(paths.pop())
        except OSError as e:
            raise ShellError('the player is in use by another program (%s): close rekordbox, Serato and the like' % e)

    def read(self, timeout):
        return bytes(self.dev.read(REPORT, max(1, int(timeout * 1000))))

    def write(self, report):
        # hidapi wants the report number first; the player's reports have none, which is 0
        if self.dev.write(b'\0' + report) < 0:
            raise ShellError('the player does not take reports any more')

    def close(self):
        self.dev.close()


class Shell:
    """The shell on a port (Relay or Hid). `ram` is the range of the MAIN image
    in RAM and `readable` the RAM it may look at, both (low, high) physical."""

    def __init__(self, port, ram, readable):
        self.port, self.ram, self.readable = port, ram, readable
        self.windows = []

    def allow(self, lo, hi):
        """Open lo..hi for writing: part of the MAIN image, or refused."""
        lo, hi = physical(lo), physical(hi)
        if not self.ram[0] <= lo < hi <= self.ram[1]:
            raise Refused('%#x-%#x is outside MAIN in RAM (%#x-%#x)' % ((lo, hi) + self.ram))
        self.windows.append((lo, hi))

    def open(self):
        text = self.ask('$CDJ', lambda t: 'Welcome' in t or 'E04' in t, errors=False)
        if 'E04' in text:
            text = ''       # it was open already and took the greeting for a command
        return text

    def version(self):
        text = self.ask('?V', lambda t: re.search(r'\d\.\d\d\s', t))
        return re.search(r'\d+\.\d\d', text).group()

    def read(self, addr, count):
        """`count` words from `addr`."""
        words = []
        while len(words) < count:
            n = min(count - len(words), 16)
            at = addr + 4 * len(words)
            lo = physical(at)
            if not self.readable[0] <= lo <= lo + 4 * n <= self.readable[1]:
                raise Refused('%#x is outside RAM' % at)
            text = self.ask('%x,%xLR' % (at, n - 1),
                            lambda t: len(re.findall(r'\b[0-9a-f]{8}\b', t)) >= n and t.endswith('\n'))
            words += [int(w, 16) for w in re.findall(r'\b[0-9a-f]{8}\b', text)[:n]]
        return words

    def write(self, addr, word):
        """Store one word. The address must be in a range allow() opened."""
        at = physical(addr)
        if not any(lo <= at and at + 4 <= hi for lo, hi in self.windows):
            raise Refused('%#x is not a place this program was given to write' % addr)
        self.ask('%x,%xLW' % (addr, word), answered)

    def harmless(self):
        """The command that only answers, whose handler livemem.py borrows."""
        self.ask('0,0' + HARMLESS, answered)

    def ask(self, line, done, errors=True):
        """Send one line and return the text up to where done(text) holds."""
        if not LINES.fullmatch(line):
            raise Refused('%r is not a command this program sends' % line)
        while self.port.read(0.001):
            pass
        self.port.write((line.encode() + b'\r').ljust(REPORT, b'\0'))
        text, until = '', time.monotonic() + self.port.patience
        while not done(text):
            left = until - time.monotonic()
            if left <= 0:
                raise ShellError('no answer to %s%s' % (line, ' (only %r)' % text if text else ''))
            text += self.port.read(left).replace(b'\0', b'').decode('ascii', 'replace')
            failed = re.search(r'\bE\d\d\b', text)
            if failed and errors:
                raise ShellError('the player answers %s to %s' % (failed.group(), line))
        return text

    def close(self):
        self.port.close()


def answered(text):
    return re.search(r'(^|\n)R\r?\n', text) is not None
