# Interface design

Dense mission-control console. Tokens live in one place: `ui/src/tokens.css`.

## Colour

| Token | Value | Use | Contrast on bg |
|---|---|---|---|
| bg | #0a0a12 | app background | |
| panel | #10111d | panels | |
| raised | #171929 | inputs, rows | |
| line | #262a44 | structural borders | |
| text | #e4e8f5 | body | 16:1 |
| muted | #9aa3c0 | labels, units | 7.8:1 |
| cyan | #00f0ff | primary action, focus, selection | 14:1 |
| magenta | #ff2a6d | critical | 5.6:1 |
| amber | #ffb000 | caution | 11:1 |
| green | #7dff5a | ok | 15:1 |

Status is never colour alone: every state has an icon and a word.

Scientific scales are separate from the UI palette: temperature uses **inferno**, fatigue life and other ordered fields use **cividis**. Both are perceptually uniform and colour-blind safe. Neon colours are never used in a scale.

## Type (bundled, offline)

* Display: **Chakra Petch** 600: panel titles, step names, app name.
* Body: **IBM Plex Sans** 400/500.
* Numbers: **IBM Plex Mono**, tabular figures, for every readout and numeric field.

Scale: 11 (caps labels, +0.08em), 12 (dense table), 13 (body), 15 (panel title), 20 (key readout), 28 (hero readout in results).

## Shape, space, depth

Spacing on a 4 px grid: 4, 8, 12, 16, 24. Corners are **chamfered** (8 px cut via clip-path) on panels and primary buttons, 2 px radius on inputs. Borders 1 px `line`. Corner brackets only on the viewport and the key readout. No drop shadows; depth is by surface tone. Glow (`0 0 12px cyan/35%`) only on focus, hover of primary actions and the running state.

## Motion

120 ms hover, 180 ms panel and state change, 240 ms camera. One scan-line sweep when results arrive. Numbers tick for 240 ms. Nothing animates on first load. `prefers-reduced-motion` and a setting remove all of it. High-contrast setting brightens line and muted tokens.

## Layout

```
┌ top bar: name · project · save/load · backend · Ctrl+K ─────────────────────┐
│ step │                                                     │ inspector      │
│ rail │              3D viewport (grid, brackets)           │ (per step,     │
│ 1..10│              colour bar, probes, clip               │  360–480 px)   │
│      ├─────────────────────────────────────────────────────┤                │
│      │ timeline slider · log console · warnings count      │                │
└──────┴─────────────────────────────────────────────────────┴────────────────┘
```

Wide tables (components, joints, sweep) open the inspector in a wide mode. Results replaces the lower strip with tabbed plots. Below 1100 px the inspector overlays the viewport.

## Components

* **Step rail item**: number, name, state icon (○ not started, ◐ incomplete, ● ready, ✓ done) and the missing item as tooltip.
* **Field**: label above, mono input, unit suffix, inline error below, one-line tooltip.
* **Table**: 28 px rows, sticky header, selected row has a 2 px cyan left edge.
* **Button**: primary (cyan fill, dark text, chamfer), secondary (line border), danger (magenta border).
* **Badge**: icon + word, coloured text on raised surface.
* **Empty, loading, error**: every panel says what is missing and offers the one action that fixes it.
