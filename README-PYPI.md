<!-- mcp-name: tech.kyanitelabs/kinocut -->

# Kinocut

Your agent edits the video. You approve the cut.

Kinocut is a local, guardrailed video-editing MCP server, Python client and `kino`
CLI built on FFmpeg. Every edit is checked before FFmpeg runs, writes a new file
unless you allow an overwrite, and returns a structured result. Quality gates catch
black frames, silence and bad loudness, and a Video Receipt records what ran.
Formerly mcp-video.

## What your agent sees

By default the MCP server lists 18 tools: an 8-tool hot path (`video_info`,
`video_trim`, `video_merge`, `video_add_text`, `video_add_audio`,
`video_extract_frame`, `video_shorts`, `video_doctor`), eight operation families
that reach every other operation, and `list_operations` / `describe_operation`
to find and fetch them. `KINOCUT_TOOLS=profile:<name>` lists one job's tools by
name and `KINOCUT_TOOLS=all` lists all 210.

`video_review_card` turns a finished cut into a review card with a contact sheet
and Approve, Dig in and Try another range buttons for Hermes Desktop chat.

## Native MCP 2.x

Kinocut 2.6.0 uses MCP 2.x natively across stdio and Streamable HTTP (`mcp>=2.3,<3`,
verified on `2.3.0` and `2.4.1`) with unchanged tool input schemas:

- **Form elicitation:** Elicitation-capable clients prompt before `video_direct_apply(confirm=False)`
  runs or an `output_exists` overwrite replaces a file; declines, cancels, and transport errors fail closed.
- **Stage-named progress:** Emits `starting`, `palettegen`, `normalize`, `filtergraph`, `encode`,
  `render`, and `complete` stage names without breaking 1-arg or 2-arg callbacks.
- **Async task lifecycle:** Task-augmented `tools/call` jobs run in a bounded in-memory store
  (`MAX_ACTIVE_TASKS=8`, `MAX_STORED_TASKS=64`) with `tasks/get`, `tasks/list`, `tasks/result`,
  and `tasks/cancel`.
- **Metadata and cache hints:** `serverInfo` declares `websiteUrl` (`https://kinocut.dev/`) and
  PNG/SVG `icons`; `2026-07-28` list responses carry `cache_hints` (`300_000 ms` public for
  tools/prompts/templates, `60_000 ms` private for resources).

## Edit-Bay Cinema-Glass review & `kino theme`

Six offline, zero-network review surfaces share one optical theme engine (`kino theme`):
projection-gate `review.html`, blinded A/B split-wipe comparator, procedural stem-waveform and
LUFS audio audition deck (`build_ab_audition`), inline review cards carrying `13 KB` of CSS
(`video_review_card`), Hermes Desktop Studio (`9:16` safe-zone + `78% / 90% / 92%` caption
guides and live ETA render pane), and the Chrome/Chromium/Brave MV3 Companion (`Bay Inspector`
with live bidirectional Native Messaging sync).

Switch between three darkroom-calibrated bay grades (`01 Calcite`, `02 Edit Bay` default,
`03 Safelight`), Light/Dark polarities, `.kc-solid` opaque mode, or live `omarchy` Hyprland
theme following (`theme.json` stored at `0o600`). Self-hosted OFL WOFF2 fonts share one
`kinocut-fonts.css` (`-49.7 KB` per extra page), and every polarity passes worst-case `6×11`
contrast floors over `#000000` and `#ffffff` frames (`D1..D3 >= 11.75:1`, `D4` glass `>= 5.21:1`).

## Fast, low-memory local engine

`O(1)` streaming FFmpeg sinks and vectorized NumPy/SciPy kernels cut both runtime and RAM
without dropping pure-Python fallbacks (measured on Apple Silicon, Python 3.14.6, FFmpeg 9.1):

- **Streaming FFmpeg peak heap:** `578,291.9 KiB -> 3,096.5 KiB` (**`186.76x`** aggregate;
  highlight discovery **`1,716.79x`** less RAM and **`62.63x`** faster).
- **Vectorized DSP & media kernels:** 9-kernel aggregate `3,827.36 ms -> 84.67 ms`
  (**`45.20x`** faster, **`18.63x`** less peak heap; `recombine_stems` **`106.79x`**).
- **Caches & startup:** warm Revideo dependency reuse **`300.20x`**, MP4 faststart table
  **`284.2x`**, POSIX C `process_guardian` **`3.43x`**, cold `Client.trim` encoder probes
  **`2.57x`**, cold `import kinocut.client` **`2.07x`**.
- **Lean agent context:** 18-tool default listing is `22,928 B` of JSON;
  `KINOCUT_COMPACT_SCHEMAS=1` trims the full 210-tool `tools/list` from `165,959 B` to
  `117,526 B` (**`-29.2%`**, about `12k` fewer tokens a turn; measured with `mcp 2.4.1`).
- **Media fidelity:** stream-copy AAC concat joins that open at `start_time=0.000000`, automatic
  10-bit HLG/PQ HDR → `bt709` SDR tone-mapping where FFmpeg has the `zscale` and `tonemap` filters
  (`KINOCUT_PRESERVE_10BIT=1` keeps 10-bit HEVC; files FFmpeg cannot tone-map keep their HDR tags),
  coarse-time-base frame cuts with Display-Matrix JSON decoding, zero-extra core safety without
  `numpy`/`Pillow`/`PyYAML`, and `-aac_tns 0` FFmpeg 9.1 true-peak compliance.

## Install and inspect

Requires Python 3.11 or newer, plus FFmpeg and ffprobe on `PATH`.

```bash
brew install kyanitelabs/tap/kinocut   # macOS/Linux Homebrew tap
# or
pip install kinocut==2.6.1
kino doctor
kino info input.mp4
```

Agent plugins launch a specific published version through uv. Follow the
[plugin instructions](https://github.com/KyaniteLabs/kinocut/tree/master/plugins/kinocut)
for the host you use. Kinocut also provides `from kinocut import Client`; the
older `mcp_video` import remains supported.

## Output safety

Prefer new output paths. Replacing an existing output requires explicit
`overwrite=true` (CLI `--overwrite`). Existing non-media artifacts also require
evidence that the same durable job created them. Agent configuration homes are
protected. Use one writer per output, check the result, and require human
visual/audio review before publishing.

## Optional model calls and network use

Ordinary local FFmpeg editing and color grading need no account, model SDK or
API key. Kinocut's optional vision calls default to `KINOCUT_VISION_MODE=off`.
For observations with your chosen provider, prepare local images through
Kinocut and inspect them with the host agent's image tools, including local
models. Kinocut does not automatically inherit the host's model configuration.

Kinocut's own optional product-description adapter requires an
Anthropic-compatible endpoint and explicit local or remote configuration.
The separate sampled-frame Anthropic QC path also requires explicit remote
permission and configuration. A local/custom product route cannot activate it.

Installing packages downloads dependencies. URL inputs download requested media;
font and model-weight features may fetch assets from GitHub. Explicit Revideo
installation runs `npm ci` and may download renderer/browser dependencies.
Revideo telemetry defaults off. Hyperframes is a separately installed CLI:
Kinocut sets telemetry opt-outs, skips passive update checks and disables
implicit capture/snapshot model analysis. Docker rendering and browser previews
without a verified opt-out require explicit telemetry consent.

These controls are not a network sandbox. Inspect executable scenes and project
assets before use. See the
[vision and network policy](https://github.com/KyaniteLabs/kinocut/blob/master/docs/VISION_PRIVACY.md)
for configuration, supported preview versions and limits.

[Documentation](https://github.com/KyaniteLabs/kinocut#readme) ·
[Release notes](https://github.com/KyaniteLabs/kinocut/releases) ·
[Issues](https://github.com/KyaniteLabs/kinocut/issues) ·
[Website](https://kinocut.dev/)
