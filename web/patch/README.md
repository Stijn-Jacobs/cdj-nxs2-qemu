# The patch page

A static page on which a visitor patches their own firmware update with mods.
They pick the player, give the official update file, switch on mods and
download the patched update. The file is read in the browser tab and goes
nowhere; the site holds no firmware.

It does what `modtools/patch_update.py` does and writes the same bytes: the
mods and their signatures come from `web/mods.json`, which
`scripts/web/export_mods.py` writes from the same registries, and the engine
is the one the in-browser emulator patches its images with.

| file | what it is |
|---|---|
| `index.html`, `patch.css`, `page.js` | the page, with a stylesheet of its own, light and dark |
| `work.js`, `worker.js` | the work on the file, in a worker |
| `../deckshell.js`, `../livemem.js` | the memory way: `modtools/deckshell.py` and `livemem.py` for a browser, over WebHID |
| `../patch_update.js` | split the update, patch the images, pack, check |
| `../update.js` | the update's container: sections, S-records, LZSS, checksums |
| `../mods.js` | the patch engine: sites by signature, placement, mods already present |
| `../validate.js` | the checks of `modtools/validate.py`; a file that fails one is not handed out |

## What it offers

Every mod that `patch_update.py --list` names for a player, on the version of
the update the mod was made for. A mod whose site is not found in the file is
left off and the page says why. A mod that is in the file already is
recognised and not written twice; bytes someone else changed are kept.

Only what a visitor can put into a player is listed. Left out are a mod the
checks cannot show safe, a mod whose `mod.conf` gives a reason in
`MOD_WITHHELD`, mods with no firmware patch (settings of the emulator, and
`set_recorder`, which works beside the player) and
the players that run Linux; the page says for each why, in the words
`patch_update.py` refuses it with.

## Where the list comes from

`scripts/web/export_mods.py` writes `mods.json` when the site is built, so a mod
or a player added to the registries shows with no file of the page changed.

| what | where it is |
|---|---|
| a mod's name, sentence and text | `MOD_NAME`, `MOD_BLURB`, `MOD_GUIDE` in its `mod.conf` |
| its picture and the picture's words | the `<picture>` on its own page, `mods/<mod>/README.md` |
| held back from the page | `MOD_WITHHELD` |
| into the memory of a running player | `MOD_MEMORY`, and `LIVE_MEMORY` in `players/<model>/firmware.py` |
| the player, its version, update and support page | `models/<model>.conf` |
| a player's face | `faces/<model>.webp`, the one the app draws, cut out; without it the player is listed by name |

## The two ways

As `modtools/install_mod.py` has them. **Keep it** patches the update file.
**Try it** writes the mods into the memory of the running player over its rear
USB-B port, for the players and mods `MOD_MEMORY` names; nothing is flashed and
switching the player off takes them out. The port's shell is a HID device, so
the page reaches it with WebHID, which Chrome and Edge have on a computer;
WebUSB leaves the HID class to the system. In another browser the page shows
the command line instead. Neither way has been tried on a real player.

## The player's updater

What each updater does with the file was read in its firmware code; none of it has been tried on a
player. `patch_update.py` prints the lines for your player and the patch page shows them.

- The update mode of the CDJ-2000NXS2 writes a part of the file only when its
  version is newer than the one the player runs, and the drive part when it
  differs. A player that already runs this version skips the file: nothing is
  harmed, and the mod is not put in. The same goes for putting the maker's
  file back over a patched one.
- The CDJ-2000NXS2 starts its update with MEDIA SELECT/USB and RELOOP held at
  power-on.
- The CDJ-2000NXS2 service manual's recovery start, USB STOP held alone at
  power-on, writes every part whatever its version. This is read in the manual
  and in the firmware code, and not tried by us.
- On the stick the file must have the name the CDJ-2000NXS2 looks for,
  C2KNXS2.UPD.

- The update mode of the XDJ-700 writes a part of the file only when its
  version is newer than the one the player runs, and the drive part when it
  differs. A player that already runs this version skips the file: nothing is
  harmed, and the mod is not put in. The same goes for putting the maker's
  file back over a patched one.
- The firmware code of the XDJ-700 also has a way that writes whatever the
  version. Which keys start it on this player has not been read.
- On the stick the file must have the name the XDJ-700 looks for, XDJ700.UPD.

- The update mode of the CDJ-2000NXS writes a part of the file only when its
  version is newer than the one the player runs, and the drive part when it
  differs. A player that already runs this version skips the file: nothing is
  harmed, and the mod is not put in. The same goes for putting the maker's
  file back over a patched one.
- The firmware code of the CDJ-2000NXS also has a way that writes whatever the
  version. Which keys start it on this player has not been read.
- On the stick the file must have the name the CDJ-2000NXS looks for,
  C2KNXS.UPD.

- The service-mode update of the CDJ-850 skips a file whose version is the one
  the player runs: nothing is harmed, and nothing is written. So give the
  patched file another version than the running one; the maker's file then has
  a different version again and can go back in over it.
- The CDJ-850 starts its update with USB SELECT and RELOOP held at power-on.
- On the stick the file must have the name the CDJ-850 looks for,
  C850MAIN.UPD.


## Try it

    bash scripts/web/build_patch_site.sh /tmp/patch-site
    python3 -m http.server 8137 --bind 127.0.0.1 -d /tmp/patch-site

and open <http://127.0.0.1:8137/patch/>. The page needs a server because a
browser loads no modules from `file:`.

## Tests

`tests/web/test_web_update.py` patches each player's official update with both
tools and compares the files, where the checkout has the update;
`tests/web/test_web_livemem.py` compares every report the memory way sends with
the ones `livemem.py` sends to a pretend player;
`tests/web/test_web_patch_site.py` checks that the page loads nothing from
elsewhere and that no code names a mod or a player;
`tests/web/test_web_patch_list.py` adds a mod folder and a player to a copy of
the tree and finds them on the list.

## Publishing

`.github/workflows/patch-page.yml` builds the site and deploys it to GitHub
Pages on every push to `development`. The page is served at `<site>/patch/` with
its shared files one folder up.
