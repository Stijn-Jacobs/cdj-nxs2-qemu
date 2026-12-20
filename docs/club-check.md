# Club check

Will my USB stick play at the club? The club check boots the players a club has
on their own firmware, loads your stick's first track on each, plays it and
reads what the screen shows. It then tells you, per player and per track, what
that player does with your stick.

It needs a set-up emulator (see [Setup in detail](setup.md)) and the update
files of the players you check. Firmware is never included with the emulator.

## Run it

Name the stick (a disk image, or the folder you would copy to a stick) and the
decks the club has:

```sh
python3 scripts/run/club_check.py my-stick.img nxs2 2000nxs
```

Decks are named by id (`cdj2000nxs2`) or a short name (`nxs2`, `2000nxs`,
`3000`, `1000mk2`). Add the club's firmware version after a colon
(`2000nxs:1.44`) and the report says when it differs from the version the
emulator runs. Two decks of the same player behave the same, so each player is
checked once. `--list` shows every deck name and the saved club rigs, and
`--rig <name>` checks a saved rig instead of named decks.

Each player boots headless, one after the other, so a check takes a few minutes
per player. Options:

| option | what it does |
|---|---|
| `--tracks 1-4` | check these rows of the stick's track list (default: the first) |
| `--runs N` | boots per player (default 2); the report says when the runs disagree |
| `--out DIR` | where the per-player reports and screenshots go |
| `--dry-run` | print what would be run, run nothing |
| `--json` | the result as JSON instead of text |
| `--reports DIR` | read earlier reports instead of running the players |

On Windows run it from Git Bash or MSYS2 (the emulator itself is built in
MSYS2, as setup describes); on Linux and macOS from any shell.

## What it tells you

Per player, each track is reported as:

- loads and plays, or does not load, or loads but does not play (the playhead
  does not move);
- the waveform: colour, blue only, or none, and when the zoomed waveform or
  the overview strip is missing;
- whether the remaining time counts down;
- whether the title, key and BPM are drawn when the track loads, or only later
  (a BPM that appears only once the player has analysed the track itself).

Each line is marked `ok`, `note`, `LOOK` (plays, with something to look at),
`AGAIN` (the runs disagreed or the check could not finish: run it again) or
`FAIL`. The headline per player is the worst of its lines.

The exit status is 0 when there is nothing to look at, 1 for a problem or
something to look at, 3 when a check has to be run again, 4 when none of the
players can be checked, and 2 for a usage error.

The stick does not go into the mixer, so a mixer named in a rig profile is
listed but not checked.

## Which players

Every player the emulator can boot, load a track on and film: the CDJ-2000NXS2,
CDJ-2000NXS, CDJ-2000, CDJ-900NXS, CDJ-900, CDJ-850, CDJ-350,
CDJ-3000, CDJ-3000X, XDJ-1000, XDJ-1000MK2, XDJ-700, XDJ-AZ and XDJ-RX3. What it
can say about each depends on how well it can read that player's screen:

- the CDJ-2000NXS2 and CDJ-2000NXS: everything listed above;
- the others: whether the track loads and plays and whether the remaining time
  counts down. The report says that the waveform's colour and the title, key and
  BPM are not read on these players.

The check names every other player it was asked about as "cannot be checked yet"
with the reason, and still checks the rest. It runs on the firmware version the
emulator uses for each player; the report says when your club runs another. A
player needs its update files set up (see [Setup in detail](setup.md)); the
Linux-based players (CDJ-3000 and later) need a key of your own, as setup says.
