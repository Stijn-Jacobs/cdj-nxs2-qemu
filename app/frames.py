# SPDX-License-Identifier: GPL-2.0-or-later
"""Where the deck's screen comes from, and how the window gets it.

Two sources, one interface (FrameSource):

  * FrameFile reads the frame file the display board writes when
    CDJ_GUI_FRAME_FILE is set (hw/dj/boards/nxs2/sh7269_lcd.c): every frame the firmware
    scans out, as soon as it changes, at up to 120 a second;
  * the VNC client (rfb.py), which works with any build but is held to 33
    updates a second by QEMU's VNC server.

Screen puts them together: frames from the file while it is live, from VNC
otherwise, and the touch screen and the keyboard always over VNC.

A source scales each new frame to the window's size in its own thread, so
the UI thread only pastes.
"""

import logging
import struct
import threading
import time
from array import array

from PIL import Image

log = logging.getLogger("screen")


class FrameStats:
    """Screen updates per second, over a sliding window."""

    WINDOW_S = 2.0

    def __init__(self):
        self.stamps = []
        self.lock = threading.Lock()

    def add(self, now):
        with self.lock:
            self.stamps.append(now)
            cut = now - self.WINDOW_S
            while self.stamps and self.stamps[0] < cut:
                self.stamps.pop(0)

    def rate(self, now):
        with self.lock:
            return sum(1 for t in self.stamps if t >= now - self.WINDOW_S) / self.WINDOW_S

    def last(self):
        with self.lock:
            return self.stamps[-1] if self.stamps else float("-inf")


class FrameSource:
    """The latest screen, whole and scaled to the window, and whether it moved."""

    def __init__(self):
        self.lock = threading.Lock()
        self.frame = None           # PIL RGB image, the whole screen
        self.sizes = {}             # view name -> the size it shows the screen at
        self.views = {}             # view name -> frame scaled to that size
        self.across = {}            # size -> (the frame it was made of, that scaled to its width only)
        self.dirty = False
        self.updates = FrameStats()

    def set_views(self, sizes):
        """The sizes the window shows this screen at, by view name."""
        with self.lock:
            self.sizes = {k: tuple(v) for k, v in sizes.items()}
            self.views, self.across = {}, {}
            self.dirty = self.frame is not None

    def take_frame(self):
        """{view name: scaled screen} when it changed since the last call,
        else None."""
        with self.lock:
            if not self.dirty or self.frame is None:
                return None
            self.dirty = False
            if set(self.views) != set(self.sizes):
                self.views = self._scaled()
            return self.views

    def _scaled(self, rows=None):
        out, by_size = {}, {}
        for name, size in self.sizes.items():
            if size not in by_size:
                by_size[size] = self._resize(size, rows)
            out[name] = by_size[size]
        return out

    def _resize(self, size, rows):
        w, h = self.frame.size
        if size == (w, h):
            return self.frame.copy()
        if size[0] % w == 0 and size[1] % h == 0:
            return self.frame.resize(size, Image.NEAREST)   # whole pixels stay sharp
        if size[0] > w and size[1] > h:
            # Enlarging by a fraction: whole pixels up to the next whole multiple,
            # then down to size, so edges blur by at most a pixel instead of
            # smearing across two.
            k = max(-(-size[0] // w), -(-size[1] // h))
            return self.frame.resize((w * k, h * k), Image.NEAREST).resize(size, Image.BILINEAR)
        # Pillow scales across and then down. A row's first step depends on that
        # row alone, so it is done again only for the rows that changed; the
        # result is the same picture as in one go.
        made_of, across = self.across.get(size, (None, None))
        if rows is None or made_of is not self.frame:
            rows, across = [(0, h)], Image.new("RGB", (size[0], h))
            self.across[size] = self.frame, across
        for top, bottom in rows:
            part = self.frame.crop((0, top, w, bottom))
            across.paste(part.resize((size[0], bottom - top), Image.BILINEAR), (0, top))
        return across.resize(size, Image.BILINEAR)

    def _publish(self, rows=None):
        """Call with the lock held after self.frame changed: in `rows`, a list
        of (top, bottom), or anywhere."""
        self.views = self._scaled(rows)
        self.dirty = True
        self.updates.add(time.monotonic())


def changed_rows(old, new, row_bytes, step=8):
    """[(top, bottom)] of the rows in which two pictures differ, in steps of `step`."""
    out, size = [], step * row_bytes
    for at in range(0, len(new), size):
        if old[at:at + size] != new[at:at + size]:
            top, bottom = at // row_bytes, min(at + size, len(new)) // row_bytes
            if out and out[-1][1] == top:
                top = out.pop()[0]
            out.append((top, bottom))
    return out


def joined(rows):
    """`rows` in order, with those that touch or overlap made one."""
    out = []
    for top, bottom in sorted(rows):
        if out and top <= out[-1][1]:
            top, bottom = out[-1][0], max(bottom, out.pop()[1])
        out.append((top, bottom))
    return [r for r in out if r[1] > r[0]]


class FrameFile(FrameSource):
    """The display board's frame file (layout in sh7269_lcd.c, gui_frame_*)."""

    MAGIC = b"CDJLCD1\0"
    HDR = 32
    POLL_S = 0.002
    RETRY_S = 0.5

    def __init__(self, path):
        super().__init__()
        self.path = path
        self.seq = None
        self.raw = None             # the last frame as the board wrote it: big-endian RGB565
        self.following = False
        self.closed = False
        self.status = f"frames: waiting for {path}"
        self.thread = threading.Thread(target=self._run, name="frames", daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.closed = True

    def live(self, now):
        """True while the file is being followed. A still screen (a paused
        deck) writes nothing new, and must not count as the file gone."""
        return self.following

    def _run(self):
        while not self.closed:
            try:
                with open(self.path, "rb", buffering=0) as f:
                    self._follow(f)
            except (OSError, ValueError, struct.error) as e:
                if self.following or self.status != f"frames: {self.path} ({e})":
                    log.info("frame file %s: %s", self.path, e)
                self.following = False
                self.status = f"frames: {self.path} ({e})"
            time.sleep(self.RETRY_S)

    def _follow(self, f):
        hdr = f.read(self.HDR)
        if len(hdr) < self.HDR or hdr[:8] != self.MAGIC:
            raise ValueError("not a frame file yet")
        w, h, fmt = struct.unpack_from("<HHI", hdr, 12)
        if fmt != 1:
            raise ValueError(f"unknown pixel format {fmt}")
        size = w * h * 2
        total = self.HDR + size + 4
        self.status = f"frames: {self.path}"
        idle_since = time.monotonic()
        while not self.closed:
            f.seek(8)
            (done,) = struct.unpack("<I", f.read(4))
            if done == self.seq or done == 0:
                # A new QEMU truncates and restarts the file: reopen after a
                # long silence, in case this handle is on the old one.
                if time.monotonic() - idle_since > 5:
                    return
                time.sleep(self.POLL_S)
                continue
            f.seek(0)
            data = f.read(total)
            if len(data) < total:
                time.sleep(self.POLL_S)
                continue
            (done,) = struct.unpack_from("<I", data, 8)
            (started,) = struct.unpack_from("<I", data, total - 4)
            if done != started:
                continue            # a frame was being written: read again
            raw, row = data[self.HDR:self.HDR + size], w * 2
            rows = [(0, h)]
            if self.raw and self.frame.size == (w, h):
                rows = changed_rows(self.raw, raw, row)
            parts = []
            for top, bottom in rows:
                px = array("H")
                px.frombytes(raw[top * row:bottom * row])
                px.byteswap()       # big-endian RGB565 to the host's order
                parts.append(Image.frombuffer("RGB", (w, bottom - top), px.tobytes(), "raw", "BGR;16", 0, 1))
            with self.lock:
                if self.frame is None or self.frame.size != (w, h):
                    self.frame = Image.new("RGB", (w, h))
                for (top, _), part in zip(rows, parts):
                    self.frame.paste(part, (0, top))
                self.raw = raw
                self.seq = done
                self._publish(rows)
            if not self.following:
                log.info("frame file %s: live, %dx%d", self.path, w, h)
            self.following = True
            idle_since = time.monotonic()


class Screen:
    """One deck's screen: frames from the file when it is live, else VNC;
    touch and keys over VNC."""

    def __init__(self, rfb, frame_file=None):
        self.rfb = rfb
        self.file = frame_file

    def start(self):
        self.rfb.start()
        if self.file:
            self.file.start()

    def close(self):
        self.rfb.close()
        if self.file:
            self.file.close()

    def source(self):
        if self.file and self.file.live(time.monotonic()):
            return self.file
        return self.rfb

    @property
    def connected(self):
        return self.rfb.connected or (self.file is not None
                                      and self.file.live(time.monotonic()))

    @property
    def status(self):
        return self.rfb.status

    # The first boot's own steps can hold the display board back a while;
    # past this, a missing screen is worth saying why.
    NO_SCREEN_S = 45

    def trouble(self, now):
        """Why there is still no screen, in a few words, once it has been
        missing for NO_SCREEN_S; else None."""
        if self.connected or now - self.rfb.down_since < self.NO_SCREEN_S:
            return None
        if self.rfb.port_file and self.rfb.current_port() is None:
            return "the display board never came up"
        return f"{self.rfb.error or 'no answer'} on port {self.rfb.addr[1]}"

    @property
    def updates(self):
        return self.source().updates

    def via(self):
        return "frame file" if self.source() is self.file else "VNC"

    def set_views(self, sizes):
        self.rfb.set_views(sizes)
        if self.file:
            self.file.set_views(sizes)

    def take_frame(self):
        src = self.source()
        # The idle source's pending frame is stale by the time it is shown.
        other = self.file if src is self.rfb else self.rfb
        if other is not None:
            with other.lock:
                other.dirty = False
        self.rfb.want_frames = src is self.rfb
        return src.take_frame()

    def invalidate(self):
        src = self.source()
        with src.lock:
            src.dirty = src.frame is not None

    def pointer(self, x, y, down):
        self.rfb.pointer(x, y, down)

    def key(self, keysym, down):
        self.rfb.key(keysym, down)
