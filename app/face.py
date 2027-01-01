# SPDX-License-Identifier: GPL-2.0-or-later
"""A player's face as data: players/<model>/face.json, or mixers/<model>/face.json.

The file has the player's size and
the position of every part in millimetres from the top left of the chassis
(measured on the manual's top-down drawing), and its controls. A control with
`off` and `mask` sends a report bit the firmware's panel decoder recognizes;
one with an `action` instead sends that action of midi/cdj_actions.py. A
control with `lamp` [byte, mask] lights while MAIN's frame to the panel MCU
sets that bit; a third value names the status page the bit is in, on a board
that sends more than one (`pnl<N>`). A key lit in several colours has `rgb` instead, a lamp for
each as [byte, mask, colour], or names a role of LAMP_COLOURS, for a lamp
whose colour the player sends. A `lamp` can be a role of LAMPS too, and then all
of the face's are; those of DIM_LAMPS are dim as well. A lamp the player also has dim gives the
bits of the same byte that say so in `dim`. A standalone lamp has geometry and a
`lamp` entry, and a printed badge that is a lamp on the unit (the VINYL and CDJ
indicators beside JOG MODE) gives its [byte, mask] as a fifth value: it is dark
until that bit is set.
A knob with `level` sets that report byte to its position, 0-255.
`needle_report` wires the needle search strip: a touch bit [byte, mask] held
while the finger is down, and the position from 0 to `max` across the strip
in two level bytes (`hi`, `lo`).
A lever (`latch`) stays where it was put: a click holds its bit, the next one
lets go. The throws of one `lever` are never held together.

A chassis that is not drawn the common way names its art class in `art`, and
a jog with a display of its own names the decoder of that display's fields in
`jog.display`, both as "module.Class" of a module in the face's own folder,
players/<model>/. A jog display whose fields are the usual three bytes of
MAIN's panel frame (app/jog_fl.py) gives where they start instead:
{"at": byte} (and "page" where it is not status page 1); `jog.pointer` is that
display's pointer, [byte, steps a turn], where its art moves one. `jog.ring` is the byte
of the jog's ring light in that frame, the NXS2's: white level in bits 3:2,
red in bits 1:0. A player that packs the two the other way round says so:
{"at": byte, "white": lowest bit, "red": lowest bit}.

A face's art class can take its numbers and colours from the file: `draw` is
handed to it as it stands (the CDJ-400's lamp glows, indicators and LED ring).

A board with no framebuffer to read its screen from (the CDJ-400's VFD) names
in `display` the class that draws the screen from MAIN's panel frame, as
"module.Class" in the face's folder; it takes the relay link and stands in for
the VNC screen (frames.Screen). A class that sets `framebuffer` also reads a
screen over VNC and is given where it is (the CDJ-900's glass, with its readout
drawn from the lamp rows beneath it).

A console's `touch` gives its screen's `size` in pixels, and `"screen": false`
where the real one does not feel a finger (the XDJ-RX and XDJ-RR).

A chassis that does not look like the NXS2 has a `look`: the plates, light,
recesses, `leds` and `name` of the console format below, how that format would
draw its `jog`, `slider` and `selector` (where they are comes from the entries
above), and `deck_label` [x, y, size], where the deck's number goes. `foot`
[left, right, top] is the gap under the chassis' front edge, `screen` in its
`jog` how far the display's ticks reach. A badge without a text is a plain lamp.

A player with more than one deck in it (an all-in-one: decks, a mixer and one
screen) has a console face instead: a file with `controls`, each of which names
the action of the player's own (players/<model>/actions.py) it drives and the
deck it drives it for, and the shape it has on the panel: a key (`rect` or
`circle`), a `knob`, a `fader` (from the end that reads 0 to the full one), a
`jog`, an `encoder` or a touch `strip`. A key with a `lamp` lights while the player's LAMPS role
of that name is on in its deck's lamp frame, and glows dim while its DIM_LAMPS role is. Keys sharing a `group` are lit
by the face instead, for lamps the player does not drive: a press lights the
key and puts out the group's others, a second press puts it out. A `clear`
key is colourless until its lamp is on, and a press alone does not light it.

The console format, every length in millimetres from the chassis' top left
and every text size in face units (3 a millimetre; 6-8 reads like the
hardware's print):

  size, screen          the chassis, and the screen's glass (the guest's
                        `touch` size is fitted into it at its own aspect);
                        without `screen` the console has none
  touch "fill"          true: a panel whose pixels are not square, so the
                        picture fills the glass whatever its own aspect
  bezel                 the gloss frame's width round the glass, default 4,
                        or [left, top, right, bottom]: the reach of a bevel
                        the glass sits at the foot of
  glare                 false: gloss and mirror plates are drawn without their reflection
  glass                 true: the bezel is the screen's front glass, black
                        edge to edge in a thin metal frame, or with the
                        four reaches in a moulded frame open at its foot;
                        "bare": the four reaches without a frame, "none":
                        nothing, for a device without a screen
  undimmed              true: a control without a known signal is drawn as
                        bright as the others
  font                  "narrow": all its print in the condensed cut the
                        AlphaTheta-era panels use; "bold": all of it bold;
                        "plain": without letter spacing; "heros": in
                        the Helvetica of fonts/, close set; "heros medium":
                        that in one weight between its regular and bold
  plates                [x0, y0, x1, y1] or {"box": [...], "material": m,
                        "radius": r}; m is matte (default), charcoal, satin, black satin (the XDJ-AZ's near-black deck bays),
                        brushed, hairline, pale brushed, pale hairline
                        (the lighter grey metal panels), black brushed, black
                        hairline, front hairline (an edge turned to the
                        light), bright brushed (a hard light at its
                        corner), fine brushed, gunmetal, leather, dotted (a
                        grille of fine dots), pale dotted (that in grey under
                        near-white dots), mesh dotted (one between the two),
                        bright dotted (those on the black panel), mesh (print
                        in a fine halftone), moulded (a smooth dark grey),
                        dark moulded (that in the shade, nearly black),
                        smooth (charcoal
                        without its grain), soft lit (near black under a wide
                        soft light), glass (plain black),
                        well (a black recess, its lower edge catching the
                        light), print (a block of the print's ink), print dim
                        (a greyer one), black,
                        window (only the thin outline of a display in it), dot frame (a printed square two
                        dots wide), silver (polished bright metal), canted (a housing with a sloping top and
                        foot, the XDJ-RX3's selector), fine black (nearer
                        black than matte, very finely grained), printed (a
                        flat shade lighter, a title's ground), printed dots
                        (a grid of white dots on that) and printed black dots
                        (on black), trough (a grained touch
                        strip at the foot of a bevel), gloss or mirror (gloss
                        with a straight-edged reflection; neither reflects
                        where the screen sits in it), all lit by one
                        light: from above the face's top left, or from
                        `light` [x, y, reach across, reach down] if it says,
                        which a plate can have of its own
  art                   "module.Class": what draws it where it has parts of its
                        own, a ConsoleArt of app/ (battle_art.py, whose head
                        lists the words it adds to these)
  tint                  [r, g, b]: the colour the chassis is moulded in, its
                        knobs, caps and keys with it (the OMNIS-DUO's navy);
                        black gaps, print and lights keep theirs
  shapes                {"poly": [[x, y], ...], "material": m}: a plate that is
                        not a box, laid over the others
  ink                   [r, g, b]: the colour of its print (the NXS2's
                        near-white unless it says)
  cuts                  [[x, y], ...]: polygons cut out of the plates back to
                        the dark round them, where the chassis' sides slope
  rails                 [[x, y] x 4]: a rounded front edge, its corners
                        clockwise from the top left
  sections              {"box": [...], "title": "MIC", "size": 7}: a printed
                        outline with its title in a gap in the top line; kind
                        "tab" a rule along its top and down its right side,
                        rounded at the corner, its title inside at the left
  print                 [x, y, text, size] or [x, y, text, size, style]:
                        style is words: "bold", "dim", "red"; "box" a printed
                        outline round it, "stadium:w" a round-ended one and "pill" a pale plate under it
                        (either "box:w"/"pill:w" w mm wide), "underline",
                        "overline", "symbol" (the text names one of the
                        drawn glyphs, e.g. "power"),
                        "wide:w" spaced out to w mm wide, "fit:w" made
                        w mm wide in its height, "dark" in black, on a plate
                        of the ink, "plate:wxh" black on a printed plate of
                        w by h mm,
                        "ink:r,g,b" in a colour of its own,
                        "left:l"/"right:l" a rule l mm long beside it (a
                        section title's), "corner" the bracket mark before
                        it that INST. DOUBLES has ("corner:low" turned
                        down, as └); "\n" breaks lines
  name                  [x, y, size]: the model's name, bold
  rules                 printed polylines; brackets are rules too. A heavier
                        one is {"line": [...], "width": mm}, which can have
                        an `ink` [r, g, b] of its own; instead of a
                        line it can have a "circle" [cx, cy, r] or an "arc"
                        [cx, cy, r, from, to], in degrees clockwise from the top;
                        an arc's `arrow` n ends it in half an arrowhead n mm long,
                        its barb on the outside (a jog's REV and FWD); one
                        with a `taper` [r, width] comes to be that wide at
                        that radius where it ends; `ink` [r, g, b] prints one
                        in a colour of its own
  fills                 [[x, y], ...]: printed shapes filled with the ink (a
                        fader curve's sign)
  display               the class that stands in for the screen of a player
                        without a framebuffer, "module.Class" in its folder
  pills, frames         [x, y, text] or [x, y, text, size]: print in style
                        "pill" or "box"
  recesses              {"around": ["action deck", ...], "margin": m,
                        "kind": k}: the well the named controls sit in, m mm
                        (default 2.5) out from their edges all round, so it
                        always lines up with them; kind "stadium" (default),
                        "pod", the squarer dark plate a key cluster and its
                        selector sit on, or "canted", a pod whose top edge
                        is a silver chamfer
  meters                [x0, y0, x1, y1, n], or {"box": [...], "segments": n,
                        "level": role, "deck": d, "split": [g, a, r]}: n LED
                        segments along the long side, green to red (g green,
                        a amber, r red where `split` says), lit up to the
                        share of full scale the player's `level` role reads
                        (or each on its own, for a role of METER_LAMPS, and
                        until that page arrives by its METER_LEVELS);
                        `colors` three others for g, a and r, `gap` the space
                        at each end of a segment as a share of its pitch,
                        `bars` n a segment made of n bars that light together,
                        `round` true its segments and window round-ended,
                        `window` [across, along] how far the black goes past, none if both are 0,
                        `beads` true for round LEDs in a round-ended window
  leds                  {"circle": [cx, cy, r] or "rect": [...], "color": c,
                        "lamp": role, "deck": d, "rest": 0-2}: a status
                        light, off, dim or on at the level its role reads.
                        A rect with a `text` or `symbol` (and its `size`) is
                        a legend lit from behind instead, the light in it.
                        `halo` n lets its glow reach n units (4)
  ports                 [x0, y0, x1, y1]: a USB-A socket in a chrome frame,
                        or {"box": [...], "kind": k, "led": colour}: kind
                        "dark" a USB-A socket in a dark square well, "cover"
                        one behind its sliding cover, "lid" that with
                        a lid as large as its well, "flap" a closed flap,
                        "c" a USB-C socket, "jack" and "gold jack" a small
                        and a large headphone socket ("brass jack": in pale
                        gold, "thin gold jack": in a thin bright ring),
                        "screw" one of the panel's screws, "steel screw" a
                        bright domed one, "door" a USB port's sliding door,
                        "hatch" one behind a flap with a thumb's notch, `foot`
                        mm of its well open under it, "flush lid" one behind a
                        lid level with the panel, "combo" an XLR and jack
                        socket, "latched combo" and "plain combo" a rounder
                        one with and without its latch, "dome" the black dome
                        round a status light, "dish" the round hollow a key
                        sits in; `led` a lamp bar under it
  strips                [x0, y0, x1, y1]: a touch strip
  deck_screens          {"box": [...], "size": [w, h], "deck": d}: the glass
                        of a deck's own display, w by h pixels, drawn by the
                        microcontroller whose MODEL_MCU row says `screen`;
                        dark until that chip has drawn; `turned` where the unit
                        has the panel in head down

A control is drawn by its shape and `kind`:
  rect/circle keys      art.py's key looks (src, ring, dome, loop, big,
                        chrome, call ...) and three more: `soft` (a backlit
                        rubber key with its label or `symbol`), `button` (the
                        same, round), `lens` (translucent, lit through its
                        whole face), `bright` (CUE/PLAY with a polished chrome
                        cap and its label in its colour) and `rubber` (a
                        performance pad lit in
                        its `color`), `window` (a pad with a square line of
                        light in it), `flat` (dark rubber, no lamp), `name` (dark
                        rubber, only its legend lights), `metal` (a small
                        spun-metal one), `lamp` (a round translucent key), `tag` (a cap whose name
                        lights), `sunk` (a small dome in a wide collar), `seek`
                        (a spun-metal search key, `amber_seek` with
                        amber icons), `spun` and `dark_spun`
                        (CUE/PLAY as one metal cap), `bezel` (a round dark key
                        in a raised grey bezel, its legend lit in its
                        colour), `silicone` (a pad or step key lit through
                        its whole face, brightest in the middle), `framed`
                        (a black window with the legend in a translucent
                        frame that lights), `capsule` (a small black oblong
                        dome with a line on it), `bare` (nothing drawn: the push of an
                        encoder that is drawn under it). `color` is a keys.py colour name or
                        [r, g, b]; `font` its label's size. A key with `rgb`
                        takes its light's colour from that role instead, as
                        the player sends it (a pad's three colour bytes).
                        `sub` [text, style, size, gap]: its secondary legend
                        printed gap mm (default 1) under it in a print
                        `needs` "NAME": a control that only acts in a start
                        with that option (an environment variable) at 1, and
                        is a still part in any other;
                        `tap` seconds: a click is held at least that long, so a
                        player that tells a short push from a long one by
                        time sees a short one however quick the click; a button
                        held longer is a long push.
                        style, a box or pill as wide as the key unless the
                        style gives a width (the SHIFT function).
                        `led` true: a dome or ring key whose lamp is not
                        known still has the LED in its middle, unlit.
                        `legend` "box": its label in an outline on it,
                        "plate" on a pale plate.
                        `flush` is a key of the chassis' own moulding set in
                        a black gap, only its legend lit (`flush_left`,
                        `flush_right`: that end round, `flush_pill`: both);
                        its `legend` also takes "corner" (the label at its
                        top left, "corner:n" n units in), "stadium" (a round-ended outline along
                        its edge), "raised" (a bar to feel) and
                        "under:start" (a second sign in an outline below,
                        "under:start:0.2" that share of its height from the
                        middle); `top` [r, g, b] a cap of another colour.
                        `bordered` is a dark key in a broad frame of light,
                        `well` a small one of those in a black collar
                        (`legend` "box": no light, its label in an outline),
                        `bowl` a round one in a wide gloss black bowl, a ring of light round it,
                        `disc` a flat round one with its LED in the middle, or its
                        label (`legend` "fit:w" w mm wide, "tail:n" its last word
                        n times as large, "lead:n" its lines n sizes apart,
                        "heavy" bolder, "ring:r" a ring of light r mm from its
                        middle), `gloss_disc` that with a glossy edge, `sunk_disc`
                        that small in a wide well, `round_lens` a round
                        `lens`, `ringed_dome` a glossy
                        dome in a broad ring of light, `light_bar` a round-ended
                        bar lit through its face, its `symbol` dark on it, `dish` a round one lit through its
                        face in a wide black dish,
                        `halo` a round one in a thin ring of light, `moat`
                        that deep in a wide black collar, `bead` a small glossy
                        one in a black gap (`top` the colour of the light on
                        it), its LED in its middle, `collar`
                        the black collar round a key drawn over it, `tile`
                        a dark key without a light, `cue_line` a HOT CUE key
                        with its line of light across the middle. `arch`
                        [cx, cy, inner, outer] bends a tile between two circles.
                        Kind `slide` is a slide switch: a dark slot and
                        its thumb at stop round(rest * (positions - 1)) of
                        its `positions` (2 or 3), along its long side;
                        `slide_framed` one in a raised frame, `slide_printed`
                        one in a printed outline, `slide_flush` that in a thin
                        dark edge, `slide_lever` a metal lever in a
                        round-ended slot, `slide_sunk` a small one with a
                        white line in a wide recess. `stud` is a small round
                        rubber key in a thin ring, `printed_ring` a round one
                        in a ring of print, `lamp_ring` a round lens in a
                        ring that glows with it, `lamp_dish` one in a black
                        dish, `lamp_cap` a round translucent cap (these two
                        take `top`, the colour of the light in their middle)
                        and `bevelled` a matte key with bevelled edges.
                        Kind `switch` is one in a raised collar, its thumb
                        `cap` [across, along] with a white line, `reach` mm
                        from the middle at its end stops; `legend` "pale"
                        gives it a light floor, "bare" no collar and a dark
                        line, "plain" that with the white one,
                        "lever" a metal bar leaning out of a round-ended
                        slot instead, `reach` mm to its tip.
  knob                  [cx, cy, r]: a knurled cap with a pointer, its scale
                        of dots; kind `color` is the large knurled chrome
                        one, `skirt` a black top in a bright silver skirt
                        (EQ, LEVEL), `grey` a grey cap (TRIM), `flat` a
                        plain scalloped black one, `capped` that under a
                        spun-metal top, `selector` a rotary switch's bar,
                        `dished selector` that in a dish with a raised edge,
                        `flat selector` a broad one on a plain disc.
                        `scalloped` is a fluted black cap in a skirt,
                        `faceted` that in spun black metal, `copper` that
                        with a copper ring, `ribbed` a finely ribbed one with
                        a dot for its pointer. `banded` is a notched black cap
                        in a smooth band, `bright banded` that in a bright
                        band, `grey banded` all grey, `lobed` a spun-metal
                        one with lobes and `ringed` a rotary switch's bar in
                        a round collar. `fluted` is a fluted cap on a wide
                        smooth skirt, `pale fluted` that in grey, `ringed
                        fluted` in a white skirt, `spun fluted` (`silver spun
                        fluted` a paler one, `bright spun fluted` in bright
                        metal) black flutes round spun metal, `banded fluted`
                        round a spun ring with a black top, `cupped` a cap in
                        a ring of finger hollows (`narrow cupped`, `pale
                        cupped`, and `broad cupped`, a wide one with many
                        small ones); `pointer` [r, g, b] is their line's
                        colour. `marks` says in words what is
                        printed round it: "ends", "middle", "dots" (or "dots:r",
                        r mm from its centre; "dot:r" their own radius,
                        "middle:r" and "ends:r" how far out those lines go
                        from its edge), and "arc"
                        or "arc:r", two arcs r mm out that widen to the ends.
                        `sweep` [from, to] is its travel in degrees from the
                        top, where it is not the -150 to 150 of a mixer's.
                        `center` true gives it a centre detent: it snaps to
                        its middle when moved near or across it. EQ, TRIM
                        and COLOR knobs have one unless it says false.
                        `reach` is how far from its centre its scale's dots
                        are; `scale` false leaves them out, for a knob whose
                        scale is printed as `rules`.
  fader                 its line and `cap` [across, along], kind `broad` one
                        with a heavy white line; `ticks` n lines
                        across it, `numbers` printed beside them from the 0
                        end; kind `tempo` is a tempo slider in the NXS2's
                        plate and cap, kind `pitch` a long thin one whose
                        plate a little wider than its `cap` (or `plate` mm
                        wide), a dotted scale with "0" at its left;
                        `scale_side` "left" prints a fader's numbers on
                        its left; kind `ruled` is a tempo slider in a sunk
                        plate (`plate` [width, above, below] its travel) with
                        `ticks` lines, dots from "−" over "0" to "+" at
                        its left; kind `sunk` one in a plain trough of the
                        chassis (`plate` as before), `ticks` dots each way
                        from "0"; `reach` how far a fader's lines go out.
                        Kind `bar` is a square-ended slot and a black cap
                        with a bright line, `bevelled` one whose cap slopes on all
                        four sides, `sloped` a flatter one with a broad white
                        line, `hollowed` a tall one hollowed for the thumb,
                        `pebble` one with a rounded cap
                        of the panel's colour; `plate` mm is how far their
                        slot runs past the travel, `cover` true a grey dust
                        cover in it. A ruled one with
                        `numbers` has those three signs instead of its dots.
  strip                 [x0, y0, x1, y1]: an upright touch strip, drawn by the
                        plate and leds it lies on; a drag moves the finger
  jog, encoder          [cx, cy, r]: the platter in its surround; the
                        rotary selector as the NXS2 draws it, r out to its
                        light ring, in a dark gloss dish (kind `chrome`: a
                        bright spun-metal one, `gloss` a blacker one) of `dish` mm radius if it
                        says (kind `knurled`: a chrome-skirted knob with a
                        fine-toothed edge, kind `machined`: a tall one of
                        dark metal and the shadow it casts, kind `black`: an endless knob with a chrome
                        top, `plain` an all-black one, `skirted` that in a
                        wide smooth skirt, `rimmed` a black spun top in a
                        bright fluted rim, its light ring lit if it has a
                        `ring`, `dark` the selector without its light ring,
                        `dusk` that with a dull dark top,
                        `copper`: a knurled copper collar round a black top,
                        `tall copper`: a higher one, `spun`: spun metal with
                        a ribbed edge, `scalloped`: as the knob, without a
                        pointer; `dish` [radius, half width] is a round pad
                        under it, cut off straight at its sides). A jog with
                        `display` shows its centre
                        display lit: `true` draws the NXS2's tick disc with a
                        pointer, `"screen"` a colour on-jog display (its
                        printed ring of mode labels, an artwork tile and a
                        pointer that turns with the platter counter).
                        `picture` says what a Linux player sends of that
                        display while it runs: `"panel"` the whole display
                        as it drew it, shown instead, `"art"` the track's
                        artwork, shown in the tile. `screen` is the
                        LCD's radius, a share of the jog's. One
                        with `ring` ("white" or "red") has a ring light.
                        A screen jog, or one with `dimples` n, has the newer
                        rim, the same wheel on every player that has it: a
                        black rubber band of n oval hollows (24) with `studs`
                        (3) small studs in each gap (`color` "pale": a grey one), round a platter with the
                        ring light at its edge. `platter` is that edge's
                        share of the radius (0.75) and `rim` the band's inner
                        edge (0.787); a wider space between them shows as a
                        plain grey collar. `dome` is a hollow's length as a
                        share of the band's width (0.81), `dome_aspect` its
                        width for its length (1.32). `edge` e is a silver
                        band round the outside, e of the radius wide; without
                        it there is a dark well. `platter_finish`: "vinyl",
                        "spun" (black), "matte", "graphite", "silver", "steel", "pale", "slate", "flat" (a
                        plain mid grey), "smooth" (moulded as the panel), "satin" (black under two
                        soft lights) or "gloss" (a black record).
                        `platter_light` [grey, ...] is what light a platter of
                        turned metal catches, in even steps clockwise from the
                        top (one grey: the same all over), `collar` the grey
                        of the collar round it. `knurl`
                        true makes the band diamond-knurled instead of
                        hollowed, "dark" a black knurled band, "pyramids"
                        one of small raised points, "swirl" grooves winding
                        inward, `dimples` of them. `surround` [[share, grey],
                        ...] are still rings round the band, from the outside
                        in, and `light_ring` [inner, outer] the one that
                        lights. `hub_rows` [[n, inner, outer, fill], ...] are
                        rows of n segments under the hub's glass, each filling
                        that share of its pitch, a row of 72 being 36 pairs.
                        Both light as the player's jog_lights says. `color`
                        "deep" and "dim" are blacker rubbers. `hub` is the radius of a
                        black disc in the platter's middle, which a tick
                        disc fills, `hub_ring` true a silver ring round it,
                        `hub_dots` [inner, outer] a printed ring of dots on it,
                        `hub_segments` [n, inner, outer] n unlit radial light
                        segments under it (a fourth value "pairs": in pairs of
                        parallel ones, which light where the player's
                        jog_lights says so). `gap` g is a plain black gap round the rim, g of the
                        radius, in place of the well, `color` "even" a rim the
                        light falls evenly on, `groove` the radius of a fine
                        line in the platter's top. `inlay` [inner, outer(, grey)] is an unlit
                        light ring let into the platter, shares of the radius.
Every knob and fader starts at `rest`, its share of its travel (0-1), drawn
and held there until it is moved, so it should be where the player's own
idle reading puts it; a double-click puts it back there. A control without
an `action` is drawn but does nothing: a part the player has but the face
does not drive yet.
"""

import enum
import importlib
import json
import math
import os
import re
from dataclasses import dataclass, field, replace

from app import controls as C
from launcher import units


class Shape(enum.Enum):
    """A console control's shape on the panel. Each value is the JSON key the
    face file carries its geometry under (`{"knob": [cx, cy, r]}`)."""
    RECT = "rect"
    CIRCLE = "circle"
    KNOB = "knob"
    FADER = "fader"
    JOG = "jog"
    ENCODER = "encoder"
    STRIP = "strip"


class LampLevel(enum.IntEnum):
    """A lamp's brightness, as the panel frame holds it in a 2-bit field:
    off, dim, or lit."""
    OFF = 0
    DIM = 1
    LIT = 2

# Face units a millimetre: a 320 mm chassis is 960 units wide.
UNITS_PER_MM = 3.0
SCREEN_WINDOW_W = 800           # points, a screen's window where the face does not say its pixels


def size_mm(face):
    """A face's width and height in millimetres."""
    return tuple(v / per_mm(face) for v in face.size)


def per_mm(face):
    """A face's units a millimetre."""
    return getattr(face, "per_mm", UNITS_PER_MM)


@dataclass
class FaceKey:
    name: str
    label: str
    rect: tuple | None = None
    circle: tuple | None = None
    off: int | None = None
    mask: int | None = None
    keycap: str = ""
    kind: str = "rect"              # art.py's key look
    color: str = ""                 # keys.py's colour name
    symbol: str = ""
    font: int = 9
    latch: bool = False
    lamp: object = None             # (byte, mask), (byte, mask, status page) or a LAMPS role
    dim: int = 0                    # the bits of the lamp's byte that say it is dim, while it is not lit
    level: int | None = None        # the report byte a knob sets to its position
    rgb: tuple = ()                 # (byte, mask, colour), a lamp per colour
    sent: tuple = ()                # the first of the three bytes of the colour the player sends it, and their full value
    action: str = ""                # the action whose bit it sends, where the face names those
    lever: str = ""                 # the lever this is a throw of

    @property
    def wired(self):
        return self.off is not None

    @property
    def look(self):
        return C.look_for(self.action) if self.action else C.LIVE if self.wired else C.INERT

    def hit(self, x, y):
        if self.circle:
            cx, cy, r = self.circle
            return (x - cx) ** 2 + (y - cy) ** 2 <= r * r
        x0, y0, x1, y1 = self.rect
        return x0 <= x <= x1 and y0 <= y <= y1

    def datagram(self, op):
        return f"0x{self.off:02x}:{self.mask}:0:{op}"


@dataclass(kw_only=True)
class Face:
    title: str
    size: tuple
    panel: tuple = ()
    screen: tuple
    needle: tuple | None = None     # the needle search strip, where the player has one
    rotary: tuple
    rotary_radius: float
    rotary_reach: float = 0.0       # how far past its radius the selector is grabbed
    rotary_off: int | None = None   # the report byte the selector counts in, where it is known
    jog: tuple
    platter_radius: float
    slider: tuple                   # x, top and bottom of the cap's travel, cap w, h
    slider_frame: tuple | None = None   # the box the slider is grabbed in, where it is more than its cap's
    keys: list
    lcd_black: bool = False         # the LCD is black until its first picture, not the drawn glass
    lamps: dict = field(default_factory=dict)   # role -> (byte, mask), where its keys' lamps are roles
    dims: dict = field(default_factory=dict)    # the same of their dim level, for the lamps that have one
    slots: list = ()                # recesses: the USB port, the SD slot
    printed: list = ()              # x, y, text, size
    pills: list = ()                # x, y, text
    badges: list = ()               # x, y, text, colour name, lamp (byte, mask[, page]), its role or None
    frames: list = ()               # x, y, text
    rules: list = ()                # polylines
    standby: tuple | None = None    # the standby lamp
    touch: tuple | None = None      # the LCD's touch coordinate space, pixels
    touch_via: str = ""             # "panel": the panel MCU digitises it; "vnc": the display board's pointer
    usb_label: tuple | None = None  # the USB port's rating (text, y), where the NXS2's position is not the player's
    name_at: tuple | None = None    # x, y and width of the model name, where it sits on the panel
    slider_pad: tuple | None = None # the slider plate's margin above and below its scale
    zero_mark: bool = True          # the lamp at the slider's centre
    standby_icon: tuple = (-18.0, -29.0)    # the power symbol, from the standby lamp
    frame: tuple | None = None      # the LCD's pixels as the board draws them
    jog_counter: dict | None = None # the platter's report scale, where the jog counter has been measured
    needle_report: dict | None = None   # how the needle search strip reports, where it is known
    slider_off: int | None = None   # the report byte of the tempo slider's position, where it has been measured
    slider_bits: int = 16           # that position's width: a word, or the 7 bits of the NXS2's
    slider_invert: bool = False     # the slider's word falls as it moves towards '+'
    jog_display: object = ""        # the jog's own display: its decoder, "module.Class", or its bytes in MAIN's frame, {"at": n}
    jog_pointer: tuple | None = None    # that display's pointer in MAIN's frame, where its art turns one: byte, steps
    jog_ring: int | None = None     # the byte of the jog's ring light in MAIN's frame, where it has one
    jog_ring_bits: tuple = (2, 0)   # the lowest bit of its white level and of its red one, two bits each
    art: str = ""                   # what draws a chassis drawn its own way, "module.Class"
    display: str = ""               # the screen drawn from MAIN's panel frame, "module.Class", where there is no framebuffer
    look: object = None             # its Console, where the file has a `look`
    draw: dict = field(default_factory=dict)    # numbers and colours its art class draws from, where the file has a `draw`
    link: str = "panel"             # "panel": keys and lamps on its panel port; "relay": over the panel relay
    window_title: str = ""          # what its window is called, where it is not the title
    dock: str = ""                  # its panel of large screens beside the faces, "module.Class", where it has one
    per_mm: float = UNITS_PER_MM    # its units a millimetre

    @property
    def lcd(self):
        return _fit(self.screen, self.frame)

    @property
    def touch_screen(self):
        return bool(self.touch)

    @property
    def window_size(self):
        return _window_size(self)

    @property
    def jog_mode_box(self):
        """The dark plate behind the JOG MODE key and its VINYL/CDJ lamps."""
        x0, y0, x1, y1 = self.key_named("JOG MODE").rect
        return x0 - 61, y0 - 8.5, x1 + 10, y1 + 8.5

    def key_named(self, name):
        return next(k for k in self.keys if k.name == name)

    def lamp_bits(self, lamp):
        """Where in MAIN's frame the lamp of a key or badge is, (byte, mask[, page]), or None."""
        return self.lamps.get(lamp, lamp) or None

    def dim_bits(self, key):
        """The same of a key's dim level."""
        if self.lamps:
            return self.dims.get(key.lamp)
        return (key.lamp[0], key.dim, *key.lamp[2:]) if key.dim else None

    def has_key(self, name):
        return any(k.name == name for k in self.keys)

    def turn_datagram(self, detents):
        return f"0x{self.rotary_off:02x}:{int(detents)}:0:rot" if self.rotary_off is not None else None


@dataclass
class Control:
    """One control of a console face. `at` is a key's rect, the centre and
    radius of a round key, knob, jog or encoder, or a fader's line from its 0
    end to its full one."""
    action: str
    deck: int
    shape: "Shape"
    at: tuple
    label: str = ""
    kind: str = "rect"              # art.py's key look
    color: str = ""
    symbol: str = ""
    font: int = 9
    lamp: str = ""                  # the player's LAMPS role that lights it
    rest: float = 0.0               # a level's share of its travel until it is moved: the idle frame's
    cap: tuple = (10.0, 6.0)        # a fader cap's width across its line and length along it
    ticks: int = 0                  # a fader's scale lines
    numbers: tuple = ()             # printed beside them, from the 0 end
    ring: str = ""                  # a jog's ring light, lit: white or red
    display: object = False         # a jog's centre display: True (tick disc) or "screen" (LCD)
    picture: str = ""               # what the player sends of a screen jog: "panel" or "art"
    screen: float = 0.0             # a screen jog's LCD window, a share of its radius
    rgb: str = ""                   # the role whose colour bytes light a key
    center: bool = False            # a knob or fader that snaps to its middle
    dimples: int = 0                # a jog rim's domes, where it is the newer rim
    platter: float = 0.0            # the newer rim's platter edge, a share of its radius
    rim: float = 0.0                # its rubber band's inner edge, a share of its radius
    dome: float = 0.81              # its hollows' length, a share of the band's width
    dome_aspect: float = 1.32       # a hollow's width across the rim over its length along a radius
    studs: int = 3                  # small studs in each gap between two hollows
    platter_finish: str = ""        # the platter's top, one of console_art.PLATTERS: vinyl unless it says
    platter_light: tuple = ()       # its greys clockwise from the top, where it is not the finish's own even one
    collar: int = 0                 # the grey of the collar round it, where it is not the usual one
    hub: float = 0.0                # a black disc in the platter's middle, a share of the radius
    hub_ring: bool = False          # a silver ring round it
    hub_dots: tuple = ()            # a ring of dots printed on it, its inner and outer share of the radius
    hub_segments: tuple = ()        # unlit light segments under it: their count, inner and outer share, "pairs"
    gap: float = 0.0                # a plain black gap round the rim in place of its well, a share of the radius
    groove: float = 0.0             # a fine line turned in the platter's top, a share of the radius
    inlay: tuple = ()               # an unlit light ring let into the platter, its inner and outer share
    knurl: object = False           # the rim's band diamond-knurled instead of its hollows; "dark" a black one,
                                    # "pyramids" one of small raised points
    edge: float = 0.0               # a silver outer band round the rim, a share of its radius
    group: str = ""                 # keys of which the face lights the one last chosen, while no lamp frame does
    sub: tuple = ()                 # the legend printed under it: text, style, size, gap
    legend: str = ""                # "box": its own label in a printed outline on it
    positions: int = 0              # a slide switch's stops; its thumb rests at `rest` of them
    cover: bool = False             # a fader's slot has a grey dust cover
    plate: object = 0.0             # a pitch slider's plate width, where it is not its cap's, or a ruled
                                    # one's width and its reach above and below the travel
    reach: float = 0.0              # how far a fader's scale lines go out, where not by its cap, or a knob's dots
    scale: bool = True              # a knob's scale of dots
    led: bool = False               # a dome or ring key has an LED in its middle, whatever lights it
    scale_side: str = ""            # "left": a fader's numbers on its left
    sweep: tuple = ()               # a knob's first and last angle, degrees from the top
    dish: object = 0.0              # a rotary selector's dish radius, where it is not the NXS2's, or the
                                    # radius and half width of the pad a copper one stands on
    pointer: tuple = ()             # the colour of a fluted knob's line, where it is not white
    marks: str = ""                 # the print round a knob, in words, where it is not a mixer's
    top: tuple = ()                 # a flush key's own colour, where it is not the panel's
    arch: tuple = ()                # an arched key's circles: their centre, inner and outer radius
    clear: bool = False             # its light's colour shows only while the lamp is on
    surround: tuple = ()            # a jog's still rings, (share of its radius, grey) from the outside in
    hub_rows: tuple = ()            # light segments under its hub: (count, inner and outer share, fill) a row
    light_ring: tuple = ()          # the ring in its surround that lights, its inner and outer share
    tap: float = 0.0                # a key's shortest push, seconds: a click is held this long

    @property
    def name(self):
        return f"{self.action} {self.deck}"

    @property
    def rect(self):
        return self.at if self.shape == Shape.RECT else None

    @property
    def circle(self):
        return self.at if self.shape not in (Shape.RECT, Shape.FADER, Shape.STRIP) else None

    def hit(self, x, y):
        if self.shape == Shape.FADER:
            along, across, length = self._on_line(x, y)
            reach = self.cap[0] / 2
            return across <= reach and -reach <= along <= length + reach
        if self.shape in (Shape.RECT, Shape.STRIP):
            x0, y0, x1, y1 = self.at
            return x0 <= x <= x1 and y0 <= y <= y1
        cx, cy, r = self.at
        return (x - cx) ** 2 + (y - cy) ** 2 <= r * r

    def share(self, x, y):
        """A fader's or slide switch's share of its travel at (x, y), 0 to 1, or
        how far up a touch strip that is, or along one that lies flat."""
        if self.shape == Shape.STRIP:
            left, top, right, foot = self.at
            along = (x - left) / (right - left) if right - left > foot - top else (foot - y) / (foot - top)
            return min(1.0, max(0.0, along))
        if self.shape == Shape.RECT:
            x0, y0, x1, y1 = self.at
            along = (x - x0) / (x1 - x0) if x1 - x0 > y1 - y0 else (y - y0) / (y1 - y0)
            return min(1.0, max(0.0, along))
        along, _, length = self._on_line(x, y)
        return min(1.0, max(0.0, along / length))

    def _on_line(self, x, y):
        """How far (x, y) is along a fader's line and away from it, and its length."""
        x0, y0, x1, y1 = self.at
        dx, dy = x1 - x0, y1 - y0
        length = (dx * dx + dy * dy) ** 0.5
        return (((x - x0) * dx + (y - y0) * dy) / length, abs((x - x0) * dy - (y - y0) * dx) / length, length)


@dataclass
class Meter:
    box: tuple
    segments: int
    level: str = ""                 # the role whose reading lights it
    deck: int = 1
    split: tuple = ()               # green, amber and red segments, bottom up
    colors: tuple = ()              # those three's colours, where they are others
    gap: float = 0.0                # the space at each end of a segment, a share of its pitch
    window: tuple = ()              # how far its black window goes past them, across and along
    bars: int = 1                   # the bars side by side along the scale that are one segment
    round: bool = False             # its segments and its window round-ended
    beads: bool = False             # round LEDs, in a window with round ends


@dataclass
class Port:
    box: tuple
    kind: str = "a"                 # a: USB-A in chrome; dark: USB-A in a dark well; cover: behind a cover;
                                    # flap: a closed flap; c: USB-C; jack, gold jack, brass jack: headphones;
                                    # screw: a screw; combo: XLR and jack; dome: round a status light
    led: str = ""                   # the colour of the lamp bar under it
    foot: float = 0.0               # how much of a hatch lies open under its flap


@dataclass
class Led:
    at: tuple                       # a circle (cx, cy, r) or a box
    color: object
    lamp: str = ""                  # the role whose level lights it
    deck: int = 1
    rest: "LampLevel" = LampLevel.OFF   # the level it shows until the player says otherwise
    text: str = ""                  # a legend lit from behind, in the middle of its box
    size: float = 9
    symbol: str = ""                # a drawn glyph instead of the legend
    halo: float = 4                 # how far its glow is drawn


@dataclass
class DeckScreen:
    box: tuple
    size: tuple                     # its LCD's pixels
    deck: int = 1
    turned: bool = False            # the panel is in head down


@dataclass
class Console:
    title: str
    size: tuple
    screen: tuple
    touch: tuple                    # the screen's pointer space, pixels
    actions: str                    # the player whose actions module the controls name
    tag: str                        # the panel port's deck tags: <tag>1 left, <tag>2 right
    controls: list
    plates: list                    # box, material, radius, its own light
    printed: list                   # x, y, text, size, style
    rules: list                     # polyline, width
    parts: list = ()                # controls drawn but not driven
    bezel: object = 12.0            # or a bevel's (left, top, right, bottom)
    glass: object = False           # "bare": with no frame of its own
    undimmed: bool = False          # the controls without a known signal are not drawn darker
    glare: bool = True              # gloss plates show a reflection
    sections: list = ()             # box, title, size, kind
    pills: list = ()                # x, y, text, size
    frames: list = ()               # x, y, text, size
    recesses: list = ()             # box, kind
    meters: list = ()               # Meter
    leds: list = ()                 # Led
    ports: list = ()
    strips: list = ()
    deck_screens: list = ()         # DeckScreen
    name: tuple | None = None       # x, y, size
    font: str = ""                  # "narrow": the condensed cut, "bold": all bold, "plain": no letter spacing,
                                    # "heros": TeX Gyre Heros
    ink: tuple = ()                 # the print's colour, where it is not the NXS2's
    light: tuple = ()               # where the plates' light falls from, and its reach
    deck_label: tuple | None = None # a one-deck look's: x, y, size of the deck's number
    foot: tuple = ()                # a one-deck look's: left, right and top of the gap between its feet
    feels: bool = True              # its screen is a touch screen
    fill: bool = False              # the picture fills the glass, its panel's pixels not being square
    shapes: list = ()               # plates that are not boxes: polygon, material
    cuts: list = ()                 # polygons of the background cut out of the plates: a sloping side
    rails: list = ()                # rounded front edges, four corners each
    inked: list = ()                # (polygon, colour): the widening arcs among the rules that have an ink of their own
    arrows: list = ()               # polygons in the print's ink: the arrowheads of the arcs among the rules, and the fills
    display: str = ""               # what stands in for a screen without a framebuffer, "module.Class"
    tint: tuple = ()                # the colour the chassis is moulded in, where it is not black
    art: str = ""                   # the ConsoleArt that draws it, "module.Class", where it has parts of its own

    # As Face's, the same for every console.
    link = "relay"
    window_title = dock = ""

    @property
    def frame(self):
        return self.touch

    @property
    def lcd(self):
        return self.screen if self.fill else _fit(self.screen, self.frame)

    @property
    def touch_screen(self):
        return self.feels and bool(self.touch) and not self.display

    @property
    def window_size(self):
        return _window_size(self)


def _window_size(face):
    """The size, in points, a window of the face's screen opens at: the screen's
    own pixels, in the shape it has on the face, and a small one enlarged."""
    x0, y0, x1, y1 = face.lcd
    shape = (x1 - x0) / (y1 - y0)
    w = face.frame[0] if face.frame else SCREEN_WINDOW_W
    if w < SCREEN_WINDOW_W / 2:
        w *= math.ceil(SCREEN_WINDOW_W / 2 / w)
    h = w / shape
    if face.frame and abs(h * face.frame[0] / w - face.frame[1]) < 1:
        h = face.frame[1] * w / face.frame[0]   # exactly, without the face's rounding
    return round(w), round(h)


def _fit(screen, frame):
    """The part of `screen` the frame fills: the frame's own aspect, centred,
    with the bezel's black around it."""
    x0, y0, x1, y1 = screen
    if not frame:
        return screen
    w, h = x1 - x0, y1 - y0
    fw, fh = frame
    if w * fh == h * fw:
        return screen
    if w * fh > h * fw:
        w = h * fw / fh
    else:
        h = w * fh / fw
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2


def _read(model):
    with open(os.path.join(units.folder(model), "face.json"), encoding="utf-8") as f:
        return json.load(f)


def _names():
    return [m for m in units.every() if os.path.isfile(os.path.join(units.folder(m), "face.json"))]


def models():
    """Every player and mixer with a face."""
    return _names()


def available():
    """The one-deck faces."""
    return [m for m in _names() if "controls" not in _read(m)]


def consoles():
    """The faces of the players with more than one deck in them."""
    return [m for m in _names() if "controls" in _read(m)]


def _units(values):
    return tuple(v * UNITS_PER_MM for v in values)


# The knobs with a centre detent on the hardware, by action: the channel and
# master EQs, TRIM and COLOR.
CENTRED_KNOB = re.compile(r"_(eq_(hi|mid|low)|trim|color)$")


def _control(c):
    shape = next(s for s in Shape if s.value in c)
    centred = shape == Shape.KNOB and bool(CENTRED_KNOB.search(c.get("action", "")))
    kind = c.get("kind", "rect" if shape in (Shape.RECT, Shape.CIRCLE) else "")
    return Control(c.get("action", ""), c.get("deck", 1), shape, _units(c[shape.value]), label=c.get("label", ""),
                   kind=kind, color=c.get("color", ""), symbol=c.get("symbol", ""),
                   font=c.get("font", 9), lamp=c.get("lamp", ""), rest=c.get("rest", 0.0),
                   cap=_units(c.get("cap", Control.cap)), ticks=c.get("ticks", 0),
                   numbers=tuple(c.get("numbers", ())), ring=c.get("ring", ""),
                   display=c.get("display", False), cover=c.get("cover", False), picture=c.get("picture", ""), screen=c.get("screen", 0.0), rgb=c.get("rgb", ""), center=c.get("center", centred),
                   dimples=c.get("dimples", 0), platter=c.get("platter", 0.0),
                   rim=c.get("rim", 0.0), dome=c.get("dome", Control.dome),
                   dome_aspect=c.get("dome_aspect", Control.dome_aspect), studs=c.get("studs", Control.studs),
                   platter_finish=c.get("platter_finish", ""),
                   platter_light=tuple(c.get("platter_light", ())), collar=c.get("collar", 0),
                   hub=c.get("hub", 0.0), hub_ring=c.get("hub_ring", False),
                   hub_dots=tuple(c.get("hub_dots", ())), hub_segments=tuple(c.get("hub_segments", ())),
                   gap=c.get("gap", 0.0), groove=c.get("groove", 0.0),
                   inlay=tuple(c.get("inlay", ())),
                   knurl=c.get("knurl", False), edge=c.get("edge", 0.0),
                   group=c.get("group", ""), sub=_sub(c.get("sub")),
                   legend=c.get("legend", ""), positions=c.get("positions", 0),
                   plate=_units(c["plate"]) if isinstance(c.get("plate"), list) else c.get("plate", 0) * UNITS_PER_MM,
                   reach=c.get("reach", 0) * UNITS_PER_MM, scale=c.get("scale", True), led=c.get("led", False),
                   scale_side=c.get("scale_side", ""),
                   sweep=tuple(c.get("sweep", ())),
                   dish=_units(c["dish"]) if isinstance(c.get("dish"), list) else c.get("dish", 0) * UNITS_PER_MM,
                   pointer=tuple(c.get("pointer", ())), marks=c.get("marks", ""), top=tuple(c.get("top", ())), arch=_units(c.get("arch", ())),
                   clear=c.get("clear", False), surround=tuple(map(tuple, c.get("surround", ()))),
                   hub_rows=tuple(map(tuple, c.get("hub_rows", ()))),
                   light_ring=tuple(c.get("light_ring", ())), tap=c.get("tap", 0.0))


def _sub(s):
    return (s[0], s[1] if len(s) > 1 else "", s[2] if len(s) > 2 else 6,
            (s[3] if len(s) > 3 else 1) * UNITS_PER_MM) if s else ()


def _plate(p):
    if isinstance(p, dict):
        return (_units(p["box"]), p.get("material", "matte"), p.get("radius", 3) * UNITS_PER_MM,
                _units(p.get("light", ())))
    return _units(p), "matte", 3 * UNITS_PER_MM, ()


def _arc(cx, cy, r, start, end):
    """The points of an arc, in degrees clockwise from the top."""
    n = max(2, round(abs(end - start) / 3))
    turns = [math.radians(start + (end - start) * i / n) for i in range(n + 1)]
    return [(cx + r * math.sin(a), cy - r * math.cos(a)) for a in turns]


def _neck(r, start, end, length):
    """Where on an arc of radius r an arrowhead `length` long that ends it begins."""
    return end + math.copysign(math.degrees(length / r), start - end)


def _rule(r):
    if isinstance(r, dict):
        if "arrow" in r:
            cx, cy, radius, start, end = r["arc"]
            line = _arc(cx, cy, radius, start, _neck(radius, start, end, r["arrow"]))
        else:
            line = r["line"] if "line" in r else _arc(*r.get("arc") or (*r["circle"], 0, 360))
        return [_units(pt) for pt in line], r["width"] * UNITS_PER_MM, tuple(r.get("ink", ()))
    return [_units(pt) for pt in r], 1, ()


def _tapered(cx, cy, r, start, end, width, taper):
    """An arc `width` wide where it starts that comes to be `taper` [r, width]."""
    n = 60
    edges = []
    for side in (-0.5, 0.5):
        near, far = r + side * width, taper[0] + side * taper[1]
        edges.append([_arc(cx, cy, near + (far - near) * i / n, at, at)[0]
                      for i, at in ((i, start + (end - start) * i / n) for i in range(n + 1))])
    return [_units(pt) for pt in (*edges[0], *edges[1][::-1])]


def _arrowhead(cx, cy, r, start, end, length):
    """The half arrowhead that ends an arc: its inner side follows the arc to
    the tip, its barb stands out from it."""
    neck = _neck(r, start, end, length)
    barb = _arc(cx, cy, r + length * 0.17, neck + (neck - end) * 0.1, neck)[0]
    return [_units(pt) for pt in (barb, *_arc(cx, cy, r - length * 0.02, neck, end))]


def _name_or_rgb(c):
    return c if isinstance(c, str) else tuple(c)


def _meter(m):
    if isinstance(m, dict):
        return Meter(_units(m["box"]), m["segments"], m.get("level", ""), m.get("deck", 1),
                     tuple(m.get("split", ())), tuple(map(_name_or_rgb, m.get("colors", ()))), m.get("gap", 0.0),
                     _units(m.get("window", ())), m.get("bars", 1), m.get("round", False), m.get("beads", False))
    return Meter(_units(m[:4]), m[4])


def _port(p):
    if isinstance(p, dict):
        return Port(_units(p["box"]), p.get("kind", "a"), p.get("led", ""), p.get("foot", 0) * UNITS_PER_MM)
    return Port(_units(p))


def _word(t, size=7.5):
    return _units(t[:2]) + (t[2], t[3] if len(t) > 3 else size)


def extent(c):
    """The box a control covers on the panel (a fader's: its line)."""
    if c.shape in (Shape.RECT, Shape.FADER, Shape.STRIP):
        x0, y0, x1, y1 = c.at
        return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
    cx, cy, r = c.at
    return cx - r, cy - r, cx + r, cy + r


def _recess(r, controls):
    named = {c.name: c for c in controls}
    boxes = [extent(named[n]) for n in r["around"]]
    m = r.get("margin", 2.5) * UNITS_PER_MM
    return ((min(b[0] for b in boxes) - m, min(b[1] for b in boxes) - m,
             max(b[2] for b in boxes) + m, max(b[3] for b in boxes) + m), r.get("kind", "stadium"))


def _acts(c):
    """Whether a control does something in this start: `needs` names the
    option, an environment variable set to 1, that runs what it works on."""
    return "needs" not in c or os.environ.get(c["needs"]) == "1"


def _load_console(d, model=""):
    controls = [_control(c if _acts(c) else {**c, "action": ""}) for c in d["controls"]]
    return Console(
        title=d["title"], size=_units(d["size"]), screen=_units(d.get("screen", (0, 0, 0, 0))),
        touch=tuple(d["touch"]["size"]) if "screen" in d else (),
        display=_own(model, d.get("display", "")) if model else "",
        actions=d["actions"], tag=d["tag"], controls=[c for c in controls if c.action],
        parts=[c for c in controls if not c.action],
        plates=[_plate(p) for p in d.get("plates", [])],
        printed=[_units(t[:2]) + (t[2], t[3], t[4] if len(t) > 4 else "") for t in d.get("print", [])],
        rules=[_rule(r) for r in d.get("rules", []) if not (isinstance(r, dict) and "taper" in r)],
        inked=[(_tapered(*r["arc"], r["width"], r["taper"]), tuple(r["ink"])) for r in d.get("rules", [])
               if isinstance(r, dict) and "taper" in r and "ink" in r],
        arrows=[_arrowhead(*r["arc"], r["arrow"]) for r in d.get("rules", []) if isinstance(r, dict) and "arrow" in r]
        + [_tapered(*r["arc"], r["width"], r["taper"]) for r in d.get("rules", []) if isinstance(r, dict) and "taper" in r and "ink" not in r]
        + [[_units(pt) for pt in poly] for poly in d.get("fills", [])],
        bezel=_units(d["bezel"]) if isinstance(d.get("bezel"), list) else d.get("bezel", 4) * UNITS_PER_MM, glass=d.get("glass", False), glare=d.get("glare", True),
        undimmed=d.get("undimmed", False),
        sections=[(_units(s["box"]), s.get("title", ""), s.get("size", 7), s.get("kind", "outline"))
                  for s in d.get("sections", [])],
        pills=[_word(t) for t in d.get("pills", [])], frames=[_word(t) for t in d.get("frames", [])],
        recesses=[_recess(r, controls) for r in d.get("recesses", [])],
        meters=[_meter(m) for m in d.get("meters", [])],
        leds=[Led(_units(e.get("circle") or e["rect"]), e.get("color", "white"), e.get("lamp", ""),
                  e.get("deck", 1), LampLevel(e.get("rest", 0)), e.get("text", ""), e.get("size", Led.size),
                  e.get("symbol", ""), e.get("halo", Led.halo))
              for e in d.get("leds", [])],
        ports=[_port(p) for p in d.get("ports", [])], strips=[_units(box) for box in d.get("strips", [])],
        deck_screens=[DeckScreen(_units(s["box"]), tuple(s["size"]), s.get("deck", 1), s.get("turned", False)) for s in d.get("deck_screens", [])],
        name=_units(d["name"][:2]) + (d["name"][2],) if "name" in d else None, font=d.get("font", ""),
        rails=[tuple(_units(pt) for pt in quad) for quad in d.get("rails", [])],
        ink=tuple(d.get("ink", ())), tint=tuple(d.get("tint", ())), art="app." + d["art"] if d.get("art") else "", light=_units(d.get("light", ())),
        deck_label=_units(d["deck_label"][:2]) + (d["deck_label"][2],) if "deck_label" in d else None,
        foot=_units(d.get("foot", ())), fill=d.get("touch", {}).get("fill", False),
        feels=d.get("touch", {}).get("screen", True),
        shapes=[([_units(pt) for pt in s["poly"]], s.get("material", "matte")) for s in d.get("shapes", [])],
        cuts=[tuple(_units(pt) for pt in poly) for poly in d.get("cuts", [])])


def _load_look(d):
    """The Console a one-deck face with a `look` is drawn as: its jog, tempo
    slider and selector in that order, everything else in its still parts."""
    look, jog, slider, rotary = d["look"], d["jog"], d["slider"], d["rotary"]
    moving = [{"action": "jog", "jog": jog["center"] + [jog["radius"]], **look["jog"]},
              {"action": "tempo", "fader": [slider["x"], slider["top"], slider["x"], slider["bottom"]],
               "cap": slider["cap"], **look["slider"]},
              {"action": "select", "encoder": rotary["center"] + [rotary["radius"]], **look["selector"]}]
    keys = [{"action": k["name"], **{shape: k[shape] for shape in ("rect", "circle") if shape in k}} for k in d["keys"]]
    console = _load_console({**d, **look, "actions": "", "tag": "", "touch": {"size": ()},
                             "controls": moving + keys})
    return replace(console, controls=console.controls[:3])


def _needle_report(n):
    if not n:
        return None
    return {"touch": (int(n["touch"][0], 16), n["touch"][1]), "hi": int(n["hi"], 16),
            "lo": int(n["lo"], 16), "max": n["max"]}


def _own(model, ref):
    return "%s.%s" % (units.package(model), ref) if ref else ""


def _lamp(lamp):
    return (int(lamp[0], 16), *lamp[1:]) if isinstance(lamp, list) else lamp


def _bit(k):
    """The report byte and mask a key sends."""
    if "action" in k:
        action = C.A.resolve(k["action"])
        return action.off, action.mask
    return int(k["off"], 16) if k.get("off") else None, k.get("mask")


def load(model):
    d = _read(model)
    if "controls" in d:
        return _load_console(d, model)
    keys = [FaceKey(k["name"], k["label"],
                    rect=_units(k["rect"]) if "rect" in k else None,
                    circle=_units(k["circle"]) if "circle" in k else None,
                    off=_bit(k)[0], mask=_bit(k)[1], action=k.get("action", ""), lever=k.get("lever", ""),
                    keycap=k.get("keycap", ""), kind=k.get("kind", "rect"), color=k.get("color", ""),
                    symbol=k.get("symbol", ""), font=k.get("font", 9), latch=k.get("latch", False),
                    lamp=_lamp(k.get("lamp")), dim=k.get("dim", 0),
                    level=int(k["level"], 16) if k.get("level") else None,
                    sent=C.A.LAMP_COLOURS[k["rgb"]] if isinstance(k.get("rgb"), str) else (),
                    rgb=() if isinstance(k.get("rgb"), str) else
                    tuple((int(off, 16), mask, tuple(color)) for off, mask, color in k.get("rgb", ())))
            for k in d["keys"]]
    roles = any(isinstance(k.lamp, str) for k in keys)
    r, jog, sl, touch = d["rotary"], d["jog"], d["slider"], d.get("touch")
    ring = jog.get("ring")
    ring = ring if isinstance(ring, dict) else {"at": ring}
    return Face(
        title=d["title"], art=_own(model, d.get("art", "")) or ("app.deck_art.DeckArt" if "look" in d else ""),
        window_title=d.get("window_title", ""), link=d.get("link", Face.link), dock=_own(model, d.get("dock", "")),
        lamps=C.A.LAMPS if roles else {}, dims=C.A.DIM_LAMPS if roles else {}, lcd_black=d.get("screen_black", False),
        look=_load_look(d) if "look" in d else None, size=_units(d["size"]), panel=_units(d["panel"]), screen=_units(d["screen"]),
        needle=_units(d["needle"]) if d.get("needle") else None,
        needle_report=_needle_report(d.get("needle_report")),
        rotary=_units(r["center"]), rotary_radius=r["radius"] * UNITS_PER_MM,
        rotary_reach=r.get("reach", 0) * UNITS_PER_MM,
        rotary_off=int(r["turn_off"], 16) if "turn_off" in r else None,
        jog=_units(jog["center"] + [jog["radius"]]), platter_radius=jog["platter"] * UNITS_PER_MM,
        jog_counter=jog.get("counter"),
        jog_display=jog["display"] if isinstance(jog.get("display"), dict) else _own(model, jog.get("display", "")),
        jog_pointer=tuple(jog["pointer"]) if "pointer" in jog else None,
        jog_ring=ring["at"], jog_ring_bits=(ring.get("white", 2), ring.get("red", 0)),
        display=_own(model, d.get("display", "")), draw=d.get("draw", {}),
        slider=_units([sl["x"], sl["top"], sl["bottom"]] + sl["cap"]),
        slider_pad=_units(sl["pad"]) if "pad" in sl else None, zero_mark=sl.get("zero_mark", True),
        slider_off=int(sl["report"], 16) if "report" in sl else None,
        slider_invert=bool(sl.get("invert", False)), slider_bits=sl.get("bits", Face.slider_bits),
        slider_frame=_units(sl["grab"]) if "grab" in sl else None,
        keys=keys,
        slots=[_units(box) for box in d["slots"]],
        printed=[_units(t[:2]) + (t[2], t[3]) for t in d["print"]],
        pills=[_units(t[:2]) + (t[2],) for t in d["pills"]],
        badges=[_units(t[:2]) + (t[2], t[3], _lamp(t[4]) if len(t) > 4 else None)
                for t in d["badges"]],
        frames=[_units(t[:2]) + (t[2],) for t in d["frames"]],
        rules=[_rule(line)[0] for line in d["rules"]],
        standby=_units(d["standby"]) if d.get("standby") else None,
        touch=tuple(touch["size"]) if touch else None, touch_via=touch["via"] if touch else "",
        usb_label=(d["usb_label"]["text"], d["usb_label"]["y"] * UNITS_PER_MM) if "usb_label" in d else None,
        name_at=_units(d["name"]) if d.get("name") else None,
        standby_icon=_units(d["standby_icon"]) if "standby_icon" in d else Face.standby_icon,
        frame=tuple(d["frame"]) if "frame" in d else tuple(touch["size"]) if touch else None)


def named(ref):
    """What a face names as "module.name", from its own folder."""
    module, _, name = ref.rpartition(".")
    return getattr(importlib.import_module(module), name)
