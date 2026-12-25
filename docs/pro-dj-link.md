# Pro DJ Link

Setup asks for one deck or two (`--decks 1|2`, or `CDJ_DECKS=2` in `cdj.conf`).
Two decks find each other over an emulated Pro DJ Link network, and MASTER and
SYNC light up between them, same as the real players.

The Linux players with a network port the emulator models (the CDJ-3000X,
the XDJ-AZ, the XDJ-XZ) go on the same network when `CDJ_DJLINK=1` (setup's
`--djlink on`): every player started with it, in its own
`./start.sh --model <id>`, is on the segment `CDJ_GROUP`, the same one an SH4
deck started with Pro DJ Link uses. The player takes its own address there (a
DHCP lease, else AutoIP). Each start of the same model needs its own copy of
the emulator, since the player keeps its eMMC image in its folder.

The CDJ-3000X encrypts the link between two of them with certificates its
update carries in its cabinet image, which the update encrypts again with a
key setup does not have. Unpack your own update's decrypted cabinet image into
a folder and name it in `cdj.conf` as `CDJ_CABINET=<folder>` (the folder holds
`encryption/`): start puts it where the unit keeps it, and two CDJ-3000X then
number themselves PLAYER 1 and 2 and exchange status, and each mounts the
other's USB over the unit's own encrypted NFS and lists it under SOURCE as a
LINK device, to browse and to load and play from. Without it they still take
their player numbers but do not talk
to each other. An older, unencrypted player on the link brings up
"Unencrypted connection ... Press OK to allow track sharing"; after OK the
CDJ-3000X and that player share their USB both ways: a CDJ-3000X beside a
CDJ-2000NXS2 lists the NXS2's stick under LINK and loads and plays from it,
and the NXS2's LINK key browses the CDJ-3000X's stick and loads from it.

The XDJ-XZ reaches its LINK ports through a Realtek RTL8309N switch, which
the stand-in models for it; it numbers the other players by the jack they are
on. A CDJ-2000NXS2 lists the XDJ-XZ's USB under LINK and loads and plays from
it; the XDJ-XZ playing from another player's USB is not confirmed yet. The
XDJ-AZ takes a player number but sends no status yet, and gives way to a
player that already holds the number it asks for. The other all-in-one
systems have no link to other players.

<a id="rekordbox-ableton"></a>

## Connecting rekordbox and Ableton Live on this PC

The decks' usual Pro DJ Link network is QEMU's multicast segment, which no
program on your PC can join. On Windows the deck can instead sit on a virtual
network adapter of your PC, and then:

- **rekordbox** on the PC is a Pro DJ Link peer of the deck. In Export mode
  they see each other, the deck browses the rekordbox library (the deck's
  REKORDBOX / LINK source) and loads and plays tracks from it.
- **Ableton Live** (12 tested) shows `1 Link` at the deck's BPM, and follows
  the deck's tempo, with the [`ableton_link`](../mods/ableton_link/README.md) mod on. rekordbox in
  Performance mode also lists the deck as a Link peer and syncs to it.

**One-time setup.** The adapter is the TAP-Windows6 driver that ships with
[OpenVPN](https://openvpn.net/community-downloads/) (the "TAP Virtual Ethernet
Adapter" component is enough). Install OpenVPN, then from an **elevated**
PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\net\tap_setup.ps1
```

It creates an adapter named `CDJ-Link` with its `tapctl.exe` (expected in
`C:\Program Files\OpenVPN\bin`; pass `-TapCtl <path>` if OpenVPN lives
elsewhere) and gives it the address `192.168.50.1/24`. It also caps the
adapter's MTU at 1500, adds a fixed ARP entry for the deck (`192.168.50.10`),
and opens one firewall rule on that adapter for UDP 67 (DHCP), 20808 (Ableton
Link) and 50000-50002 (Pro DJ Link). It is safe to run again, and starting a
deck afterwards needs no admin rights.

**Start the deck on it** (one deck; the rig's own DHCP server gives it
`192.168.50.10`):

```sh
DJLINK=tap:CDJ-Link bash scripts/run/rig.sh show
# with the ableton_link mod:
DJLINK=tap:CDJ-Link CDJ_MAIN_ABLETONLINK=1 CDJ_MAIN_ABLETONLINKPONG=1 bash scripts/run/rig.sh show
```

**In rekordbox**, switch to **Export mode** (the deck does not show up in
Performance mode for browsing). Once the deck has booted it appears in the
player list. On the deck press `L` (LINK) or `R` (REKORDBOX) for the source,
browse the library and load a track as from a USB stick.

**In Ableton Live**, turn on *Preferences > Link/Tempo/MIDI > Show Link
Toggle*, then press `LINK` in the transport. With the mod on, the toggle shows
`1 Link` and Live's tempo follows the deck's.

**If it does not work:**

- **`E-8309` on the deck when you load from rekordbox**: the adapter's MTU is
  not capped at 1500. TAP-Windows reports 65500, so Windows sends rekordbox's
  NFS replies as single oversized frames, which the deck drops. Run
  `tap_setup.ps1` again, or
  `netsh interface ipv4 set subinterface "CDJ-Link" mtu=1500 store=persistent`.
- **rekordbox does not see the deck**: rekordbox is in Performance mode, or it
  is sending on another adapter. Switch to Export mode; if the deck still does
  not appear, check that `CDJ-Link` is the adapter rekordbox's network settings
  use.
- **The launcher says there is no adapter of that name, or that it has no
  address**: the setup has not run, or the adapter was renamed.
- **One deck only, and Windows only.** A TAP adapter carries a single deck
  (`NDECKS=1`), and `DJLINK=tap:` is refused on other systems.

<a id="macos-network"></a>

## Joining your real network on a Mac

On macOS a CDJ-2000NXS2 can sit on the Mac's own network instead, beside real
players and rekordbox on the same switch or router. It is off unless you ask
for it, and it asks for administrator rights: macOS lets only an administrator
connect a program to a network interface this way. Only MAIN, the board with
the network port, starts with those rights, and it gives them up as soon as it
has joined the network; the screen, the app and the launcher never have them.

```sh
sudo -v                                            # your password, once per Terminal
DJLINK=vmnet:en0 bash scripts/run/rig.sh show
```

`en0` is the interface; `ifconfig` lists yours, and a wired one is the best
choice. The deck gets its address from that network's DHCP server, as a real
player does. Everything on that network can then reach the deck, so use a
network you trust. The deck's hardware address ends in its deck number: with a
second Mac on the same network, give that one another with
`CDJ_ETHER_MAC=02:00:00:00:01:0%N%`.
