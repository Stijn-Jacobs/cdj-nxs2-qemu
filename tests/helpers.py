# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared test helpers: paths, running a script, and lifting functions out of
scripts that do their work at import time."""
import ast
import os
import stat
import struct
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def path(*parts):
    return os.path.join(ROOT, *parts)


def run_script(rel, *args, cwd=None):
    """Run one of the tools as its users do, returning the CompletedProcess."""
    return subprocess.run([sys.executable, path(*rel.split("/"))] + [str(a) for a in args],
                          capture_output=True, text=True, cwd=cwd, timeout=300)


def lift(rel, names, namespace=None):
    """Top-level functions and assignments named in `names`, from a script that
    must not be imported (load_track.py and score_playhead.py run a whole
    driver at import). Only the named nodes are executed, in `namespace`,
    which must supply whatever module globals they use."""
    with open(path(*rel.split("/")), encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    wanted = set(names)
    body = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in wanted:
            body.append(node)
            wanted.discard(node.name)
        elif isinstance(node, ast.Assign):
            targets = {t.id for t in node.targets if isinstance(t, ast.Name)}
            targets |= {e.id for t in node.targets if isinstance(t, ast.Tuple)
                        for e in t.elts if isinstance(e, ast.Name)}
            if targets & wanted:
                body.append(node)
                wanted -= targets
    if wanted:
        raise LookupError("%s has no top-level %s" % (rel, ", ".join(sorted(wanted))))
    ns = dict(namespace or {})
    exec(compile(ast.Module(body=body, type_ignores=[]), rel, "exec"), ns)
    return ns


def mod_row(key):
    """The registry row of the mod in mods/<key>/, as the launcher reads it."""
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from launcher import mods
    from launcher.layout import Layout
    (row,) = [m for m in mods.load(Layout()) if m.key == key]
    return row


def stock_mods(mods):
    """A registry as the routine tests need it: the routines keep the stock
    firmware addresses they were written with, because the synthetic image
    they are patched into has no firmware to find the addresses in."""
    return {name: mod._replace(imports=()) for name, mod in mods.items()}


def cpio_entries(data):
    """{name: (mode, data)} of a newc archive, checking its alignment; a
    device's data is its (major, minor)."""
    out, pos = {}, 0
    while True:
        assert data[pos:pos + 6] == b"070701" and pos % 4 == 0
        fields = [int(data[pos + 6 + 8 * i:pos + 14 + 8 * i], 16) for i in range(13)]
        mode, uid, gid, size, namesize = fields[1], fields[2], fields[3], fields[6], fields[11]
        name = data[pos + 110:pos + 110 + namesize - 1].decode()
        pos += 110 + namesize
        pos += -pos % 4
        if name == "TRAILER!!!":
            assert pos == len(data)
            return out
        assert (uid, gid) == (0, 0)
        out[name] = (mode, (fields[9], fields[10]) if stat.S_ISCHR(mode) or stat.S_ISBLK(mode)
                     else data[pos:pos + size])
        pos += size + -size % 4


def iso_image(files):
    """A minimal ISO 9660 image: files {"dir/name": data}, one directory deep."""
    def record(name, extent, size, is_dir):
        n = 33 + len(name)
        n += n % 2
        rec = bytearray(n)
        rec[0] = n
        rec[2:10] = struct.pack("<I", extent) + struct.pack(">I", extent)
        rec[10:18] = struct.pack("<I", size) + struct.pack(">I", size)
        rec[25] = 2 if is_dir else 0
        rec[32] = len(name)
        rec[33:33 + len(name)] = name
        return bytes(rec)

    dirs = sorted({path.split("/")[0] for path in files})
    blocks = {}
    nxt = 18 + 1 + len(dirs)
    for path, data in sorted(files.items()):
        blocks[path] = nxt
        nxt += -(-len(data) // 2048)
    root = record(b"\0", 18, 2048, True) + record(b"\1", 18, 2048, True)
    root += b"".join(record(d.encode(), 19 + i, 2048, True) for i, d in enumerate(dirs))
    image = bytearray(nxt * 2048)
    image[18 * 2048:18 * 2048 + len(root)] = root
    for i, d in enumerate(dirs):
        body = record(b"\0", 19 + i, 2048, True) + record(b"\1", 18, 2048, True)
        for path, data in sorted(files.items()):
            if path.split("/")[0] == d:
                body += record((path.split("/")[1] + ";1").encode(), blocks[path], len(data), False)
        image[(19 + i) * 2048:(19 + i) * 2048 + len(body)] = body
    for path, data in files.items():
        image[blocks[path] * 2048:blocks[path] * 2048 + len(data)] = data
    pvd = bytearray(2048)
    pvd[0:6] = b"\1CD001"
    pvd[80:88] = struct.pack("<I", nxt) + struct.pack(">I", nxt)
    pvd[156:190] = record(b"\0", 18, 2048, True)
    image[16 * 2048:17 * 2048] = pvd
    image[17 * 2048:17 * 2048 + 6] = b"\xffCD001"
    return bytes(image)
