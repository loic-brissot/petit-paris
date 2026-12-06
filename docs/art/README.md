# Art direction v0: Townscaper × Tiny SFO

Mood board and palette note for M1 (see [M1-PLAN §4](../M1-PLAN.md#4-art-direction-v0--townscaper--tiny-sfo)).
The tunable constants live in [`web/src/render/palette.ts`](../../web/src/render/palette.ts);
[`palette.svg`](palette.svg) is a swatch sheet of that file.

![Palette](palette.svg)

## The idea in one line

**Real, legible Paris (Tiny SFO) built from soft pastel toy blocks (Townscaper).** You should recognise
the Seine, the islands and the boulevards from 2 km up, and want to pick a building up from 200 m.

## References (look, don't copy)

| Reference | What we take | What we leave |
|---|---|---|
| Townscaper (Oskar Stålberg) | Pastel walls, rounded silhouettes, warm sun with cool blue-violet shade, no texture noise, "toy you could hold" | Its invented geography and colour-per-house randomness |
| Tiny SFO | Real map, live movers you can follow, readable at every zoom, a calm diorama feel | Its flat lighting |
| Tilt-shift miniature photography | Shallow depth of field at the top and bottom of the frame: the city reads as a model on a table | Heavy blur that hides information |
| Ligne claire (Hergé) | Thin, dark, warm-grey outlines that separate volumes | Thick black ink |
| Paris itself | Haussmann cream limestone, zinc mansards, terracotta on older roofs, the green-grey Seine | Grime, signage |

## Rules

- **Colour carries data.** Wall colour = construction period, roof colour = roof type. The pipeline bakes
  them into `COLOR_0` (linear) from this palette, so every building costs no extra draw call.
- **Pastel, warm, never pure.** No pure white, black or saturated primaries in the city. Saturated colour
  is reserved for what moves and what you can inspect: metro/RER line colours, Vélib' green/blue, cars.
- **Light is warm, shade is cool.** Hemisphere sky `#fff4e2` / ground `#b9b3c4` (lilac shade), sun
  `#ffe4bd`. Shadows only on the high tier; the shade side of every block is already readable without them.
- **Jitter, don't randomise.** ±4 % lightness per building from its seed (`COLOR_0.a`) so a block of
  Haussmann buildings reads as a row of houses, not a slab.
- **Soft edges.** Bevelled top edges with baked normals (pipeline), ink outlines from depth edges (client,
  medium/high), vertex AO at wall bases (pipeline). No windows by day.
- **Ground is paper.** Warm paper `#efe4d2` with a faint procedural grain, streets one shade darker, parks
  `#cfe3c8`, the Seine `#8fc1cf` with slow ripples. Fog fades to the sky colour, so the slice edge melts away.
- **Night is a different palette, not a darker day** (C7): deep blue sky `#1d2a4a`, warm windows `#ffcf7a`
  lit per window cell with a fraction that follows the hour, street-light glow `#ffd59a` along major streets.
- **X-ray** (C4): the ground turns 35 % transparent with paper grain; tunnels glow softly in their line colour.
- **Movers are chunky toys.** Readable at 1 km: cars are rounded boxes in 8 candy colours (taxis white, vans
  taller), bikes are tiny riders, pedestrians are capsule pawns visible below ≈ 600 m view width.

## Palette (sRGB)

| Use | Colour | Hex |
|---|---|---|
| Walls before 1800 | warm ochre | `#e9c58f` |
| Walls 1801–1850 | sand | `#ecd7ab` |
| Walls 1851–1914 (Haussmann) | cream / limestone | `#f3e7cf` |
| Walls 1915–1939 | brick rose | `#e8b5a4` |
| Walls 1940–1975 | pale grey-blue | `#c8d3df` |
| Walls 1976+ | mint / white | `#d2ecdf` |
| Monuments | cool stone | `#d7dbd6` |
| Mansard (brisis-terrasson) | zinc | `#8c9bab` |
| Gable roof | terracotta | `#c97a5d` |
| Flat roof / green roof | light grey / sage | `#d9d6cf` / `#a9c79a` |
| Paper / street / quay | | `#efe4d2` / `#e1d3bc` / `#e8dcc6` |
| Park / tree crown / trunk | | `#cfe3c8` / `#9cc78f` / `#9b7b5c` |
| Seine | | `#8fc1cf` |
| Sky day / golden / dusk / night | | `#f6efe4` / `#f7d9b8` / `#c9a7c7` / `#1d2a4a` |
| Ink (outlines, text) | | `#3b3440` |

## Post-FX by quality tier

| Tier | Shadows | Outlines + tilt-shift | MSAA |
|---|---|---|---|
| low | — | — | canvas |
| medium | — | yes | — |
| high | 2048, follow the view | yes | 4× |

Tilt-shift keeps a sharp band (±18 % of the screen) around the view target and blurs up to ~3 px towards
the edges. Outlines are drawn where the linear depth jumps by more than ~1.2 %, fading with the fog.
