#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Download a player's update from the vendor's own site into a folder of the
caller's, check it against the SHA-256 the player's profile pins, and print
the path of its first file (the others lie beside it, as setup wants them).

  usage: fetch_update.py <model> <folder>

One request per run, with a plain User-Agent. The update is kept nowhere but
in <folder>: the caller removes it when it is done. Exit 1 when the player has
no MODEL_UPD_URL or the download does not match the pinned SHA-256.
"""
import hashlib
import io
import os
import sys
import urllib.request
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from launcher import model, units  # noqa: E402

AGENT = "cdj-emulator-release-check"


def fetch(m, folder):
    """The paths of the update's files, in MODEL_UPD's order."""
    if not m.upd_url:
        raise SystemExit("%s has no MODEL_UPD_URL" % units.name(m.id))
    with urllib.request.urlopen(urllib.request.Request(m.upd_url, headers={"User-Agent": AGENT}), timeout=300) as r:
        archive = zipfile.ZipFile(io.BytesIO(r.read()))
    by_name = {os.path.basename(n).lower(): n for n in archive.namelist() if not n.endswith("/")}
    paths = []
    for name, want in zip(m.upd, m.upd_sha256):
        member = by_name.get(name.lower())
        if member is None:
            raise SystemExit("%s: the download holds no %s" % (m.id, name))
        data = archive.read(member)
        got = hashlib.sha256(data).hexdigest()
        if got != want:
            raise SystemExit("%s: %s is %s, the profile pins %s" % (m.id, name, got, want))
        path = os.path.join(folder, name)
        with open(path, "wb") as f:
            f.write(data)
        paths.append(path)
    return paths


def main(argv):
    if len(argv) != 2:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    os.makedirs(argv[1], exist_ok=True)
    print(fetch(model.load(argv[0]), argv[1])[0])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
