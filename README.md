<p align="center">
  <a href="https://kinocut.dev/">
    <img src="assets/kinocut-hero.webp" alt="Kinocut - guardrailed video editing for AI agents" width="100%">
  </a>
</p>

<!-- mcp-name: tech.kyanitelabs/kinocut -->

<h1 align="center">Kinocut</h1>

<p align="center">
  <strong>Your agent edits the video. You approve the cut.</strong><br>
  A local, guardrailed video-editing MCP server, Python client and <code>kino</code> CLI.
  Free, Apache-2.0. Formerly mcp-video.
</p>

<p align="center">
  <strong>On Hermes:</strong> <code>hermes plugins install kinocut</code>, then see the
  <a href="plugins/kinocut/README.md">Hermes plugin guide</a>. Other agents: see Install below.
</p>

<p align="center">
  <a href="https://pypi.org/project/kinocut/"><img src="https://img.shields.io/pypi/v/kinocut.svg" alt="PyPI"></a>
  <a href="https://kinocut.dev/"><img src="https://img.shields.io/badge/site-kinocut.dev-0A0A0A" alt="kinocut.dev"></a>
  <a href="https://github.com/KyaniteLabs/kinocut/actions/workflows/ci.yml"><img src="https://github.com/KyaniteLabs/kinocut/actions/workflows/ci.yml/badge.svg?branch=master" alt="GitHub CI"></a>
  <img src="https://img.shields.io/badge/MCP-210%20tools-orange.svg" alt="210 MCP tools in the published package">
  <img src="https://img.shields.io/badge/CLI-180%20commands-orange.svg" alt="180 CLI commands in the published package">
  <img src="https://img.shields.io/badge/python-3.11%2B-blue.svg" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/license-Apache%202.0-blue.svg" alt="Apache 2.0">
</p>

You tell your agent, *"cut the best 45 seconds of this interview into a captioned vertical
short."* Without help, the agent guesses FFmpeg flags, overwrites your source, and hands
back a file it never looked at.

Kinocut gives the agent typed tools instead. Every edit is checked before FFmpeg runs, writes
to a new file unless you allow an overwrite, and returns a structured result the agent can
inspect. Quality gates catch black frames, silence and bad loudness before you see the cut,
and a **Video Receipt** records what was asked, what ran and what changed.

Everything runs on your machine. No account, no upload, no credits.

## Install

Kinocut needs [FFmpeg](https://ffmpeg.org/) on your `PATH` (`brew install ffmpeg`,
`sudo apt install ffmpeg`, or `winget install ffmpeg`).

Add it to Claude Code:

```bash
claude mcp add kinocut -- uvx --from kinocut==2.6.1 kino --mcp
```

Or to any MCP client that reads a JSON config (Claude Desktop, Cursor, Windsurf, Zed):

```json
{
  "mcpServers": {
    "kinocut": {
      "command": "uvx",
      "args": ["--from", "kinocut==2.6.1", "kino", "--mcp"]
    }
  }
}
```

Or install with Homebrew (macOS and Linux):

```bash
brew install kyanitelabs/tap/kinocut
kino doctor
```

Or install the package from PyPI and check your machine:

```bash
pip install kinocut==2.6.1
kino doctor
```

`kino doctor` lists which features are ready and what each missing one needs. Optional
features install as extras; the [install matrix](docs/INSTALL.md) lists them all.

- **One-click & multi-platform setup:** <a href="vscode:mcp/install?%7B%22name%22%3A%22kinocut%22%2C%22command%22%3A%22uvx%22%2C%22args%22%3A%5B%22--from%22%2C%22kinocut%3D%3D2.6.1%22%2C%22kino%22%2C%22--mcp%22%5D%7D">Install in VS Code</a> · <a href="cursor://anysphere.cursor-deeplink/mcp/install?name=kinocut&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyItLWZyb20iLCJraW5vY3V0PT0yLjYuMSIsImtpbm8iLCItLW1jcCJdfQ%3D%3D">Install in Cursor</a> · [Chrome Companion ZIP](https://kyanitelabs.github.io/kinocut/downloads/kinocut-chrome-companion-latest.zip) · [All platforms](docs/INSTALL_PLATFORMS.md) (T3 Code, Codex CLI, Windsurf, Zed, Cline/Roo Code, OpenCode, Hermes, Gemini CLI, Omarchy).

For Claude Desktop extension installs, `python3 scripts/build-mcpb.py` builds a local `.mcpb`
from `mcpb/`. It is unsigned and labeled **user-configured-local-access**: it launches your
own Python environment, still needs Node and FFmpeg, and is not a sandbox. See
[docs/MCPB.md](docs/MCPB.md).

## What your agent sees

An agent pays for every tool description it reads, on every turn. Kinocut keeps the default
list small and puts the rest one call away.

| Mode | Set with | Tools listed | What's in it |
| --- | --- | ---: | --- |
| Default | nothing | 18 | 8 hot-path tools, 8 operation families, `list_operations`, `describe_operation` |
| Profile | `KINOCUT_TOOLS=profile:editor` (19 profiles) | varies | One job's tools by name, plus the families |
| Everything | `KINOCUT_TOOLS=all` | 212 | Every tool by its own name |

The hot path is `video_info`, `video_trim`, `video_merge`, `video_add_text`,
`video_add_audio`, `video_extract_frame`, `video_shorts` and `video_doctor`.

The eight families (`video_edit_ops`, `video_effects_ops`, `audio_ops`, `video_ai_ops`,
`image_ops`, `video_qc_ops`, `video_plan_ops`, `platform_ops`) reach every other operation
in the catalog. The agent calls `list_operations` to see what a family can do and
`describe_operation` to fetch one operation's full schema. Family dispatch runs the same
code as the named tool, so the results are identical. See
[MCP operation families](docs/MCP_TOOL_FAMILIES.md).

The 18-tool default listing is 22,983 bytes of JSON. The full 212-tool catalog is 167,483 bytes
(measured with `python scripts/mcp_surface_baseline.py`; the published catalog is 165,959 bytes,
117,526 with `KINOCUT_COMPACT_SCHEMAS=1`, `-29.2%`, about `12k` fewer tokens a turn at four bytes a token).

## Native MCP 2.x

Kinocut 2.6.1 uses MCP 2.x natively across stdio and Streamable HTTP (`mcp>=2.3,<3`, verified on `2.3.0` and `2.4.1`) without changing any tool input schema or synchronous Python call:

- **Form elicitation:** Elicitation-capable clients prompt you directly before `video_direct_apply(confirm=False)` runs or before an `output_exists` overwrite replaces a file. Declines, cancellations, and transport errors fail closed; older clients keep dry-run and refusal behavior unchanged.
- **Stage-named progress:** Long tools emit `starting`, `palettegen`, `normalize`, `filtergraph`, `encode`, `render`, and `complete` progress notifications while keeping existing 1-arg and 2-arg callbacks compatible.
- **Async task lifecycle:** Task-augmented `tools/call` jobs run inside a bounded in-memory store (`MAX_ACTIVE_TASKS=8`, `MAX_STORED_TASKS=64`) exposing `tasks/get`, `tasks/list`, `tasks/result`, and `tasks/cancel` with `io.modelcontextprotocol/related-task` metadata.
- **Discovery and cache hints:** `serverInfo` declares `websiteUrl` (`https://kinocut.dev/`) and PNG/SVG `icons`. List responses emit `cache_hints` on `2026-07-28` (`tools/list`, `prompts/list`, and `resources/templates/list` at `300_000 ms` public; `resources/list` at `60_000 ms` private).

## Fast, lean and built for real media

The engine replaces buffered FFmpeg/Python loops with `O(1)` streaming sinks,
vectorized NumPy/SciPy DSP, disk-cached probes, and lazy imports — keeping full quality and
pure-Python fallbacks intact (measured on Apple Silicon, Python 3.14.6, FFmpeg 9.1):

| Hot path | Before | After | Gain |
| --- | ---: | ---: | ---: |
| Highlight discovery PCM RMS sink | `503.77 ms` / `379,016.4 KiB` | `8.04 ms` / `220.8 KiB` | **`62.63x` time · `1,716.79x` RAM** |
| 3-sink FFmpeg streaming aggregate | `578,291.9 KiB` peak heap | `3,096.5 KiB` peak heap | **`186.76x` less RAM** |
| Stem recombination (`recombine_stems`) | `327.18 ms` / `22,970.2 KiB` | `3.06 ms` / `4,268.2 KiB` | **`106.79x` faster · `5.38x` less RAM** |
| 9-kernel DSP & media aggregate | `3,827.36 ms` / `649,105.9 KiB` | `84.67 ms` / `34,839.4 KiB` | **`45.20x` faster · `18.63x` less RAM** |
| Warm Revideo dependency cache | `109.00 ms` | `0.36 ms` | **`300.20x` faster** |
| MP4 faststart table (50k chunks) | `11.936 ms` | `0.042 ms` | **`284.2x` faster** |
| Native POSIX C `process_guardian` | `15.57 ms/spawn` | `4.54 ms/spawn` | **`3.43x` faster** |
| Cold `Client.trim` encoder probes | `483.5 ms` (4 spawns) | `188.4 ms` (2 spawns) | **`2.57x` faster** |
| Cold `import kinocut.client` | `190.0 ms` | `91.9 ms` | **`2.07x` faster** |

Plus stream-copy AAC concat joins that open at `start_time=0.000000`, automatic 10-bit HLG/PQ HDR → `bt709`
SDR tone-mapping where FFmpeg has the `zscale` and `tonemap` filters (`KINOCUT_PRESERVE_10BIT=1` keeps 10-bit
HEVC; files FFmpeg cannot tone-map keep their HDR tags), coarse-time-base frame cuts with Display-Matrix JSON
decoding, zero-extra core safety without `numpy`/`Pillow`/`PyYAML`, and `-aac_tns 0` FFmpeg 9.1 true-peak
compliance. Current release details: [2.6.1 release notes](docs/status/2026-12-29-2.6.1-release-notes.md) ·
[engine benchmarks](docs/status/2026-12-26-2.5.0-release-notes.md).

## Review a cut where you already are

- **Hermes Desktop chat.** `video_review_card` writes an HTML card with a player (or contact sheet),
  up to four stills, duration, resolution, codec and measured loudness (for a cut up to 15 minutes
  long), and buttons: Approve &
  export, Recheck audio, Adjust grade, Dig in, Try another range. `video_export`,
  `video_trim`, `video_merge` and `video_shorts` return one with their result unless you
  pass `review=False`. An opt-in Desktop plugin shows live render progress in the status bar and a
  "Kinocut renders" pane. See [the Hermes plugin](plugins/kinocut/README.md).
- **A paired Hermes Gadget TV.** The plugin skill can put the cut on the TV and map the
  remote's Approve and Reject to Approve & export and Try another range. The TV needs a URL
  it can fetch; Kinocut does not serve one.
- **Anywhere else.** `kino release-checkpoint clip.mp4` writes a thumbnail, a storyboard
  and a pass/fail quality report next to the clip.
- **Edit-Bay Cinema-Glass GUI.** Six offline surfaces share one
  zero-network optical theme system (`kino theme`):
  - **Projection-gate `review.html` & blinded A/B split-wipe** (`kino review-ui`) — live `<canvas>`
    video-bleed backlight, sprocket-rail gates (`1.85:1` / `16:9` / `9:16`), interactive wipe seam,
    and `B` to switch bays (`Shift+B` opens the Bay Inspector).
  - **Audio audition deck** (`kinocut.audio_sync.build_ab_audition`) — per-stem procedural waveforms
    and equal-step LUFS meters.
  - **Inline review card** (`video_review_card`) — `13 KB` of CSS, `62 KB` with its fonts.
  - **Hermes Desktop Studio** (`plugins/kinocut/desktop/plugin.js`) — host-token glass, `9:16`
    safe-zone + `78% / 90% / 92%` caption guides, and live render ETA pane.
  - **Chrome / Chromium / Brave MV3 Companion** ([download ZIP](https://kyanitelabs.github.io/kinocut/downloads/kinocut-chrome-companion-latest.zip) · `extensions/chrome/`) — toolbar popup with
    `B` bay switching, Bay Inspector (`Shift+B`) and live bidirectional `theme` Native Messaging sync.
  Pick from three darkroom-calibrated bay grades (**`01 Calcite`**, **`02 Edit Bay`** default,
  **`03 Safelight`**), Light/Dark polarities, `.kc-solid` opaque mode, or live **`omarchy`**
  follow on Omarchy (`kino theme omarchy --install` hooks the theme switch, adds the launcher entry
  and links the skill) — all with bundled OFL WOFF2 fonts (`-49.7 KB/page` shared stylesheet) and
  verified `6×11` optical contrast over `#000000` and `#ffffff` frames (`D1..D3 >= 11.75:1`,
  `D4` glass `>= 5.21:1`). See [design system](docs/DESIGN-SYSTEM.md).

## Just say what you want

Give your agent ordinary words. It passes them verbatim to `video_direct`, reads
back the assumptions in one sentence, and asks the plan's single question if
present. After you say yes, it calls `video_direct_apply(plan=plan, confirm=true)`.
On the default surface both are operations of `video_plan_ops`. Planning probes the
source and never renders or saves files. Hermes already turns voice notes into
text; an optional `audio_path` voice memo uses the existing local transcription
path only when no text direction is supplied.

- "Tighten this up and cut the dead air" → remove silence with short sound margins.
- "Make me a 30 second vertical for TikTok with captions" → keep up to the first
  30 seconds, resize to 1080×1920, transcribe the final timing, then burn captions.
- "It's too quiet, skip the first 5 seconds" → trim the opening, then normalize to -14 LUFS.

Use `kino direct "make it punchier and give me a thumbnail" -i in.mp4 -o out.mp4`
to review JSON. Add `--apply` to execute; an unanswered question keeps it in review.
Paths supplied through MCP must be absolute. Intermediate clips, subtitle sidecars,
and the thumbnail use deterministic names beside the output. Keep the returned
plan JSON in your agent conversation; KinoCut does not store it.

The plan discloses defaults and unknown phrases. Shortening keeps the beginning
after cleanup; it does not choose the best moment. Reframing uses a center crop
and requires visual review. Muting silences all sound; separate music removal is
left unrecognized because it needs model inference. Caption generation and voice
memo transcription require the optional local transcription dependency. No speech
means caption steps are skipped and receipts identify the actual final video.

## What it can do

| Job | Where to start |
| --- | --- |
| Trim, merge, caption, resize, convert, overlay, crop, speed | Hot path and `video_edit_ops` |
| One-call vertical shorts from chosen ranges | `video_shorts` |
| Podcast or stream to Shorts, Reels and TikTok packages | [Tutorial](docs/TUTORIAL_PODCAST_TO_SHORTS.md), [stream-to-shorts](docs/STREAM_SHORTS.md) |
| Loudness, quality and release gates | `video_qc_ops`, [quality evidence](docs/QUALITY_EVIDENCE.md) |
| Multi-step jobs from one JSON spec, resumable | [Workflow engine](docs/WORKFLOWS.md) |
| Diagnose and repair a damaged clip without changing its story | [Video rescue](docs/RESCUE.md) |
| Review and salvage AI-generated video | [AI-video review](docs/AI_VIDEO_REVIEW_AND_SALVAGE.md) |
| A two-cam edit from one stitched 360 MP4 | [360 assembly](docs/360_ASSEMBLY.md) |
| Cut a product out of a still or turntable video | [Product matte](docs/PRODUCT_MATTE.md) |
| Match and grade a set of stills to a hero image | [Still plates](docs/STILL_PLATES.md) |
| Mix, duck, master and check speech audio | [Audio mixing](docs/AUDIO_MIXING.md), [sound mixes](docs/SOUND_MIX_REQUESTS.md) |
| Code-driven motion graphics | Hyperframes and Revideo tools, see [tool reference](docs/TOOLS.md) |
| Signed provenance on final exports | [C2PA](docs/C2PA_PROVENANCE.md) |

The same engine sits behind all three interfaces:

```python
from kinocut import Client

kino = Client()
clip = kino.trim("interview.mp4", start="00:02:15", duration=45)
kino.ai_transcribe(clip.output_path, output_srt="captions.srt")
captioned = kino.subtitles(clip.output_path, subtitle_file="captions.srt")
vertical = kino.resize(captioned.output_path, aspect_ratio="9:16")
kino.release_checkpoint(vertical.output_path)
```

```bash
kino info interview.mp4         # or: kino info -i interview.mp4
kino trim interview.mp4 -s 00:02:15 -d 45
kino resize interview.mp4 -a 9:16 --fill-mode crop
kino release-checkpoint clip.mp4 --profile ui-capture-dark
```

Single-input CLI commands accept the input path either positionally or via `-i`/`--input`.

References: [MCP tools](docs/TOOLS.md) · [Python client](docs/PYTHON_CLIENT.md) ·
[CLI](docs/CLI_REFERENCE.md) · [Video Receipts](docs/VIDEO_RECEIPT.md) ·
[agent discovery](docs/AI_AGENT_DISCOVERY.md) · [all docs](docs/README.md) · [`llms.txt`](llms.txt)

## Safe by default

- **New files, not overwrites.** Writing over an existing file needs an explicit `overwrite`.
- **Checked before FFmpeg runs.** Filter ranges, merge compatibility, mix levels, overlay
  opacity and text timing are validated first, and errors end with the exact retry call.
- **No network calls you didn't ask for.** Optional model features are off until you turn
  them on; see [vision and network controls](docs/VISION_PRIVACY.md).
- **Nothing gets posted.** Kinocut renders and packages. Publishing stays with you.

What it won't do: Kinocut renders real media only. No generation adapter exists for
text-to-video or paid image generation, and caption speech uses local stock speech
(eSpeak NG), not a neural voice. The `kinocut_sound` program ships its thin S12 join; its
benchmark is 64 synthetic clips, not a full episode and not human listening approval.

## Releases

| | Version | Surface |
| --- | --- | --- |
| **Development tip** (unreleased, on `main`) | — | 212 MCP tools / 181 CLI commands: the voice conversation adapters (`video_conversation`, `video_conversation_capabilities`, `kino conversation`) over the V02 controller |
| **Published** on PyPI, npm, GHCR, Homebrew, and the MCP Registry | **2.6.1** (2026-12-29) | 210 MCP tools with `KINOCUT_TOOLS=all`, 18 by default, 180 CLI commands (MCP 2.x task cancellation/context, session isolation, family elicitation/progress, `.well-known` discovery, live claims, plus 5 zero-loss optimizations; [2.6.1 notes](docs/status/2026-12-29-2.6.1-release-notes.md)), plus Chrome Companion ZIP and T3 Code setup |
| **Previous release** | **2.6.0** (2026-12-29) | 210 MCP tools / 18 default / 180 CLI (native MCP 2.x elicitation, stage-named progress, async tasks, `cache_hints`, `serverInfo` metadata, plus #1042/#1046/#1048; [2.6.0 notes](docs/status/2026-12-29-2.6.0-release-notes.md)) |
| **Prior release** | **2.5.2** (2026-12-29) | 210 MCP tools / 18 default / 180 CLI (post-2.5.1 clock, zero-extra, snapshot, and release-guardrail fixes; [2.5.2 notes](docs/status/2026-12-29-2.5.2-release-notes.md)) |
| **Earlier release** | **2.5.1** (2026-12-29) | 210 MCP tools / 18 default / 180 CLI (`kino theme omarchy --install`, `mcp>=2.3,<3`, frame-cut/merge/body-swap/ownership fixes, Edit-Bay Cinema-Glass UI) |
| **Compatibility package** | `mcp-video==1.6.32` | Published compatibility release installs `kinocut==2.6.1` for anyone still on the old name |

Install from PyPI: the published 2.6.1 package includes the optional object-matte extra
(`kinocut[object-matte]==2.6.1`), which adds no new MCP tool.

**Releases up to 1.11.1 need `mcp<2`.** They do not cap the `mcp` package, so installed today they
pull mcp 2.x, which removed the module they import, and they cannot start. Pin `mcp<2` beside them.
1.12.0 and later cap it themselves, and 2.5.1+ run on mcp 2.x.

Full notes: [CHANGELOG.md](CHANGELOG.md) · [2.6.1 release notes](docs/status/2026-12-29-2.6.1-release-notes.md) · published [2.6.1 on PyPI](https://pypi.org/project/kinocut/2.6.1/)

| | |
| --- | --- |
| **Source** | [GitHub](https://github.com/KyaniteLabs/kinocut) (canonical) · [Forgejo](https://git.kyanitelabs.tech/KyaniteLabs/kinocut) (downstream mirror) |
| **MCP Registry** | [`tech.kyanitelabs/kinocut`](https://registry.modelcontextprotocol.io/v0/servers/tech.kyanitelabs%2Fkinocut/versions/latest) |
| **PyPI** | [`kinocut`](https://pypi.org/project/kinocut/) |
| **Homebrew** | [`kyanitelabs/tap/kinocut`](https://github.com/KyaniteLabs/homebrew-tap) |
| **Chrome Companion** | [`kinocut-chrome-companion-latest.zip`](https://kyanitelabs.github.io/kinocut/downloads/kinocut-chrome-companion-latest.zip) |
| **Site** | [kinocut.dev](https://kinocut.dev/) |
| **Runs on** | macOS, Linux, Windows, with Python 3.11+ and FFmpeg |

### Coming from mcp-video

The project was called mcp-video until 2026-07-10. The old import (`mcp_video`), command
(`mcp-video`), `MCP_VIDEO_*` variables and `~/.mcp-video` data directory still work. New
setups should use `kinocut`, `from kinocut import Client` and `kino`. See
[the rename notes](docs/RENAME.md).

## En español

Kinocut es un servidor MCP local para que tu agente de IA edite video con barreras de
seguridad: recorta, une, subtitula, mezcla audio, crea Shorts y revisa la calidad antes de
entregarte el corte. Nunca sobrescribe tus archivos sin permiso y no sube nada a la nube.
La versión publicada es **2.6.1**. Usa MCP 2.x de forma nativa (`mcp>=2.3,<3`: confirmación por
formulario con *elicitation*, progreso con nombre de etapa, tareas asíncronas, `cache_hints` y
metadatos de servidor), incluye instalación en Omarchy con un comando (`kino theme omarchy --install`),
cortes precisos bajo rotación y bases de tiempo gruesas, núcleo seguro sin extras opcionales
(`numpy`/`Pillow`/`PyYAML`), la interfaz offline **Edit-Bay Cinema-Glass**
(`kino theme`: `01 Calcite`, `02 Edit Bay`, `03 Safelight` y sincronización `omarchy`),
paquete Homebrew (`brew install kyanitelabs/tap/kinocut`), extensión Chrome Companion en ZIP,
reducción de hasta `1,716.79x` en RAM con streaming FFmpeg y aceleración de `45.20x` en DSP vectorizado.
Necesitas [FFmpeg](https://ffmpeg.org/) en el `PATH`.

```bash
brew install kyanitelabs/tap/kinocut   # o: pip install kinocut==2.6.1
kino doctor
claude mcp add kinocut -- uvx --from kinocut==2.6.1 kino --mcp
```

`kino doctor` te dice qué funciones están listas y qué falta instalar. La documentación
completa está en inglés; los mensajes de error principales son bilingües.

## Develop

```bash
git clone https://github.com/KyaniteLabs/kinocut.git
cd kinocut
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q -m "not slow and not hyperframes"
```

[Contributing](CONTRIBUTING.md) · [Testing](docs/TESTING.md) · [Security](SECURITY.md) ·
[Support](SUPPORT.md) · [Governance](GOVERNANCE.md) · [Maintainers](MAINTAINERS.md) · [Code of Conduct](CODE_OF_CONDUCT.md) ·
[Roadmap](ROADMAP.md)

Want a public MCP URL without opening router ports?
[hyperframes-selfhost](https://github.com/ismailkattakath/hyperframes-selfhost) is a
community Apache-2.0 reference stack (Tailscale Funnel, Caddy, Google OAuth). It is not
affiliated with KyaniteLabs; review it against your own threat model.

## Contributors

Kinocut is better because people outside the core team sent code and sharp bug reports.
A report with reproduction steps and a real traceback is a contribution, and every one is
credited here and in the [CHANGELOG](CHANGELOG.md).

- **[@guillaume-hestia-projekt](https://github.com/guillaume-hestia-projekt)**: 19 reproducible bug reports from building on `kinocut.Client` ([#546](https://github.com/KyaniteLabs/kinocut/issues/546)–[#578](https://github.com/KyaniteLabs/kinocut/issues/578)), plus fixes: FFmpeg children no longer inherit stdin ([#559](https://github.com/KyaniteLabs/kinocut/pull/559)), composite-layers canvas fps ([#558](https://github.com/KyaniteLabs/kinocut/pull/558)) and honest `normalize_audio` ([#569](https://github.com/KyaniteLabs/kinocut/pull/569)), shipped in 1.15.3. Their crop, trim, noise-floor, one-pass mixing and timed-layer patches were adapted into 1.16.0 ([#586](https://github.com/KyaniteLabs/kinocut/pull/586)).
- **[@WohaibHasan](https://github.com/WohaibHasan)**: absolute trim-end handling ([#493](https://github.com/KyaniteLabs/kinocut/pull/493)), Windows drive preservation ([#496](https://github.com/KyaniteLabs/kinocut/pull/496)) and portable UTF-8 CLI test capture ([#498](https://github.com/KyaniteLabs/kinocut/pull/498)).
- **[@Beritwu](https://github.com/Beritwu)**: frame-exact `create-from-images` with rational frame rates and list input ([#616](https://github.com/KyaniteLabs/kinocut/pull/616), shipped in 1.16.2), and the opt-in exact probe ([#599](https://github.com/KyaniteLabs/kinocut/pull/599), shipped in 1.16.5).
- **[@cnw-L](https://github.com/cnw-L)**: Windows drive paths survive the lavfi `movie=` filter ([#532](https://github.com/KyaniteLabs/kinocut/pull/532)), shipped in 1.15.3.
- **[@gerardoscaglia-creator](https://github.com/gerardoscaglia-creator)**: a Windows MCP-mode investigation ([#445](https://github.com/KyaniteLabs/kinocut/issues/445)) that exposed both diagnostics gaps fixed in 1.15.0, and the portable file-locking fix ([#446](https://github.com/KyaniteLabs/kinocut/pull/446)) that shipped with them.
- **[@pedropaav-art](https://github.com/pedropaav-art)**: Windows filter-option path escaping ([#458](https://github.com/KyaniteLabs/kinocut/pull/458)), shipped in 1.15.0.
- **[@linhaixin45-cmyk](https://github.com/linhaixin45-cmyk)**: a `kino doctor` Python-version floor with a visible install hint ([#459](https://github.com/KyaniteLabs/kinocut/pull/459)), shipped in 1.15.0.
- **[@betsmayank](https://github.com/betsmayank)**: the first merged external fix, so Hyperframes `init` no longer hangs under MCP without a TTY ([#361](https://github.com/KyaniteLabs/kinocut/pull/361)).
- **[@AnttonioAzevedo](https://github.com/AnttonioAzevedo)**: caught silence removal writing corrupt MP4s ([#467](https://github.com/KyaniteLabs/kinocut/issues/467), fixed in [#506](https://github.com/KyaniteLabs/kinocut/pull/506)).
- **[@Mimatovitch](https://github.com/Mimatovitch)**: reported the macOS process-cleanup regression ([#594](https://github.com/KyaniteLabs/kinocut/issues/594)), fixed in 1.16.1 ([#596](https://github.com/KyaniteLabs/kinocut/pull/596)).
- **[@Zoroassistant23](https://github.com/Zoroassistant23)**: investigated [#594](https://github.com/KyaniteLabs/kinocut/issues/594) and proposed a patch with macOS checks and a regression test ([#595](https://github.com/KyaniteLabs/kinocut/pull/595)).
- **[@austinwmson](https://github.com/austinwmson)**: identified that `remotion_still` lacked a runtime `props` parameter for data-driven still renders ([#306](https://github.com/KyaniteLabs/kinocut/issues/306)).
- **[@ismailkattakath](https://github.com/ismailkattakath)**: documented the self-hosted Kinocut MCP reference stack behind Tailscale Funnel and OAuth ([#432](https://github.com/KyaniteLabs/kinocut/issues/432)).
- **[@Dodothereal](https://github.com/Dodothereal)**: early external PR identifying missing ASS `PlayResX`/`PlayResY` headers on authored vertical subtitle burns ([#378](https://github.com/KyaniteLabs/kinocut/pull/378)).
- **@OyaAIProd** (account since deleted): early external PR contribution during the `mcp-video` to `Kinocut` transition.

## Want it set up for you?

KyaniteLabs installs and configures Hermes Agent setups for a fixed price: <https://kyanitelabs.tech/hermes-setup>

## License

Apache 2.0. See [LICENSE](LICENSE). Built on [FFmpeg](https://ffmpeg.org/),
[Hyperframes](https://hyperframes.io/) and the [Model Context Protocol](https://modelcontextprotocol.io/).

Made by [Simon Gonzalez De Cruz](https://github.com/simongonzalezdc) at
[KyaniteLabs](https://kyanitelabs.tech). Sibling projects:
[Epoch](https://github.com/KyaniteLabs/Epoch) (time estimates for agents),
[DialectOS](https://github.com/KyaniteLabs/DialectOS) (Spanish dialect localization) and
[checkyourself](https://github.com/KyaniteLabs/checkyourself) (production-readiness checks
for AI-built code). If Kinocut saved you editing hours: [ko-fi.com/kyanitelabs](https://ko-fi.com/kyanitelabs).
