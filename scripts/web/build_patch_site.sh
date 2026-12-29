#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Assemble the static site of the patch page: the page in web/patch/, the
# modules it shares with the in-browser emulator, the list of mods written anew
# from the registries, the pictures of the mods and the licence. No firmware goes in; the page asks
# for the user's own update file and patches it in the browser.
#
#   usage: scripts/web/build_patch_site.sh <output dir>
#   GPL_TEXT=<file>  licence text if the checkout has no LICENSE
#
# The page is served at <site>/patch/ and its shared files one folder up,
# where build_site.sh puts the same files for the emulator's page, so the two
# can be published together without either moving. Until then the site's
# front page sends the visitor on to patch/.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EMU="$(cd "$HERE/../.." && pwd)"
OUT="${1:?usage: build_patch_site.sh <output dir>}"
SHARED="deckshell.js livemem.js mods.js patch_linux.js patch_update.js update.js validate.js THIRD-PARTY.txt"

LICENSE_FILE="${GPL_TEXT:-$EMU/LICENSE}"
[ -f "$LICENSE_FILE" ] || { echo "no licence text at $LICENSE_FILE" >&2; exit 1; }

mkdir -p "$OUT/patch/img/mods" "$OUT/patch/faces" "$OUT/fonts"
for f in $SHARED; do cp "$EMU/web/$f" "$OUT/"; done
cp "$EMU"/web/fonts/{inter-latin.woff,OFL.txt} "$OUT/fonts/"
cp "$LICENSE_FILE" "$OUT/LICENSE"
cp "$EMU"/web/patch/{index.html,patch.css,page.js,work.js,worker.js} "$OUT/patch/"
# The list of mods, and the players in the page itself.
python3 "$EMU/scripts/web/export_mods.py" "$OUT/mods.json" "$OUT/patch/index.html"
[ -f "$OUT/index.html" ] || cp "$EMU/web/patch/home.html" "$OUT/index.html"

cp "$EMU"/web/patch/faces/*.webp "$OUT/patch/faces/"

# Only the pictures of the rows the page lists, light and dark.
python3 -c 'import json, sys
for player in json.load(open(sys.argv[1]))["players"].values():
    for row in player["mods"]:
        if row["picture"] and not row["open"] and not row["withheld"]:
            print(row["picture"]["light"]); print(row["picture"]["dark"])' "$OUT/mods.json" | sort -u | tr -d '\r' |
while read -r picture; do cp "$EMU/docs/img/$picture" "$OUT/patch/img/$picture"; done

# Every script, style sheet and list is asked for under the version of the whole
# set (?v=...), so that a browser never puts a kept old file beside new ones.
python3 - "$OUT" <<'PY'
import glob, hashlib, os, re, sys
out = sys.argv[1]
files = sorted(glob.glob(os.path.join(out, "*.js")) + glob.glob(os.path.join(out, "patch", "*.js")) +
               [os.path.join(out, "mods.json"), os.path.join(out, "patch", "patch.css"), os.path.join(out, "patch", "index.html")])
data = {name: open(name, "rb").read() for name in files}
version = hashlib.sha256(b"".join(data.values())).hexdigest()[:12].encode()
load = re.compile(rb"""((?:from\s+|import\(\s*|new URL\(\s*|loadMods\(\s*|href=|src=)(['"])\.{0,2}/?[\w./-]+\.(?:js|css|json))(?=\2)""")
for name, text in data.items():
    if not name.endswith(".json"):
        with open(name, "wb") as fh:
            fh.write(load.sub(rb"\1?v=" + version, text))
PY

du -sh "$OUT"
