# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a player draws what the screen scorers look at: players/<id>/screen.json.

Plain json, so launcher/probe.py can read it without PIL. The keys:
  size, wave, remain, marker   the frame size, the overview strip, the REMAIN
                               readout and the marker pixels a column needs
  head, lit                    a glass with the playhead row under the strip,
                               and a lit dot for a marker
  marker_rgb                   the marker's own colour, [r, g, b], where it is
                               neither white nor red
  marker_blink                 how far, in pixels, a marker that blinks steps
                               while the player stands still
  right                        wave and remain of the right-hand deck
  fields                       the regions read_fields.py reads
  ink                          {field: [lowest R, G, B, highest R, G, B as two
                               lists]}: the colour a text field is written in,
                               where any lit pixel is not text
  unread                       {field: why the check cannot read it}, on a
                               player with fields
  loaded_view                  the marker column tells the player view
  loaded                       {"box", "min"}, on a player without a strip (a
                               sampler): the loaded view draws at least min
                               pixels in box
  dark                         a box the player view leaves undrawn, so a
                               browse list crossing the playhead row is not it
  ready                        {"box", "min"}: the deck takes keys once its
                               idle screen draws at least min pixels in box
                               (the last thing it draws after power-on); a
                               key pressed earlier is lost. Pixels are
                               counted as "lit" says
  panel                        no framebuffer: the screen is the face's
                               `display`, drawn from the panel frames
  colour                       draws colour waveforms
  colour_setting               draws its waveforms blue or in colour as the
                               player's own settings say, so either is right
  text                         a text display with no waveform: the loaded
                               view starts where the playhead first shows
Boxes are (x0, y0, x1, y1).
"""
import json
import os

PLAYERS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "players")


def load(model_id):
    """The player's screen.json, or None when it has none."""
    try:
        with open(os.path.join(PLAYERS, model_id, "screen.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def players(key):
    """The ids of the players whose screen.json has `key` set."""
    return {m for m in os.listdir(PLAYERS) if (load(m) or {}).get(key)}
