# Club check

[Front page](../README.md) › [Documentation](README.md) › Club check

Will my USB stick play at the club? The club check tries your stick on copies of
the players the club has, running on your computer. Each one starts up, loads a
track from your stick, plays it and the check reads its screen. You get a short
answer per player: does it load and play, is the waveform there and in colour,
are the title, key and BPM shown.

It is a second opinion before a gig, not a promise: a real player has the last
word.

## Quick check, without firmware

Some trouble can be read off the stick itself, before any player is started.
The quick check needs only Python: no setup, no firmware, no emulator. Name the
stick's drive or folder and the players:

```sh
python3 scripts/run/stick_check.py /e/ 900nxs nxs2 3000x
```

```
Stick: E:/, 412 tracks, 9 playlists

CDJ-900NXS: a problem
    FAIL   2 tracks: FLAC, which this player does not play
             Artist One - First track
             Artist Two - Second track
           in playlists: Friday (2 of 40)

CDJ-2000NXS2: nothing found

CDJ-3000X: a problem
    FAIL   this player shows the tracks and playlists of a OneLibrary only, and the stick has just the older Device Library: ...
```

It looks for:

- **formats** a player does not play: FLAC or Apple Lossless on the older
  players, files above 48 kHz, and on four players 32-bit files;
- **the rekordbox library** a player needs. The CDJ-3000X, CDJ-1500X, XDJ-AZ,
  OPUS-QUAD and OMNIS-DUO read the OneLibrary, most others the older Device
  Library; rekordbox before 7.3.0 could leave one of the two out or behind;
- **missing music**: tracks the stick lists whose file is gone or empty, and
  playlists that name tracks the stick does not have;
- **how the stick is formatted**, as [below](#how-the-stick-is-formatted).

Each rule is something the maker has published for that player: rekordbox's list
of formats and devices, or the player's manual. Where the maker says nothing,
the check does not guess: a player outside the list is `UNSURE`, and the bits
per sample are checked on the CDJ-900, CDJ-900NXS, CDJ-2000NXS2 and XDJ-RX2 only.
So "nothing found" is not a promise. A damaged file or an odd one can still fail,
and the playlists inside a OneLibrary are not read.

`--all` names every track, `--rig <name>` takes a saved club, `--json` prints
JSON. It opens the stick's files for reading only. The script ends with status 0
when it finds nothing, 1 when it does, 3 when a player's formats are not known
and 2 for a mistake in the command.

The rest of this page is about the full check, which plays your stick.

## What you need

- The emulator set up once, for each player you want to check, as the
  [quick start](../README.md#quick-start) describes. Players run on their own
  firmware, which you download from the manufacturer yourself; none comes with
  the emulator. The CDJ-3000 and later players also need a key of your own
  ([Setup in detail](setup.md)).
- Your stick as a folder or a disk image. It has to be a rekordbox export: a
  folder with `PIONEER/rekordbox` in it. A folder or drive is first copied into
  an image on your computer (up to 2 GB of free disk space); of a larger one only
  a part is copied, see [Large sticks](#large-sticks). The check never writes to
  your stick.

## Run it

The check is run from the [source version](../README.md#from-source). Name the
stick, then the players the club has. On Windows use Git Bash or the
MSYS2 shell; on Linux and macOS any terminal.

```sh
python3 scripts/run/club_check.py /e/ nxs2 2000nxs        # Git Bash: the stick in drive E:
python3 scripts/run/club_check.py my-stick.img nxs2       # or a disk image
```

Players go by short name (`nxs2`, `2000nxs`, `3000`, `1000mk2`) or full name
(`cdj2000nxs2`). `--list` shows them all. If you know which firmware version the
club runs, add it after a colon (`2000nxs:1.44`) and the answer says when it
differs from the version the check used. Two players of the same kind behave the
same, so each kind is checked once.

A check takes a few minutes per player, one player after the other.

| option | what it does |
|---|---|
| `--rig <name>` | check a saved list of players (a club) instead of naming them; `--list` shows them |
| `--tracks 1-4` | try these rows of the stick's track list instead of the first (some players: first only) |
| `--runs N` | start each player N times (default 2) |
| `--out DIR` | keep the reports and screenshots here |
| `--against STICK` | compare with a second stick (below) |
| `--json` | the answer as JSON |
| `--reports DIR` | show the answer of an earlier check again |
| `--dry-run` | show what would run, without running it |

## Reading the answer

Each line starts with one of these:

| mark | meaning |
|---|---|
| `ok` | fine |
| `note` | worth knowing, nothing to do |
| `LOOK` | it plays, but something is missing or different: a blue waveform, no BPM when the track loads |
| `FAIL` | the player reported an error, or loaded the track and would not play it |
| `UNSURE` | the check could not tell. It says why |

`UNSURE` never means your stick is broken. It means the two starts did not agree,
the player gave no picture, or the check could not get a track loaded. The check
operates the player the way you would, with key presses and touches, and on
some players those were made for the emulator's test stick. A different track
list can throw them off. Try that player with a real one before you worry.

For each track the answer says whether it loads and plays, whether the time
counts down, and, on the players the check can read, whether the waveform,
title, key and BPM appear as soon as the track loads. What a player
does not show, or the check cannot read, is named under its heading and never
counts against your stick; see [Which players](#which-players).

The waveform is judged by what that player can draw. Of the players read in
full, only the CDJ-2000NXS2 has colour waveforms, so only there is a blue one a
`LOOK`. "The waveform is drawn only as the track plays" and "BPM not shown until
the player analyses the track itself" mean the stick has no analysis for that
track: analyse it in rekordbox and export again. "The zoomed waveform is not
drawn" means only the older half of the analysis is there.

The script ends with status 0 when there is nothing to look at, 1 when there is,
3 when a player gave no clear answer, 4 when none of the players can be checked,
and 2 for a mistake in the command.

## Large sticks

A stick or folder of more than about 1.6 GB is not copied whole. The check copies
its whole rekordbox database and settings, and the music, waveforms and artwork
of just the tracks it is going to load: the first rows of the track list (and of
the artist and album lists). The answer says how many tracks that was. The
players show the full track list, as on your stick.

What this means for you:

- the check says something about the tracks it loaded, not about every file on
  the stick;
- if a player should pick a track that was not copied, you get `UNSURE`, never
  `FAIL`. To be sure about one playlist, export it to a folder of its own and
  check that folder.

A disk image is not copied: the players start from it directly.

## How the stick is formatted

The check cannot test whether a player can read your stick's file system, since
it plays from its own copy. It warns when a drive or image is formatted:

- **exFAT:** only the newer players read it (rekordbox lists CDJ-3000, CDJ-3000X,
  CDJ-1500X, XDJ-AZ, XDJ-XZ, XDJ-RX3, OPUS-QUAD and OMNIS-DUO);
- **NTFS:** Pioneer's player manuals rule it out.

FAT32 is the safe choice for a club.

## Compare two sticks

If you export with a tool other than rekordbox, you can ask what the players
show differently from a stick rekordbox made of the same songs:

```sh
python3 scripts/run/club_check.py my-stick.img nxs2 --tracks 1-4 --against rekordbox-stick.img
```

Under each track of your stick you then see what differs: a waveform in blue
where the other stick has colour, a key shown on one only, a BPM that reads
differently (with the two screenshots to compare). `LOOK` means your stick shows
less, `note` that it shows more.

Songs are matched by the title on the screen, so the two sticks may list them in
a different order. On players whose title the check cannot read, and for a title
too long for the screen, which scrolls, the rows are matched one to one: keep the
order the same.

## Which players

Every player is checked for loading, playing and the time. On top of that:

| player | waveform | title | key | BPM |
|---|---|---|---|---|
| CDJ-2000NXS2 | yes, colour or blue | yes | yes | yes |
| CDJ-2000NXS, CDJ-900NXS, XDJ-1000, XDJ-1000MK2, XDJ-700 | yes (these draw blue only) | yes | yes | yes |
| CDJ-2000 | yes, the overview (blue only) | yes | yes | yes |
| CDJ-900 | yes, the overview (one-colour display) | yes | not in its track view | not read: it is on the segment display beside the screen |
| CDJ-850 | yes, the overview (one-colour display) | yes | not in its track view | yes |
| CDJ-350 | has none | yes | not in its track view | yes |
| CDJ-400 | has none | not read: it shows the file's name and a title also when the stick's database has none | not in its track view | not read: it works the BPM out itself, on every stick |
| OPUS-QUAD | yes (blue or colour is its own setting) | yes | yes | yes |
| XDJ-AZ | yes (blue or colour is its own setting) | yes | not read yet | yes |
| XDJ-RX3 | yes, the overview (blue or colour is its own setting) | yes | not read yet | not read: it works the BPM out itself, on every stick |
| CDJ-3000, CDJ-3000X, CDJ-1500X, XDJ-XZ, XDJ-RR, XDJ-RX, XDJ-RX2, OMNIS-DUO | not read | not read | not read | not read |

"Yes" means the check sees whether it is there; it does not read the words or
the number. Rows other than the first (`--tracks`) can be loaded on the CDJ-2000,
CDJ-2000NXS and CDJ-2000NXS2 only. The players in the last
four rows of the table are driven with touches and key presses made for the test
stick, and are filmed some time after the load: there the check sees whether
something is shown, not whether it was there at once.

Two players in the emulator are left out. The DJS-1000 and the TORAIZ SP-16 are
samplers: they play samples and projects, not the tracks of a rekordbox stick.

A player that cannot be checked yet is named with the reason, and the others are
still checked. The CDJ and XDJ-700/1000 players
find the track list by its place in rekordbox's default menu; if your stick has
its own menu layout, set it back to the default before the check.

The check looks at the players only, not the mixer.
