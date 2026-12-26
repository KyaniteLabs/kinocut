# Kinocut Design System — Darkroom Film Chemistry v4 (Thin-Membrane Cinema Glass)

Kinocut's visual surfaces share one zero-network photochemical cinema-glass language built around a linear 5-depth thin-membrane translucent stack (`D0..D4`) over an organic full-viewport gradient field and live low-resolution `<canvas>` video-bleed backlight.

Every UI surface — Chrome MV3 Companion (`extensions/chrome/`), the human review surface and blinded A/B comparator (`kinocut/multipliers/review_ui.py`), Hermes inline review cards (`kinocut/review_card.py`), offline audio audition pages (`kinocut/audio_sync/audition.py`), and `kino theme` — draws from `kinocut/film_chemistry_themes.py` and `kinocut/film_chemistry_palettes.py` (modeled on Resonant System-2 thin-membrane optics: `resonant-project/DESIGN-SYSTEM-2.md`). Hermes Desktop Studio (`plugins/kinocut/desktop/plugin.js`) maps strictly onto host `--ui-*` CSS variables and pure CSS `color-mix()` named-color film tokens.

## Shared Optical & Typography Contract

- **Single CSS Authority**: `kinocut.film_chemistry_themes.build_all_states_css()` emits every palette variable, plate light-field gradient, `D0..D4` thin-membrane rule, accessibility override, concentric radius token, and font token. `build_popup_theme_css()` embeds the identical block directly into `extensions/chrome/popup.css`.
- **Concentric Radius Tokens**: `--kc-r-xs: 8px`, `--kc-radius-sm: 10px`, `--kc-radius: 14px`, `--kc-r-card: 14px`, `--kc-r-shell: 20px`.
- **Two-Voice Typographic Stack (Display Serif + UI Sans + Mono Timecode)**:
  - `--kc-font-display`: `'New York', 'Iowan Old Style', 'Palatino', ui-serif, Georgia, serif`
  - `--kc-font-body`: `'Geist', 'Space Grotesk', 'SF Pro Text', -apple-system, BlinkMacSystemFont, sans-serif`
  - `--kc-font-mono`: `'JetBrains Mono', 'SF Mono', ui-monospace, 'Menlo', 'Monaco', 'Cascadia Mono', 'Consolas', monospace` (regular `400`, timecode/hashes/edge-codes/readouts only)
- **Full-Viewport Smooth Light Field**: `.kc-darkroom-plate` renders smooth full-viewport gradients (`background-image: var(--kc-plate-cones); background-repeat: no-repeat; background-size: 100% 100%`) with no repeating tile grid. Ornamental `.kc-corner-reticles::before` and `.kc-tick-rail` rules are suppressed (`display: none` / `height: 0`).
- **Auto Video-Bleed Backlight**: `build_bath_inspector_js()` mounts `<canvas class="kc-ambient-bleed" width="64" height="36" aria-hidden="true">` inside `.kc-darkroom-plate` (`filter: blur(84px) saturate(185%) brightness(1.22)`, `--kc-bleed-opacity: 0.56` dark / `0.34` light). It samples the active `<video>` (or `img.hero-poster` fallback) on `loadeddata`, `seeked`, and `timeupdate` throttled to `250ms` (~4 Hz) inside `try/catch` for tainted-canvas safety. It performs a single static draw under `prefers-reduced-motion: reduce` and hides under `[data-kc-solid="true"]`, `prefers-reduced-transparency: reduce`, and `forced-colors: active`.
- **OKLCH Film Tint**: `.kc-film-surface > .kc-film` applies `oklch(var(--kc-film-oklch) / var(--kc-film-alpha))` inside `@supports (background: oklch(50% .05 260))` with an sRGB `rgb(...)` fallback.

## Three Photochemical Systems × Two Polarities (6 Verified States)

| Code | System ID | Title & Formula | Default Polarity | Dark Void / Accent | Light Void / Accent | Joinery & `LabCrest` |
| --- | --- | --- | --- | --- | --- | --- |
| `01` | `silver-halide` | **Platinum & Selenium** — `AgBr · Gelatin-Silver · Na₂SeO₃` | `light` | `#090a0d` / `#d8dde8` (neutral selenium charcoal, no navy bias) | `#f3efe7` / `#25394a` (warm gelatin-silver baryta paper) | `vernier-l-reticle` (`2px` collar metadata) |
| `02` | `ecn2-bath` | **ECN-2 Vision3** — `500T · Remjet · Amber / Cyan` | `light` | `#07090d` / `#e6c786` (carbon-remjet slate, tungsten-amber + cinema cyan `#4dc4ca` cones only) | `#f4f1ea` / `#14525c` (warm archival cinema stock, amber + cyan cones) | `capillary-meniscus` (`3px` collar metadata) |
| `03` | `safelight-fixer` | **650nm Laser Ruby** — `650nm Ortho · Deep Oxblood Ruby` | `dark` | `#0a0507` / `#ff5774` (deep oxblood-obsidian, pure ruby/garnet cones only) | `#f4f0ee` / `#8f162c` (warm cotton rag, deep oxblood-crimson) | `guillotine-chamfer` (`2px` collar metadata) |

Each system provides an inline `LabCrest` SVG (`get_lab_crest_svg(system_id, size)`), a unique corner SVG URI token, a unique range-slider thumb SVG (`--kc-range-thumb-svg`), and 3-swatch chips in both light and dark modes. `build_bath_inspector_js()` keeps `#kcTriggerCrest`, `.crest-well svg`, and `[data-kc-crest]` synchronized on theme switch.

## 5-Depth Thin-Membrane Optical Stack (`D0..D4`)

Translucent panes sit inside a transparent `3px` `.kc-bezel` rim (`background: transparent`) above `.kc-darkroom-plate` (`z-index: 0`) and `.kc-film-grain` (`z-index: 1`). Pane alpha scales linearly with `--kc-presence` (**Emulsion Density**, `0.35–1.0`, default `0.68`):

`alpha(level, presence) = clamp(base_min + span * presence, 0, 1)`

| Tier | Class / Attr | Role | `base_min` | `span` | `blur_px` | `saturate_pct` | Alpha (`p=0.35`) | Default (`p=0.68`) | Max (`p=1.00`) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `D0` | `.kc-film-d0` / `[data-kc-depth="0"]` | Outer shell / atmosphere | `0.06` | `0.07` | `4px` | `140%` | `0.0845` | `0.1076` | `0.1300` |
| `D1` | `.kc-film-d1` / `[data-kc-depth="1"]` | Columns & sunken wells | `0.09` | `0.07` | `6px` | `145%` | `0.1145` | `0.1376` | `0.1600` |
| `D2` | `.kc-film-d2` / `[data-kc-depth="2"]` | Primary cards & panels | `0.13` | `0.07` | `8px` | `150%` | `0.1545` | `0.1776` | `0.2000` |
| `D3` | `.kc-film-d3` / `[data-kc-depth="3"]` | Floating video transport dock & trigger | `0.24` | `0.10` | `14px` | `165%` | `0.2750` | `0.3080` | `0.3400` |
| `D4` | `.kc-film-d4` / `[data-kc-depth="4"]` | Floating Bath Inspector popover (dark & light) | `0.62` | `0.06` | `12px` | `180%` | `0.6410` | `0.6608` | `0.6800` |

- **`D4` Popover Positioning & Light-Mode Alabaster Scatter**: `.kc-inspector-popover` anchors at `top: calc(100% + 32px)` (overridden to `top: calc(100% + 6px)` inside the compact `400×600` Chrome popup) so its border clears both the header and the hero stage top border by `~16px`, and maps `--kc-dim: var(--kc-muted)` so every label inside the translucent drawer clears `>= 4.64:1` over pure `#000000` and `#ffffff` video frames. Under `[data-kc-mode="light"]`, `.kc-film-d4` adds a warm alabaster light-scatter veil with `backdrop-filter: blur(14px) saturate(165%) brightness(1.28)` so the Inspector stays sunlit ivory over dark footage instead of turning neutral grey.
- **Flush-Bottom Translucent Transport Docks (`D3`)**: `.transport-dock`, `.ab-controls`, `.kc-transport-dock`, `.kc-vp-dock`, and `.kinocut-vp-dock` anchor flush to the bottom edge inside the rounded media frame (`border-radius: 0`, top hairline only) so no sliver of footage peeks beneath the bar. Dark dock bars use `0.36–0.44` alpha (`blur(8px) saturate(180%)`) while individual control buttons (`>= 0.68` resting, `>= 0.74` hover/primary, `>= 0.76` primary hover) and timecode capsules (`>= 0.64` dark / `>= 0.84` light) keep `>= 4.67:1` standalone and `>= 5.93:1` in-dock over `#000000` and `#ffffff`. Light-mode review and audition docks use clear neutral smoked optical glass (`0.18–0.28` alpha, `blur(10px) saturate(145%)`) so dark footage margins stay veil-free while sunlit ivory secondary/timecode capsules (`0.86–0.92` alpha, `>= 12.02:1`), solid `--kc-action` primary controls (`>= 8.13:1` resting, `>= 5.76:1` hover), and high-contrast `>= 9:1` rim-to-core scrubber grooves (`>= 3.4:1` against any frame luminance) remain high-contrast; compact review cards use `72%` `#faf7f1` dock backing.
- **`--kc-halation`** (`0.0–1.0`, default `0.55`): scales specular `.kc-sheen` opacity (`calc(var(--kc-halation) * var(--kc-sheen-strength) * 2.0)`).
- **Single-pass `backdrop-filter`**: `.kc-film-surface > .kc-film` carries no nested `backdrop-filter`.

## Plate Luminance Bounds & Verified Worst-Case Contrast Matrix

Computed directly from `kinocut.film_chemistry_themes` and verified in CI (`tests/test_film_chemistry_themes.py`) across:
1. Static tokens (`bg_void`, `bg_shell`, `bg_deep`, `surface_1..3`, `slab_1..3`, and 3× stacked `.kc-film`).
2. `D1..D3` optical composites: `3 systems × 2 polarities × D1..D3 × 5 presence stops (0.35, 0.50, 0.68, 0.85, 1.0) × (plate_dark_hex, plate_max_hex) × (tint1, tint2)`.
3. `D4` floating Bath Inspector over pure `#000000` and pure `#ffffff` video frames at all 5 presence stops in both light and dark modes.

| System | Polarity | Plate Base | Avg / Max / Dark Luma (`/255`) | Min `text` (`D1..D3`) | Min `muted` (`D1..D3`) | Min `dim` (`D1..D3`) | Min `accent` (`D1..D3`) | `D4` over `#000000` (`text` / `muted` / `dim`) | `D4` over `#ffffff` (`text` / `muted` / `dim`) | Min `action` | Min `sem` | 3× `.kc-film` (`surface3`) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `silver-halide` | `light` | `#f3efe7` | `239.27 / 246.20 / 228.48` | `14.77:1` | `12.36:1` | `7.65:1` | `9.42:1` | `6.11 / 5.12 / 5.12` | `16.16 / 13.53 / 13.53` | `8.42:1` | `8.93:1` | `#ddd7ca` |
| `silver-halide` | `dark` | `#090a0d` | `20.08 / 43.86 / 10.00` | `13.13:1` | `11.78:1` | `6.94:1` | `10.70:1` | `17.74 / 15.91 / 15.91` | `5.17 / 4.64 / 4.64` | `11.59:1` | `8.23:1` | `#1e222c` |
| `ecn2-bath` | `light` | `#f4f1ea` | `238.78 / 246.20 / 225.95` | `14.57:1` | `12.34:1` | `7.67:1` | `6.84:1` | `6.24 / 5.29 / 5.29` | `16.30 / 13.81 / 13.81` | `5.76:1` | `8.42:1` | `#ded8c9` |
| `ecn2-bath` | `dark` | `#07090d` | `22.07 / 53.62 / 8.86` | `11.84:1` | `10.61:1` | `6.77:1` | `7.91:1` | `18.17 / 16.28 / 16.28` | `5.36 / 4.80 / 4.80` | `11.46:1` | `8.22:1` | `#1a2332` |
| `safelight-fixer` | `light` | `#f4f0ee` | `240.13 / 246.49 / 226.19` | `14.71:1` | `12.60:1` | `8.15:1` | `7.06:1` | `6.30 / 5.39 / 5.39` | `16.52 / 14.15 / 14.15` | `6.63:1` | `8.33:1` | `#dfd4d2` |
| `safelight-fixer` | `dark` | `#0a0507` | `12.60 / 27.08 / 6.21` | `13.23:1` | `11.79:1` | `7.39:1` | `4.83:1` | `18.11 / 16.14 / 16.14` | `5.45 / 4.86 / 4.86` | `14.17:1` | `7.48:1` | `#2a1218` |

> Note on `safelight-fixer:dark` luminance: Rec.709 weights pure red at `0.2126`, so deep ruby cones peaking at `#5d0816` (`R=93/255`) report `12.60 / 27.08 / 6.21` while visibly glowing crimson-oxblood and keeping `#ff5774` (`H=350°`) at `4.83:1` worst-case on `D1..D3` (`6.39:1` on `surface_1`).

### Floors Enforced in CI

- Static & `D1..D3`: `text >= 10.5:1`, `muted >= 7.5:1`, `dim >= 6.02:1`, `accent >= 4.5:1`, `action >= 4.5:1`, `ok/warn/err >= 4.5:1`
- `D4` over `#000000` and `#ffffff`: `text >= 4.8:1`, `muted >= 4.5:1` (with `--kc-dim: var(--kc-muted)` inside `.kc-film-d4`) in both dark and light modes
- Floating video-scrim dock control/timecode capsules (`>= 0.64` timecode / `>= 0.68` button dark, `>= 0.84` light; CI test floor `alpha >= 0.62`) over `#000000` and `#ffffff`: `text >= 4.5:1` (live `>= 5.93:1` in-dock / `>= 4.67:1` standalone dark; `>= 12.02:1` light)
- Dark `bg_void` luma `< 60 / 255`; dark plate avg luma `< 48 / 255`, max luma `< 165 / 255`

## Accessibility, State & Constraints

- **Solid & Reduced-Transparency Modes**: `[data-kc-solid="true"]`, `@media (prefers-reduced-transparency: reduce)`, and `@media (forced-colors: active)` hide `.kc-ambient-bleed`, `.kc-film-grain`, `.kc-sheen`, `.kc-emission`, and `.kc-film-surface > .kc-film`, and apply `backdrop-filter: none !important; -webkit-backdrop-filter: none !important` with high-contrast opaque fills.
- **Reduced Motion**: `@media (prefers-reduced-motion: reduce)` and `[data-reduced-motion="true"]` disable transitions/animations and limit `.kc-ambient-bleed` to a static single draw.
- **Touch Targets**: `.kc-btn-glass`, `.kc-btn-primary`, `.kc-inspector-trigger`, `.kc-seg-btn`, and `.kc-system-card` enforce `min-height: 44px`; fixed `400×600` Chrome MV3 popup tray buttons use compact `min-height: 31px` (`38px` inspector trigger, `24px` ghost actions) so all four cards fit without clipping above the footer rail.
- **Zero-Network / No Pill CTAs**: Inline percent-encoded SVGs only (`data:image/svg+xml`); zero `http://`/`https://` URLs and zero `999px` radii in generated CSS/HTML/JS/SVG.
- **Card Budget**: `build_compact_card_style()` outputs `2800` bytes (`< 4096` byte budget).
- **Popup Layout (`extensions/chrome/`)**: Fixed `400×600` flex-column shell (`overflow: hidden`) with a scrollable `.main` region and non-overlapping footer `.status-rail`, custom SVG chevron on `select.input`, and non-wrapping `.setup-cmd` (`white-space: pre; overflow-x: auto`).
- **Canonical Storage Keys**: `localStorage` keys are `kinocut.theme.system`, `kinocut.theme.pref`, `kinocut.theme.mode`, `kinocut.theme.solid`, `kinocut.theme.presence`, and `kinocut.theme.halation` (both `build_bath_inspector_js()` and `extensions/chrome/popup.js` read/write `kinocut.theme.pref`).

## CLI

```bash
kino theme status [--json]
kino theme list [--json]
kino theme set <silver-halide|ecn2-bath|safelight-fixer|01|02|03> [--mode <light|dark|auto>] [--solid <on|off>] [--presence <0.35-1.0>] [--halation <0.0-1.0>] [--json]
kino theme mode <light|dark|auto> [--json]
kino theme solid <on|off> [--json]
kino theme css [--system <id>] [--mode <light|dark|auto>] [--solid <on|off>] [--presence <0.35-1.0>] [--halation <0.0-1.0>]
```

Persisted settings write atomically with `0o600` permissions to `crush_home() / "theme.json"` (honoring `KINOCUT_DATA_DIR`).
