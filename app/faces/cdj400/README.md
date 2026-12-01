# CDJ-400 faceplate draft

- `faceplate.svg` is the deck artwork with a blank display window. Button
  groups use `data-control` values matching the control names in `face.json`.
- `face.json` follows the CDJ-350 and CDJ-850 face geometry conventions.
  Coordinates are in millimetres from the upper-left corner. Control positions
  are estimated from the references. Input and lamp bindings are omitted.
- `display.svg` is a static lit sample of the DEL1064 VFD. Its 800 × 320 view
  box fits the `screen` rectangle in `face.json`. IDs identify the numeric
  digits, annunciators, playing-address bars, and 12 text cells. Within a group,
  `data-segment`, `data-half`, and `data-dot` identify individual elements.
  Numeric and matrix indices run left to right, and dot coordinates are
  one-based row and column. The SVG IDs describe visual positions only.

The files are staged here for later integration. The face selector and CDJ-400
model configuration do not load this directory.

References are the [Audiofanzine product photo](https://img.audiofanzine.com/images/u/product/normal/pioneer-cdj-400-64165.png)
for appearance and the CDJ-400 service manual (PDF pages 28–29, printed
pages 25–26) for the controls and VFD layout.
