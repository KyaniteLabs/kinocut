# Kinocut Design System — Darkroom Film Chemistry v3 (Resonant-Field Cinema Glass)

Kinocut's visual surfaces share one zero-network photochemical cinema-glass language uniting Resonant Field's crystalline 5-depth translucent optical volume engine (`D0..D4`) with anodized Leica / VisionOS smoked-glass controls.

Every UI surface — Hermes Desktop Studio (`plugins/kinocut/desktop/plugin.js`), Chrome MV3 Companion (`extensions/chrome/`), the human review surface and blinded A/B comparator (`kinocut/multipliers/review_ui.py` + `kinocut/multipliers/review_ui_assets.py`), Hermes inline review cards (`kinocut/review_card.py`), offline audio audition pages (`kinocut/audio_sync/audition.py`), and `kino theme` — draws from `kinocut/film_chemistry_themes.py` and `kinocut/film_chemistry_palettes.py`.

## Zero-Brown Cinema Glass Principle

v3 eliminates all muddy brown, pumpkin-orange, tan, beige oatmeal, plum-brown, and bubblegum-pink brick fills. Dark voids use cool obsidian/anthracite bases (`#070a0e`, `#07090e`, `#06070a`); light voids use museum platinum-alabaster, cool-ivory porcelain, and architectural quartz-white (`#f2f5f8`, `#f5f6f4`, `#f5f5f7`). Primary actions use machined smoked-glass buttons (`.kc-btn-glass`, `.kc-btn-primary`) with crisp `1px` specular top highlights and filament accent rims — never solid brick fills.

## Three Photochemical Systems × Two Polarities (6 Verified States)

| Code | System ID | Title & Formula | Default Polarity | Radii (Panel / Control) | Light Angle | Offline Font Trio | Joinery System, `LabCrest` & Optical Pattern |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `01` | `silver-halide` | **Platinum & Selenium** — `AgBr · Gelatin-Silver · Na₂SeO₃` | `light` | `8px / 6px` | `132deg` | `Instrument Serif` / `Geist` / `JetBrains Mono` | `vernier-l-reticle` (`2px` collar) — corner L-registration marks, 35mm sprocket perforations & optical prism grid, ice-platinum specular `#b8dced` / deep teal `#164e63` |
| `02` | `ecn2-bath` | **ECN-2 Vision3** — `500T · Dichroic · Champagne / Cyan` | `light` | `10px / 6px` | `154deg` | `Bricolage Grotesque` / `Geist` / `JetBrains Mono` | `capillary-meniscus` (`3px` collar) — curved meniscus tray corners, dichroic interference waves, cool anthracite `#07090e` + pale 18k champagne `#e5cfa0` + cinema cyan `#5ec8c8` + twilight violet `#9b86d4` (**zero brown**) |
| `03` | `safelight-fixer` | **650nm Laser Ruby** — `650nm Ortho · Thiosulfate Quartz` | `dark` | `4px / 3px` | `124deg` | `Space Grotesk` / `Geist` / `JetBrains Mono` | `guillotine-chamfer` (`2px` collar) — 45° chamfered corners with ruby pins, millimeter keykode footage `.kc-tick-rail`, anodized pitch-obsidian `#06070a` + 650nm jewel laser ruby `#e6485e` + hypo-quartz ice-teal `#5ab4c4` |

Each system ships a bespoke inline `LabCrest` SVG medallion (`get_lab_crest_svg(system_id, size)`), a unique corner-reticle SVG set (`--kc-corner-svg`), a unique range-slider thumb SVG (`--kc-range-thumb-svg`), diagonal anamorphic flare ribbons (`linear-gradient` + `radial-gradient` cones in `.kc-darkroom-plate`), and a repeating zero-network optical plate overlay (`--kc-plate-pattern`).

## 5-Depth Resonant-Field Optical Stack (`D0..D4`) & Continuous Knobs

Translucent panes sit inside a **transparent** `3px` refractive `.kc-bezel` rim (`background: transparent !important;`) directly above the luminous `.kc-darkroom-plate` caustic world (`z-index: 0`) and `.kc-film-grain` noise film (`z-index: 1`). Each depth tier shifts subtly between `--kc-depth-tint-rgb` and `--kc-depth-tint-rgb-2` for harmonic multi-voice refraction. Every pane alpha is driven continuously by `--kc-presence` (**Emulsion Density**, range `0.35–1.0`, default `0.68`):

`alpha(level, presence) = clamp(base_min + span * presence, 0, 1)`

| Tier | Class / Attr | Role | `base_min` | `span` | `blur_px` | `saturate_pct` | Alpha (`p=0.35`) | Default Alpha (`p=0.68`) | Max Alpha (`p=1.00`) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `D0` | `.kc-film-d0` / `[data-kc-depth="0"]` | Atmosphere & micro-readouts | `0.06` | `0.14` | `6px` | `150%` | `0.1090` | `0.1552` | `0.2000` |
| `D1` | `.kc-film-d1` / `[data-kc-depth="1"]` | Sunken darkwell (gate frame, drawers, tiles) | `0.10` | `0.16` | `10px` | `155%` | `0.1560` | `0.2088` | `0.2600` |
| `D2` | `.kc-film-d2` / `[data-kc-depth="2"]` | Tray / primary workbench cards | `0.14` | `0.24` | `18px` | `170%` | `0.2240` | `0.3032` | `0.3800` |
| `D3` | `.kc-film-d3` / `[data-kc-depth="3"]` | Splicer / floating HUD bar & trigger | `0.20` | `0.26` | `24px` | `180%` | `0.2910` | `0.3768` | `0.4600` |
| `D4` | `.kc-film-d4` / `[data-kc-depth="4"]` | Floating Bath Inspector popover | `0.38` | `0.28` | `32px` | `185%` | `0.4780` | `0.5704` | `0.6600` |

- **`--kc-presence`** (`0.35–1.0`, default `0.68`): scales translucent pane opacity across all 5 optical tiers while guaranteeing WCAG contrast floors across the entire range.
- **`--kc-halation`** (`0.0–1.0`, default `0.55`): scales specular ferrotype `.kc-sheen` intensity (`opacity: calc(var(--kc-halation) * var(--kc-sheen-strength) * 2.4)`).
- **Single-pass `backdrop-filter`**: `.kc-film-surface > .kc-film` carries zero nested `backdrop-filter`; refraction runs once per pane.

## Darkroom Plate Luminance Budgets & Worst-Case Composite Contrast Matrix

Darkroom plate bounds are computed deterministically from radial/linear cone compositions + SVG tint alphas (`compute_plate_bounds`). Dark polarity plates enforce `plate_avg_luma_255 < 48.0` and `plate_max_luma_255 < 165.0`.

All contrast floors are verified in CI (`tests/test_film_chemistry_themes.py`) against:
1. All static tokens (`void`, `shell`, `deep`, `surface1..3`, `slab1..3`, and 3× stacked `.kc-film`).
2. The full optical composite matrix: `3 systems × 2 polarities × D1..D4 × 5 presence stops (0.35, 0.50, 0.68, 0.85, 1.0) × (dark_px, max_px) × (tint1, tint2)` plus `solid=True`.

| System | Polarity | Plate Base | Avg / Max / Dark Luma (`/255`) | Min `text` | Min `muted` | Min `dim` | Min `accent` | Min `action` | Min `sem` | 3× Stacked `.kc-film` (`surface3`) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `silver-halide` | `light` | `#f2f5f8` | `243.15 / 250.65 / 208.26` | `13.11:1` | `9.09:1` | `6.13:1` | `6.26:1` | `6.56:1` | `8.51:1` | `#d9e3ea` |
| `silver-halide` | `dark` | `#070a0e` | `19.52 / 56.92 / 9.65` | `11.43:1` | `8.44:1` | `6.15:1` | `8.57:1` | `11.40:1` | `8.52:1` | `#172633` |
| `ecn2-bath` | `light` | `#f5f6f4` | `241.57 / 249.78 / 210.80` | `13.35:1` | `9.36:1` | `6.31:1` | `6.42:1` | `6.46:1` | `7.88:1` | `#d7deda` |
| `ecn2-bath` | `dark` | `#07090e` | `19.80 / 57.52 / 8.94` | `11.56:1` | `8.46:1` | `6.05:1` | `8.20:1` | `11.96:1` | `8.52:1` | `#182332` |
| `safelight-fixer` | `light` | `#f5f5f7` | `241.43 / 248.57 / 206.88` | `13.24:1` | `9.78:1` | `6.80:1` | `5.54:1` | `6.10:1` | `8.38:1` | `#dcd8de` |
| `safelight-fixer` | `dark` | `#06070a` | `11.14 / 24.47 / 7.00` | `14.89:1` | `10.82:1` | `7.72:1` | `4.55:1` | `14.48:1` | `7.93:1` | `#1b1820` |

### Floors Enforced in CI

- `text >= 10.5:1`, `muted >= 7.5:1`, `dim >= 6.02:1`
- `action_ink` on `action`/`action_hi`, `accent`, `ok`, `warn`, `err` `>= 4.5:1`
- Dark `bg_void` luminance `< 60 / 255`; dark `.kc-darkroom-plate` avg luminance `< 48 / 255`, max luminance `< 165 / 255`

### Positive-Control Contrast Proof

`test_contrast_instrument_positive_control` verifies the contrast/compositing instrument separates known passing and failing pairs before trusting the matrix:

- `#000000` on `#ffffff` → `21.00:1` (pass)
- `#777777` on `#888888` → `1.26:1` (fail)
- `#ccadb8` on washed composite `(#ffffff @ 0.60 over #110d0f = #a09e9f)` → `1.30:1` (fail)
- `#f6eff2` on deep composite `(#3d1620 @ 0.18 over #110d0f = #190f12)` → `16.58:1` (pass)

## Bath Inspector, Motion & Material Laws

1. **Transparent Machined Outer Rim (`.kc-bezel`)**: Primary panels sit inside a transparent `3px` refractive outer rim (`background: transparent !important;`) with subtle outer hairline shadow (`0 0 0 1px rgb(255 255 255 / 0.08)` dark / `0 0 0 1px rgb(15 23 42 / 0.08)` light), allowing the caustic plate to shine unobstructed behind every `.kc-film` core with `1px` specular meniscus piping.
2. **Smoked-Glass Controls (`.kc-btn-glass`, `.kc-btn-primary`)**: Buttons use translucent smoked glass (`rgb(255 255 255 / 0.08)` dark, `rgb(15 23 42 / 0.06)` light), `backdrop-filter: blur(12px) saturate(155%)`, specular top edge highlight, and `1px` `--kc-accent` filament rims on active/primary states (collapsing to solid `--kc-surface-2` / `--kc-action` in `[data-kc-solid="true"]`).
3. **Darkroom Bath Inspector (`B` / `Esc`)**: Reusable trigger + floating `D4` popover (`build_bath_inspector_html` / `build_bath_inspector_js`) switches system (`01`/`02`/`03`), polarity (`Light`/`Dark`/`Auto`), **Emulsion Density** (`--kc-presence`), **Halation Sheen** (`--kc-halation`), and **Solid Readability** across review UI, audio audition, and Chrome Companion.
4. **Live-Only Emission (`.kc-led.is-live`, `.kc-emission`)**: Only live runtime state (active timeline, playing audio channel, active A/B slot) emits a glow (`6px` status LED dot or slot emission). Static chrome never glows.
5. **Composed Cold-Load Standby**: On `file://` or missing `timeline.json` (HTTP 404 / fetch error prior to first load), `review.html` renders the **35mm Academy Gate** SVG reticle and standby telemetry cards — never raw `"Failed to load timeline: TypeError: Failed to fetch"`.
6. **No Pill Buttons / Zero Network**: Buttons, badges, and chips use `var(--kc-radius-sm)` (never `999px`). All fonts, patterns, crests, and noise grain are local or inline percent-encoded SVG (`data:image/svg+xml`). Zero `http://` or `https://` URLs appear in any generated HTML/CSS/SVG/JS output.
7. **Card Budget**: `kinocut/review_card.py` layers compact darkroom optics CSS over `build_compact_card_style()` (`< 4 KB` base, `< 5.5 KB` total) to preserve inline MP4 preview bitrate inside `MAX_CARD_BYTES = 480 * 1024`.
8. **Accessibility & Solid Overrides**:
   - `[data-kc-solid="true"]` / `.kc-solid` strips backlight cones, grain, blur, sheen, and emission glows for crisp opaque reading.
   - `@media (prefers-reduced-transparency: reduce)` collapses translucent layers to opaque `Canvas` / `CanvasText`.
   - `@media (prefers-reduced-motion: reduce)` and `[data-reduced-motion="true"]` disable transitions and animations (`--kc-ease-out: cubic-bezier(0.16, 1, 0.3, 1)`, `--kc-ease-spring: cubic-bezier(0.32, 0.72, 0, 1)`).
   - `@media (forced-colors: active)` resets surfaces and controls to system high-contrast colors.
   - All interactive controls meet `>=44px` minimum touch target height and reflow cleanly down to `320px` width without horizontal overflow.
9. **Host-Token Rule for Hermes Desktop**: `plugins/kinocut/desktop/plugin.js` carries zero hardcoded color literals and maps strictly onto host `--ui-*` CSS variables.
10. **Preference Precedence**: `forced-colors` > explicit call / URL query (`?theme=&mode=&solid=&presence=&halation=`) > environment (`KINOCUT_THEME`, `KINOCUT_THEME_MODE`, `KINOCUT_THEME_SOLID`, `KINOCUT_THEME_PRESENCE`, `KINOCUT_THEME_HALATION`) > persisted config (`localStorage` / `chrome.storage.local` / `crush_home()/theme.json`) > OS `prefers-color-scheme` (`auto`) > authored default (`safelight-fixer`, `auto`, `solid=false`, `presence=0.68`, `halation=0.55`).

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
