# SPDX-License-Identifier: GPL-2.0-or-later
"""The line to an older player's panel: UDP datagrams to and from the MAIN emulator.

Those players have a relay only when a controller plays them too. Their MAIN emulator binds CDJ_PANEL_KEYSOCK and
takes the same `<off>:<val>:<dur_ms>:<op>` datagrams the host keyboard sends
(hw/dj/common/cdj_panelkeys.h), and sends MAIN's own frame to the panel MCU
as `pnl <hex>` to CDJ_PANEL_STATESOCK (common/cdj_pnl_stateout.c). That frame
carries the panel's lamps, which the face lights from the bits measured for
each key. A board whose MAIN sends the panel more than one status page sends
page N as `pnl<N> <hex>`. The interface is RelayLink's, so a deck view sends
through either.
"""

import socket
import threading
import time

from app.relay_link import leds

# MAIN repeats an unchanged frame every second; with none for this long the
# deck is gone and every lamp goes dark.
STALE_S = 3.0


def panel_page(kind):
    """The status page a state message carries: `pnl` is page 1, `pnl<N>` page N."""
    if kind == "pnl":
        return 1
    if kind.startswith("pnl") and kind[3:].isdigit():
        return int(kind[3:])
    return None


class PanelLink:
    def __init__(self, port, state_port=0):
        self.addr = ("127.0.0.1", port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.status = f"panel: UDP {port}"
        self.pages = {}                 # status page -> (frame, when it came)
        self.closed = False
        self.state = None
        if state_port:
            self.state = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.state.bind(("127.0.0.1", state_port))
            self.state.settimeout(0.5)
            self.status += f", lamps on UDP {state_port}"
        self.thread = threading.Thread(target=self._listen, name="panel-state", daemon=True)

    def start(self):
        if self.state:
            self.thread.start()

    def close(self):
        self.closed = True
        self.sock.close()
        if self.state:
            self.state.close()

    def trouble(self):
        """Why no lamps come, in a few words: a panel port cannot tell."""
        return None

    def send(self, tag, datagram):
        try:
            self.sock.sendto(datagram.encode(), self.addr)
            return True
        except OSError:
            return False

    def latest_frame(self, now, page=1):
        """MAIN's last report, while the deck is still publishing."""
        frame, seen = self.pages.get(page, (None, float("-inf")))
        return frame if now - seen <= STALE_S else None

    def lit(self, off, mask, page=1):
        """True while MAIN's latest panel frame sets any bit of `mask` in byte `off`
        and, for a wider mask, those after it."""
        frame = self.latest_frame(time.monotonic(), page)
        return bool(frame and leds.holds(frame, off, mask))

    def _listen(self):
        while not self.closed:
            try:
                msg = self.state.recv(256)
            except socket.timeout:
                continue
            except OSError:
                return
            self._take(msg)

    def _take(self, msg):
        kind, _, payload = msg.decode("ascii", "replace").partition(" ")
        page = panel_page(kind)
        if page is None:
            return
        try:
            self.pages[page] = bytes.fromhex(payload.strip()), time.monotonic()
        except ValueError:
            pass
