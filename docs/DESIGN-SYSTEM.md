# Kinocut Design System — Edit-Bay Basalt × Resonant Thin-Membrane Cinema Glass

Kinocut's visual surfaces align the `kinocut.dev` Edit-Bay design language (`#030508` basalt void, `48px` blueprint etch grid, `2px` cyan→amber playhead, Video Receipt semantic signals, Space Grotesk / Plus Jakarta Sans / JetBrains Mono, Chakra Petch vector wordmark, and faceted K-camera mark) with Resonant's linear 5-depth thin-membrane translucent stack (`D0..D4`) and live low-resolution `<canvas>` video-bleed backlight.

Every UI surface — Chrome MV3 Companion (`extensions/chrome/`), the human review surface and blinded A/B comparator (`kinocut/multipliers/review_ui.py`), Hermes inline review cards (`kinocut/review_card.py`), offline audio audition pages (`kinocut/audio_sync/audition.py`), and `kino theme` — draws from `kinocut/film_chemistry_themes.py` and `kinocut/film_chemistry_palettes.py`. Hermes Desktop Studio (`plugins/kinocut/desktop/plugin.js`) maps strictly onto host `--ui-*` CSS variables and pure CSS `color-mix()` named-color tokens with zero literal color values.

## Shared Optical, Brand & Typography Contract

- **Single CSS Authority**: `kinocut.film_chemistry_themes.build_all_states_css()` emits every palette variable, semantic signal token, plate light-field gradient, `48px` blueprint etch rule, `2px` top playhead rule, `D0..D4` thin-membrane rule, accessibility override, concentric radius token, and font token. `build_popup_theme_css()` embeds the identical block directly into `extensions/chrome/popup.css`.
- **Precision Edit-Bay Radii**: `--kc-r-xs: 4px`, `--kc-radius-sm: 5px`, `--kc-radius: 8px`, `--kc-r-card: 8px`, `--kc-r-shell: 10px`.
- **Bundled OFL Brand Typography (Zero Network)**:
  - `--kc-font-display`: `'Space Grotesk', 'Plus Jakarta Sans', system-ui, -apple-system, sans-serif` (700)
  - `--kc-font-body`: `'Plus Jakarta Sans', 'Space Grotesk', system-ui, -apple-system, BlinkMacSystemFont, sans-serif` (400 / 700)
  - `--kc-font-mono`: `'JetBrains Mono', 'SF Mono', ui-monospace, 'Menlo', 'Monaco', 'Cascadia Mono', 'Consolas', monospace` (400 / 600, timecodes/hashes/edge-codes/badges)
  - WOFF2 files ship locally in `kinocut/fonts/` (inlined as base64 `@font-face` rules via `build_brand_fonts_css()` for standalone HTML surfaces, and conditionally in `review_card.py` when the card stays within `MAX_CARD_BYTES`) and `extensions/chrome/fonts/` (loaded via relative `@font-face` rules in `popup.css`).
- **Approved Vector Identity**: `get_kinocut_wordmark_svg(height=15)` emits the HarfBuzz-outlined Chakra Petch Bold 700 `KINO` + cyan `CUT` vector wordmark (`role="img"`, `aria-label="Kinocut"`). `get_lab_crest_svg(system_id, size)` emits the faceted K-camera film-strip + cutting-wedge + lens mark with per-bay accent geometry.
- **Edit-Bay Etch Grid & Top Playhead**: `.kc-darkroom-plate::after` lays a subtle `48px` blueprint etch grid (`--kc-etch-line`) over the smooth full-viewport gradient field (`background-repeat: no-repeat; background-size: 100% 100%`). `.kc-bay-playhead` draws the `2px` cyan→amber hairline across the top edge. Both hide under solid mode, `prefers-reduced-transparency: reduce`, and `forced-colors: active`.
- **Semantic Video Receipt Signals**: Four named signal families encode state across every bay — **cyan** (`--kc-cyan`, live/rails/active stem), **amber** (`--kc-amber`, verified/receipt/manifest/badge), **magenta** (`--kc-magenta`, human gate/hold/error/defect), and **mint** (`--kc-mint`, pass/live LED/ok status).
- **Motion Curves**: `EASE_OUT = cubic-bezier(0.22, 1, 0.36, 1)` and `EASE_SPRING = cubic-bezier(0.32, 0.72, 0, 1)`.
- **Auto Video-Bleed Backlight**: `build_bath_inspector_js()` mounts `<canvas class="kc-ambient-bleed" width="64" height="36" aria-hidden="true">` inside `.kc-darkroom-plate` (`filter: blur(84px) saturate(185%) brightness(1.22)`, tuned per bay in dark mode and `screen` at `0.24` opacity in light mode). It samples the active `<video>` (or `img.hero-poster` fallback) on `loadeddata`, `seeked`, and `timeupdate` throttled to `250ms` (~4 Hz) inside `try/catch` for tainted-canvas safety, performs a single static draw under `prefers-reduced-motion: reduce`, and hides under solid mode, reduced transparency, and forced colors.
- **OKLCH Film Tint**: `.kc-film-surface > .kc-film` applies `oklch(var(--kc-film-oklch) / var(--kc-film-alpha))` inside `@supports (background: oklch(50% .05 260))` with an sRGB `rgb(...)` fallback.

## Three Room Grades × Two Polarities (6 Verified States)

Default system: **`ecn2-bath` ("02 Edit Bay", dark polarity)**. All three legacy IDs (`silver-halide`, `ecn2-bath`, `safelight-fixer`) remain supported alongside short aliases (`calcite`, `spar`, `edit-bay`, `basalt`, `bay`, `finishing`, `01..03`).

| Code | System ID | Title & Formula | Default Polarity | Dark Void / Accent | Light Void / Accent | Joinery & `LabCrest` |
| --- | --- | --- | --- | --- | --- | --- |
| `01` | `silver-halide` | **Silver & Calcite** — `Ag · CaCO₃ · Optical Calcite` | `light` | `#06090d` / `#bfeef5` (cool graphite-silver with cyan trace) | `#f2f6f7` / `#0d5864` (water-clear Iceland spar optical calcite) | `vernier-l-reticle` |
| `02` | `ecn2-bath` *(default)* | **Edit Bay Basalt** — `Basalt · Cyan / Amber / Magenta` | `dark` | `#030508` / `#4fd6e4` (exact `kinocut.dev` basalt void, cyan/amber/magenta signals) | `#f1f4f6` / `#0b5966` (cool calcite basalt daylight bay) | `capillary-meniscus` |
| `03` | `safelight-fixer` | **650nm Finishing Bay** — `650nm · Basalt / Gate Magenta` | `dark` | `#080407` / `#ff6188` (finishing-bay basalt-oxblood, gate-magenta & amber receipts) | `#f5f1f3` / `#8f1537` (cool cotton-rose proofing sheet, crimson-magenta) | `guillotine-chamfer` |

`build_bath_inspector_js()` keeps `#kcTriggerCrest`, `.crest-well svg`, `[data-kc-crest]`, `[data-kc-index]`, and `[data-kc-edge-code]` (`BAY 01..03`) synchronized on theme switch.

## 5-Depth Thin-Membrane Optical Stack (`D0..D4`)

Translucent panes sit inside a transparent `3px` `.kc-bezel` rim (`background: transparent`) above `.kc-darkroom-plate` (`z-index: 0`) and `.kc-film-grain` (`z-index: 1`). Pane alpha scales linearly with `--kc-presence` (**Emulsion Density**, `0.35–1.0`, default `0.68`):

`alpha(level, presence) = clamp(base_min + span * presence, 0, 1)`

| Tier | Class / Attr | Role | `base_min` | `span` | `blur_px` | `saturate_pct` | Alpha (`p=0.35`) | Default (`p=0.68`) | Max (`p=1.00`) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `D0` | `.kc-film-d0` / `[data-kc-depth="0"]` | Outer shell / atmosphere | `0.06` | `0.07` | `4px` | `140%` | `0.0845` | `0.1076` | `0.1300` |
| `D1` | `.kc-film-d1` / `[data-kc-depth="1"]` | Columns & sunken wells | `0.09` | `0.07` | `6px` | `145%` | `0.1145` | `0.1376` | `0.1600` |
| `D2` | `.kc-film-d2` / `[data-kc-depth="2"]` | Primary cards & panels | `0.13` | `0.07` | `8px` | `150%` | `0.1545` | `0.1776` | `0.2000` |
| `D3` | `.kc-film-d3` / `[data-kc-depth="3"]` | Floating video transport dock & trigger | `0.24` | `0.10` | `14px` | `165%` | `0.2750` | `0.3080` | `0.3400` |
| `D4` | `.kc-film-d4` / `[data-kc-depth="4"]` | Floating Bay Inspector popover (dark & light) | `0.62` | `0.06` | `12px` | `180%` | `0.6410` | `0.6608` | `0.6800` |

- **`D4` Popover Positioning & Light-Mode Calcite Scatter**: `.kc-inspector-popover` anchors at `top: calc(100% + 32px)` (overridden to `top: calc(100% + 6px)` inside the compact `400×600` Chrome popup) so its border clears both the header and the hero stage top border, and maps `--kc-dim: var(--kc-muted)` so every label clears `>= 4.65:1` over `#000000` and `#ffffff`. Under `[data-kc-mode="light"]`, `.kc-film-d4` adds a cool optical-calcite scatter veil (`rgb(247 251 253/.62)` → `rgb(236 244 248/.42)`, `backdrop-filter: blur(14px) saturate(165%) brightness(1.24)`).
- **Flush-Bottom Translucent Transport Docks (`D3`)**: `.transport-dock`, `.ab-controls`, `.kc-transport-dock`, `.kc-vp-dock`, and `.kinocut-vp-dock` anchor flush inside the media frame (`border-radius: 0`, top hairline only). Dark docks use `0.36–0.44` alpha (`blur(8px) saturate(180%)`); control buttons use `>= 0.68` resting / `>= 0.74` hover & primary / `>= 0.76` primary hover, and timecodes use `>= 0.64`. Light review and audition docks use `0.18–0.28` alpha (`blur(10px) saturate(145%)`) with sunlit capsules (`0.86–0.92` alpha) and solid `--kc-action` primary controls (`>= 7.60:1` resting, `>= 5.56:1` hover across all 3 light bays); compact review cards use `72%` `#faf7f1` dock backing.
- **`--kc-halation`** (`0.0–1.0`, default `0.55`): scales specular `.kc-sheen` opacity (`calc(var(--kc-halation) * var(--kc-sheen-strength) * 2.0)`).
- **Single-pass `backdrop-filter`**: `.kc-film-surface > .kc-film` carries no nested `backdrop-filter`.

## Plate Luminance Bounds & Verified Worst-Case Contrast Matrix

Computed directly from `kinocut.film_chemistry_themes` and verified in CI (`tests/test_film_chemistry_themes.py`) across:
1. Static tokens (`bg_void`, `bg_shell`, `bg_deep`, `surface_1..3`, `slab_1..3`, and 3× stacked `.kc-film`).
2. `D1..D3` optical composites: `3 systems × 2 polarities × D1..D3 × 5 presence stops (0.35, 0.50, 0.68, 0.85, 1.0) × (plate_dark_hex, plate_max_hex) × (tint1, tint2)`.
3. `D4` floating Bay Inspector over pure `#000000` and pure `#ffffff` video frames at all 5 presence stops in both light and dark modes.
4. Semantic signals (`cyan`, `amber`, `magenta`, `mint`) against `surface_1` and 3× stacked `surface_3` (`s3`).

| System | Polarity | Plate Base | Avg / Max / Dark Luma (`/255`) | Min `text` (`D1..D3`) | Min `muted` (`D1..D3`) | Min `dim` (`D1..D3`) | Min `accent` (`D1..D3`) | `D4` over `#000000` (`text` / `muted`) | `D4` over `#ffffff` (`text` / `muted`) | `action` (rest / hi) | Min `sem` | Min `sig` (`s1` / `s3`) | 3× `.kc-film` (`s3`) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `silver-halide` | `light` | `#f2f6f7` | `245.08 / 249.65 / 238.81` | `15.70:1` | `13.01:1` | `8.45:1` | `7.04:1` | `6.41 / 5.32` | `16.55 / 13.72` | `7.76 / 5.60` | `8.12:1` | `7.35 / 5.78` | `#d6e2e6` |
| `silver-halide` | `dark` | `#06090d` | `22.45 / 53.83 / 8.65` | `11.75:1` | `10.54:1` | `7.46:1` | `10.23:1` | `18.11 / 16.25` | `5.29 / 4.75` | `14.01 / 11.47` | `7.82:1` | `7.42 / 6.13` | `#182532` |
| `ecn2-bath` | `light` | `#f1f4f6` | `242.36 / 248.65 / 234.04` | `15.66:1` | `12.90:1` | `8.54:1` | `6.66:1` | `6.53 / 5.37` | `16.94 / 13.95` | `7.60 / 5.56` | `8.12:1` | `7.61 / 5.85` | `#d5dee5` |
| `ecn2-bath` | `dark` | `#030508` | `17.52 / 46.47 / 4.79` | `12.63:1` | `11.26:1` | `7.90:1` | `8.05:1` | `17.79 / 15.85` | `5.21 / 4.65` | `14.39 / 11.93` | `7.68:1` | `7.52 / 6.59` | `#121f2b` |
| `safelight-fixer` | `light` | `#f5f1f3` | `241.42 / 247.71 / 228.55` | `15.21:1` | `13.39:1` | `9.48:1` | `7.18:1` | `6.40 / 5.63` | `16.75 / 14.74` | `8.37 / 6.62` | `8.13:1` | `7.55 / 5.48` | `#dfd3d8` |
| `safelight-fixer` | `dark` | `#080407` | `11.68 / 26.18 / 5.07` | `13.79:1` | `11.94:1` | `8.07:1` | `5.40:1` | `17.96 / 15.55` | `5.40 / 4.68` | `16.05 / 14.26` | `8.01:1` | `6.83 / 6.15` | `#27121c` |

> Semantic signal palette (dark): cyan `#4fd6e4`, amber `#e9c960`, magenta `#ff759c` (`#ff6188` in `safelight-fixer`), mint `#4ecf9f`. Light: cyan `#0b5c69` / `#0b5966`, amber `#6e4806`, magenta `#8f163b` / `#8f1537`, mint `#0b573d`. Chrome popup status pills clear `>= 6.66:1` (`ok` mint/ok_bg `>= 7.07:1`, `warn` amber/warn_bg `>= 6.66:1`, `error` magenta/err_bg `>= 5.80:1`).

### Floors Enforced in CI

- Static & `D1..D3`: `text >= 10.5:1`, `muted >= 7.5:1`, `dim >= 6.02:1`, `accent >= 4.5:1` (`>= 4.8:1` on `safelight-fixer:dark`), `action >= 4.5:1`, `ok/warn/err >= 4.5:1`
- Semantic signals (`cyan`, `amber`, `magenta`, `mint`) vs `surface_1` and 3× `surface_3`: `>= 4.5:1`
- `D4` over `#000000` and `#ffffff`: `text >= 4.8:1`, `muted >= 4.5:1` (with `--kc-dim: var(--kc-muted)` inside `.kc-film-d4`) in both dark and light modes
- Floating video-scrim dock control/timecode capsules (`>= 0.64` timecode / `>= 0.68` button dark, `>= 0.86` light; CI test floor `alpha >= 0.62`) over `#000000` and `#ffffff`: `text >= 4.5:1` (`scrim_0.62_min >= 4.84:1` dark, `>= 6.00:1` light)
- Dark `bg_void` luma `< 60 / 255`; dark plate avg luma `< 48 / 255`, max luma `< 165 / 255`

## Accessibility, State & Constraints

- **Solid & Reduced-Transparency Modes**: `[data-kc-solid="true"]`, `@media (prefers-reduced-transparency: reduce)`, and `@media (forced-colors: active)` hide `.kc-darkroom-plate::after`, `.kc-bay-playhead`, `.kc-ambient-bleed`, `.kc-gate-spill`, `.kc-film-grain`, `.kc-sheen`, `.kc-emission`, and `.kc-film-surface > .kc-film`, and apply `backdrop-filter: none !important; -webkit-backdrop-filter: none !important` with high-contrast opaque fills.
- **Reduced Motion**: `@media (prefers-reduced-motion: reduce)` and `[data-reduced-motion="true"]` disable transitions/animations and limit `.kc-ambient-bleed` to a static single draw.
- **Touch Targets**: `.kc-btn-glass`, `.kc-btn-primary`, `.kc-inspector-trigger`, `.kc-seg-btn`, and `.kc-system-card` enforce `min-height: 44px`; fixed `400×600` Chrome MV3 popup tray buttons use compact `min-height: 31px` (`38px` inspector trigger, `24px` ghost actions) so all four cards fit without clipping above the footer rail.
- **Zero-Network / No Pill CTAs**: Inline percent-encoded SVGs and bundled local WOFF2 fonts only; zero `http://`/`https://` URLs and zero `999px` radii in generated CSS/HTML/JS/SVG.
- **Card Budget**: `build_compact_card_style()` outputs `2921` bytes (`< 4096` byte budget).
- **Popup Layout (`extensions/chrome/`)**: Fixed `400×600` flex-column shell (`overflow: hidden`) with a scrollable `.main` region and non-overlapping footer `.status-rail`, custom SVG chevron on `select.input`, and non-wrapping `.setup-cmd` (`white-space: pre; overflow-x: auto`).
- **Canonical Storage Keys**: `localStorage` keys are `kinocut.theme.system`, `kinocut.theme.pref`, `kinocut.theme.mode`, `kinocut.theme.solid`, `kinocut.theme.presence`, and `kinocut.theme.halation` (both `build_bath_inspector_js()` and `extensions/chrome/popup.js` read/write `kinocut.theme.pref`).

## CLI

```bash
kino theme status [--json]
kino theme list [--json]
kino theme set <silver-halide|ecn2-bath|safelight-fixer|01|02|03|calcite|edit-bay|safelight> [--mode <light|dark|auto>] [--solid <on|off>] [--presence <0.35-1.0>] [--halation <0.0-1.0>] [--json]
kino theme mode <light|dark|auto> [--json]
kino theme solid <on|off> [--json]
kino theme css [--system <id>] [--mode <light|dark|auto>] [--solid <on|off>] [--presence <0.35-1.0>] [--halation <0.0-1.0>]
```

Persisted settings write atomically with `0o600` permissions to `crush_home() / "theme.json"` (honoring `KINOCUT_DATA_DIR`).
