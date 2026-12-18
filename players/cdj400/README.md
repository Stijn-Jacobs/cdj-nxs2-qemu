# CDJ-400 faceplate and display

- `faceplate.svg` depicts the standard silver CDJ-400 with a blank VFD
  window, an unbranded lower panel and no Compact Disc logo (the face art
  draws no logos). Button groups use `data-control`
  values matching the control names in `face.json`.
- `face.json` records the deck geometry in millimetres from the upper-left
  corner. The major controls are scaled from the service manual's top view.
- `display.svg` shows the DEL1064 VFD with the BUBBLE-HOLD playback sample
  from the product photo. Its 800 × 320 view box fits the 84 × 33.6 mm
  `screen` rectangle in `face.json` at (67, 25.6). IDs identify the digits,
  annunciators, 32 playing-address bars, and 12 text cells. Within a group,
  `data-segment`, `data-half`, and `data-dot` identify individual elements.
  Numeric and matrix indices run left to right, and dot coordinates are
  one-based row and column.

The app loads these files: `app/svgart.py` and `CDJ400Art` in `art.py`
draw `faceplate.svg` (rotating both the outer grip ring and the inner platter
assembly together, plus lighting button lamps, standalone status/touch
indicators, and the 24-LED jog rotary ring from `tx[108..113]`), and
`Vfd400` in `vfd.py` lights `display.svg` from the panel TX frame.

References include the CDJ-400 service manual RRV3679 (printed pages 25–26)
for control geometry and VFD segments, and photos for finishes, legends,
and illumination. [Product photo](https://img.audiofanzine.com/images/u/product/normal/pioneer-cdj-400-64165.png)
and [overhead photo](https://ec.treasure-f.com/item/1006621023915006).
