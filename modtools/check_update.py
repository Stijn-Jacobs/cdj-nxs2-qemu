# SPDX-License-Identifier: GPL-2.0-or-later
"""validate.py's checks of the update file itself: that everything no mod
targets is the stock file's, and that every section and the images packed in
it hold together, field by field, with the report they go into.
"""
import hashlib
import os
import struct

import gui_decode
import modelfw
from firmware.formats import crc, packed, srec, upd

EMERGENCY_OFF = 0x10000


class Report:
    def __init__(self):
        self.lines = []
        self.not_checked = []

    def ok(self, text):
        self.lines.append(('PASS', text))

    def fail(self, text):
        self.lines.append(('FAIL', text))

    def note(self, text):
        self.lines.append(('NOTE', text))

    def unproven(self, text):
        self.lines.append(('OPEN', text))

    @property
    def failed(self):
        return any(state == 'FAIL' for state, _ in self.lines)

    @property
    def open(self):
        return any(state == 'OPEN' for state, _ in self.lines)

    @property
    def exit_code(self):
        return 1 if self.failed else 2 if self.open else 0

    def text(self):
        out = ['%-4s %s' % line for line in self.lines]
        out.append(('all checks passed', 'FAILED',
                    'NOT SHOWN SAFE: nothing failed, but some of it could not be checked')[self.exit_code])
        out.append('NOT CHECKED:')
        out += ['  - %s' % item for item in self.not_checked]
        return '\n'.join(out)


def sha(data):
    return hashlib.sha256(data).hexdigest()[:16]


def check_untouched(stock, out, fw, targets, rep):
    """Everything outside the packed application, section by section."""
    if len(stock.sections) != len(out.sections):
        rep.fail('section count %d -> %d' % (len(stock.sections), len(out.sections)))
        return
    rep.ok('section table: %d sections, %s bytes of header' % (len(out.sections), out.header))
    allowed = {fw.sections[t] - 1 for t in fw.sections if targets is None or t in targets}
    container = modelfw.container(fw)
    span = container.LABEL if container else slice(0, upd.LABEL_SIZE)
    for i, (a, b) in enumerate(zip(stock.sections, out.sections)):
        label = section_label(a, fw)
        if a[span] != b[span]:
            if fw.update_raise and i in allowed and b[span] == upd.raise_label(a, fw.update_raise)[span]:
                rep.ok('section %d (%s): label raised to %s, no other byte of it changed'
                       % (i + 1, label, upd.label(b)))
            else:
                rep.fail('section %d (%s): label changed' % (i + 1, label))
        if i not in allowed:
            if a == b:
                rep.ok('section %d (%s): identical, sha256 %s' % (i + 1, label, sha(a)))
            else:
                rep.fail('section %d (%s): changed, but no mod targets it' % (i + 1, label))
    if stock.trailer == out.trailer:
        rep.ok('%d bytes after the last section identical' % len(out.trailer))
    else:
        rep.fail('bytes after the last section differ (%d -> %d)' % (len(stock.trailer), len(out.trailer)))


def check_srec_section(i, stock_sec, out_sec, fw, model, rep):
    name = 'section %d (%s)' % (i + 1, upd.label(out_sec))
    s, o = (srec.Section(stock_sec) if stock_sec else None), srec.Section(out_sec)
    off = fw.main_off
    if s and s.errors:
        rep.fail('%s: the stock section does not parse (%s)' % (name, s.errors[0]))
        return None
    if o.errors:
        rep.fail('%s: %s' % (name, o.errors[0]))
        return None
    if s and not s.crc_ok:
        rep.fail('%s: the stock CRC-16 trailer does not verify, so the input is damaged or edited by hand' % name)
    if o.crc_ok:
        rep.ok('%s: CRC-16 trailer and %d S-record checksums verify' % (name, len(o.lines)))
    else:
        rep.fail('%s: CRC-16 trailer does not verify' % name)
    if out_sec[upd.LABEL_SIZE - 1:upd.LABEL_SIZE] != b'0':
        rep.fail('%s: label byte 31 is not 0, so the updater would write the boot loader too' % name)

    if s:
        if s.in_front(off) == o.in_front(off):
            rep.ok('%s: header, boot loader, emergency updater and terminator records identical (%d lines)'
                   % (name, len(o.in_front(off))))
        else:
            rep.fail('%s: records in front of the packed application differ from the stock file' % name)
        if s.prefix(off) == o.prefix(off):
            rep.ok('%s: bytes 0-%#x (boot loader at 0, emergency updater at %#x) identical'
                   % (name, off, EMERGENCY_OFF))
        else:
            rep.fail('%s: bytes below %#x differ' % (name, off))

    for label, sec in (('stock', s), ('output', o)):
        if sec is None:
            continue
        flat = sec.prefix(off)
        got = packed.fields(flat, EMERGENCY_OFF)
        if got is None:
            continue
        length, stored, computed = got
        if stored == computed:
            if label == 'output':
                rep.ok('%s: emergency image sum %#06x over %d bytes verifies' % (name, stored, length))
        elif label == 'output':
            rep.fail('%s: emergency image stored sum %#06x, computed %#06x' % (name, stored, computed))

    s_run = s.run(off)[0] if s else None
    o_run, o_err = o.run(off)
    if o_err or not o_run:
        rep.fail('%s: %s' % (name, o_err[0] if o_err else 'no packed application at %#x' % off))
        return None
    if min(a for a, _, _ in o.data if a >= off) != off:
        rep.fail('%s: packed application does not start at %#x' % (name, off))
    got = packed.fields(o_run)
    if got is None:
        rep.fail('%s: the packed length word runs past the records' % name)
        return None
    length, stored, computed = got
    if stored != computed:
        rep.fail('%s: packed MAIN stored sum %#06x, computed %#06x' % (name, stored, computed))
    else:
        rep.ok('%s: packed MAIN sum %#06x over %d bytes verifies' % (name, stored, length))
    tail = len(o_run) - (6 + length)
    if not 0 <= tail < 32 or o_run[6 + length:] != b'\xff' * tail:
        rep.fail('%s: %d bytes after the stored sum are not record padding' % (name, tail))
    end = off + len(o_run)
    window_end = modelfw.update_window_end(model)
    what = 'the update window'
    if window_end is None and s_run is not None:
        window_end = off + len(s_run)
        what = 'the stock packed application, since no update window is known for this player'
    if window_end is None:
        rep.unproven('%s: packed application ends at %#x, and no update window is known for this player' % (name, end))
    elif end > window_end:
        rep.fail('%s: packed application ends at %#x, past %s (%#x)' % (name, end, what, window_end))
    else:
        rep.ok('%s: packed application ends at %#x, inside %s (%#x)' % (name, end, what, window_end))
    return (packed.unpack(o_run)[1],
            packed.unpack(s_run)[1] if s_run else None)


def check_blob_section(i, stock_sec, out_sec, rep):
    name = 'section %d (%s)' % (i + 1, upd.label(out_sec))
    if upd.kind(out_sec) != 'blob':
        rep.fail('%s: length word does not match the section size' % name)
        return None
    if crc.crc16_xmodem(out_sec[:-2]) == struct.unpack('>H', out_sec[-2:])[0]:
        rep.ok('%s: CRC-16 trailer verifies' % name)
    else:
        rep.fail('%s: CRC-16 trailer does not verify' % name)
    if stock_sec is None:
        return None
    if upd.kind(stock_sec) != 'blob':
        rep.fail('%s: the stock section is not a length + stream + CRC blob' % name)
        return None
    if crc.crc16_xmodem(stock_sec[:-2]) != struct.unpack('>H', stock_sec[-2:])[0]:
        rep.fail('%s: the stock CRC-16 trailer does not verify, so the input is damaged or edited by hand' % name)
        return None
    return gui_decode.decode(out_sec)[3], gui_decode.decode(stock_sec)[3]


def section_label(section, fw):
    if fw.linux:        # encrypted, so it has no label to read
        return fw.linux[0].title
    container = modelfw.container(fw)
    return container.label(section) if container else upd.label(section)


def decode_pair(stock, out, fw, model, targets, rep):
    """{target: (stock image, output image)} for every changed target section,
    after the structure checks on it."""
    images = {}
    for target, number in fw.sections.items():
        i = number - 1
        if (targets is not None and target not in targets) or i >= len(out.sections):
            continue
        container = modelfw.container(fw)
        if container:
            pair = container.check_section(i, stock.sections[i], out.sections[i],
                                           modelfw.update_window_end(model), rep)
        else:
            kind = upd.kind(out.sections[i])
            if kind == 'srec':
                pair = check_srec_section(i, stock.sections[i], out.sections[i], fw, model, rep)
            elif kind == 'blob':
                pair = check_blob_section(i, stock.sections[i], out.sections[i], rep)
            elif stock.sections[i] != out.sections[i]:
                rep.fail('section %d changed but is neither S-records nor a length + stream blob' % number)
                continue
            else:
                continue
        if pair is None:
            continue
        out_img, stock_img = pair
        if stock.sections[i] == out.sections[i]:
            continue
        if len(out_img) != len(stock_img):
            rep.fail('%s image is %d bytes, the stock one %d' % (target, len(out_img), len(stock_img)))
        else:
            rep.ok('%s image decodes to the stock size, %d bytes' % (target, len(out_img)))
            images[target] = (stock_img, out_img)
    return images


def check_other_files(directory, model, rep):
    """The files of a one-file-per-section update that sit next to the MAIN
    file: GUI, DRIV and PANL are never patched, so each must be the shipped
    file or, failing that, still hold together (S-record sections with their
    CRC-16). Returns [(name, path)] of the ones found, to be carried along."""
    found = []
    for name, digest in modelfw.other_files(model):
        path = os.path.join(directory, name)
        if not os.path.exists(path):
            rep.fail('%s is missing next to the MAIN file' % name)
            continue
        with open(path, 'rb') as f:
            data = f.read()
        found.append((name, path))
        if hashlib.sha256(data).hexdigest() == digest:
            rep.ok('%s: the shipped file, sha256 %s' % (name, digest[:12]))
        elif upd.kind(data) == 'srec' and srec.Section(data).crc_ok:
            rep.note('%s: not the shipped file, but its CRC-16 verifies' % name)
        elif upd.kind(data) == 'srec':
            rep.fail('%s: not the shipped file and its CRC-16 does not verify' % name)
        else:
            rep.note('%s: not the shipped file and its format has no checksum to verify' % name)
    return found
