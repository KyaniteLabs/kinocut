# Kinocut plugin

![Kinocut icon](icon.png)

Guarded local video editing for AI agents. The plugin adds the Kinocut MCP
server and two skills (`kinocut`, `kinocut-repurpose`) to your agent.

Plugin bundle **2.6.1** pins the separately versioned Kinocut runtime
**2.6.1** (210 MCP tools / 180 CLI; 18-tool default registration). The legacy
`mcp-video` compatibility package **1.6.32** installs that same runtime.
Catalog entries use the bundle version; launchers use the runtime version.

The Hermes catalog listing is a separate pin: `scripts/repin_marketplaces.sh`
updates it to launch `kinocut==2.6.1` through uvx (210 MCP tools / 180 CLI).
Check the live catalog entry before quoting its currently served version.

Local FFmpeg editing and color grading need no account or API key. Network use
depends on the features you choose:

- The first launch downloads Kinocut and its dependencies from PyPI.
- `kino doctor` asks PyPI whether a newer Kinocut release exists; `--offline` or
  `KINOCUT_OFFLINE=1` skips that check.
- URL inputs download the requested media.
- Font and model-weight features download assets from GitHub when needed.
- Optional Kinocut model calls default off. When explicitly enabled, legacy product
  descriptions send the selected image to an Anthropic-compatible endpoint; the
  separate sampled-frame quality-check worker uses Anthropic.
- Revideo dependency installation runs `npm ci` and may download renderer dependencies.
  Revideo telemetry defaults off; only an explicit operator
  `KINOCUT_REVIDEO_TELEMETRY=true` enables it.
- Hyperframes is a separate CLI. Kinocut disables its telemetry and passive update
  checks by default, removes known provider credentials from its child environment,
  and disables implicit capture/snapshot model analysis. With telemetry off, browser
  previews require verified CLI 0.8.104 or 0.8.140. Docker rendering and other preview
  versions require explicit operator `KINOCUT_HYPERFRAMES_TELEMETRY=true` consent.

These controls are not a network sandbox. Project code, assets, requested URLs and
dependency installation can still access the network. Review optional features
before using them.

## Known issues

- Website capture (`hyperframes_capture`) downloads the requested page and its assets to local disk; captured page text is untrusted content for the agent. Provider captioning of captures is disabled (`--skip-vision`).
- Platform URLs (YouTube, Vimeo and similar) download through yt-dlp when the operator has installed it; without yt-dlp those downloads fail with an install hint. yt-dlp's own network behavior is outside these controls.

## Vision review and provider choice

Keep `KINOCUT_VISION_MODE=off` unless you choose to enable a legacy adapter.
An inherited API key or `use_ai=true` cannot override that setting. To use Hermes's
chosen provider, prepare local frames with `video_thumbnail` or `video_qc_vision`
and inspect them through Hermes's image tools. Local product colors
(`image_analyze_product(use_ai=false)`) need the `image` extra, which this plugin's
launcher does not install; to use them, change the launcher to
`uvx --from 'kinocut[image]==2.6.1' kinocut`. Hermes owns its model selection, credentials
and fallback policy; Kinocut's MCP process does not automatically inherit them.

The optional product adapter supports explicit `local` and `remote` modes and
speaks either the Anthropic-compatible Messages protocol or OpenAI-compatible
chat completions. Local mode requires a loopback endpoint and has no cloud
fallback; there, semantic QC uses a loopback OpenAI-compatible endpoint and never
the Anthropic cloud worker.
Missing model support must be reported as unavailable; host observations do not
turn an unevaluated Kinocut assessment into a scored pass. See the
[vision and network policy](https://github.com/KyaniteLabs/kinocut/blob/v2.6.1/docs/VISION_PRIVACY.md) for configuration and limits.

Prefer new output paths, and give them as absolute paths: Hermes runs the server
inside the plugin's install folder, so relative paths are refused. Never target
credentials, session files, the Hermes home or agent configuration directories.

## Requirements

- [uv](https://docs.astral.sh/uv/)
- FFmpeg and ffprobe on `PATH`
- Python 3.11 or newer (uv installs it if needed)

Check your setup with `uvx kinocut==2.6.1 doctor`.

## Claude installation

Claude Code and Cowork run the pinned `uvx kinocut==2.6.1` launcher.
The Python project and `uv.lock` in the repository's `packaging/claude-plugin/`
directory record exact core dependency versions, public PyPI sources and artifact
hashes for directory review. They live outside this folder, so hosts that read a
plugin's `pyproject.toml` as its dependencies install nothing extra. The directory's
locked-launcher check requires this plain pinned command, without environment
overrides or dependency-file options.

uvx pins Kinocut itself and resolves its dependencies when creating a tool
environment; it does not consume that uv.lock. That lock is an audit
snapshot. uv caches the environment outside the installed plugin files.

The first launch downloads the dependencies from PyPI. Later launches
reuse that environment. This does not bundle FFmpeg or optional AI packages.
Cursor, MiniMax, Kimi and Agent Plugins hosts retain the pinned
`uvx kinocut==2.6.1` launcher below.

Claude's directory still requires manual review for registry package launchers,
including locked ones. The lock documents a dependency snapshot; it does not guarantee
approval or a Verified badge. The directory-only icon, documentation, support,
privacy and terms fields are intentional listing metadata.

### Install from a repository checkout

In Claude Code, run these commands from the repository root.

```
/plugin marketplace add ./
/plugin install kinocut@kyanitelabs-kinocut
```

For Codex, run these commands from the same checkout.

```sh
codex plugin marketplace add .
codex plugin add kinocut@kyanitelabs-kinocut
```

## What's in this folder

| Agent | Files |
| --- | --- |
| Claude Code / Cowork | `.claude-plugin/plugin.json`, `.mcp.json`, `skills/` |
| Hermes Agent and other Agent Plugins v1 hosts | `plugin.json`, `mcp.json`, `skills/` |
| OpenClaw / ClawHub | Claude Code layout above, bundled icon |
| Grok Build | Claude Code layout above |
| ZCode | Installs from the Claude Code marketplace |
| MiniMax | `.minimax-plugin/plugin.json`, `kinocut.mcp.json`, bundled icon |
| Hermes Desktop | `desktop/plugin.js` (beside `mcp.json`; one unified package) |
| Cursor | Repository marketplace manifest, `.cursor-plugin/plugin.json`, `mcp.json`, `skills/` |
| Kimi Code | `kimi.plugin.json`, `skills/` |
| OpenCode | Configuration in `opencode-plugin/README.md` |

## What the Hermes integration is

For Hermes, the integration is the MCP server plus two skills. It has no native
hooks. The only Desktop piece is the opt-in status item and renders pane described below.

## Hermes Desktop

The same package ships a Hermes Desktop half, `desktop/plugin.js`, beside
`mcp.json`. Hermes copies it to its desktop plugin folder when the package is
installed; there is no separate install.

For Hermes Desktop Tier 2, upgrade an older catalog install with
`hermes plugins update kinocut` once the catalog offers the unified `2.6.1`
bundle. Reopen Desktop and enable the pane. Updating a standalone MCP
server alone does not install the Desktop plugin.

It is opt-in. Turn it on under Capabilities > Plugins > Kinocut. Once on, it shows:

- an inline `TOOL_MEDIA_RENDERER_AREA` video QC card with audio, safe-zone overlay toggle, and Approve & export / Run QC / Re-cut buttons;
- a `tool-panel` Studio drawer with `9:16` safe-zone and caption-band guides, QC badges, and Edit-Bay `01 Calcite` / `02 Edit Bay` / `03 Safelight` theme controls;
- a status bar item with live render progress (`Kinocut video_trim 42%`, then a
  brief check mark or cross when the call finishes); and
- a "Kinocut renders" pane with active renders, the last ten outcomes and
  separate lookup activity. Open it from the right sidebar, render status
  button, or "Kinocut: Show renders" command.

When enough progress samples arrive, the pane estimates time remaining.
Finished rows show elapsed time and output size when reported; failed rows
show the cause when available. The pane reads no files or credentials.

Its file buttons act on a click: **Copy path** writes a render path to the
clipboard, **Reveal** shows the file in your file manager, and **Save copy**
saves a copy through the app's native save dialog. The pane keeps the render
list in plugin storage and the theme choice in local storage, and may announce a
finished or failed render through the desktop pet when the host offers one.

## Edit-Bay cinema-glass GUI & theme parity

Across MCP hosts, CLI, and Desktop panes, Kinocut's HTML review surfaces
(`video_review_card`, `review.html` projection-gate and blinded A/B UI via
`write_review_surface` / `write_blinded_review_surface` with shared
`kinocut-fonts.css`, and `build_ab_audition`) share the same Edit-Bay
cinema-glass themes (`01 Calcite` = `silver-halide`, `02 Edit Bay` = `ecn2-bath`,
`03 Safelight` = `safelight-fixer`).
Manage the persisted theme from any shell with:

```bash
kino theme list
kino theme set ecn2-bath --mode auto
kino theme set omarchy   # follow ~/.local/state/omarchy/current (legacy: ~/.config/omarchy/current)
```

Every plugin host runs **Kinocut 2.6.1** on `mcp>=2.3,<3` with native MCP 2.x features
(capability-gated form elicitation on `video_direct_apply` and `output_exists` overwrites,
stage-named progress notifications, bounded async tasks via `tasks/get`/`list`/`result`/`cancel`,
`cache_hints`, and `serverInfo` `websiteUrl`/`icons`), the streaming/vectorized engine
(`186.76x` aggregate FFmpeg peak heap drop up to `1,716.79x`, `45.20x` 9-kernel DSP speedup,
`300.20x` warm Revideo cache, `2.07x` faster lazy `Client` import), and optional
`KINOCUT_COMPACT_SCHEMAS=1` (`-29.2%` full `tools/list` bytes: `165,949 -> 117,516 B`
tool array, `165,959 -> 117,526 B` wrapped response, `~12k` fewer tokens per turn on `mcp 2.4.1`). See the
[2.6.1 release notes](../../docs/status/2026-12-29-2.6.1-release-notes.md).

## Manual setup for any MCP client

Clients can also use the pinned configuration directly:

```json
{
  "mcpServers": {
    "kinocut": { "command": "uvx", "args": ["kinocut==2.6.1"] }
  }
}
```

## Narrowing the tool list

Kinocut registers 210 MCP tools. The default registration is 18 tools that
reach all of them (8 hot-path tools, 8 operation families, `list_operations`
and `describe_operation`), and `KINOCUT_TOOLS=all` (or a profile) exposes the rest. A host tool
allowlist reduces the schemas sent with each model request. For Hermes, this small inspection-and-trim set
goes in `mcp_servers` in your Hermes `config.yaml`:

```yaml
mcp_servers:
  kinocut:
    command: uvx
    args: ["kinocut==2.6.1"]
    # video_thumbnail (below) is a profile tool, not part of the default
    # 18 tools: select the editor profile explicitly (117 tools).
    # The plugin's own .mcp.json launch deliberately stays on the
    # environment-unset 18-tool default.
    env:
      KINOCUT_TOOLS: profile:editor
    tools:
      include: [search_tools, video_info, video_trim, video_thumbnail]
      resources: false
      prompts: false
```

Hermes uses this explicit, same-name server configuration in preference to the
plugin's launcher. Keep its version aligned with the plugin's `mcp.json` when
updating. Run `/reload-mcp` after changing the configuration. Use server-native
tool names in `include`, and add the edit and quality-check tools your workflow
needs. `search_tools` helps discover names; it does not enable excluded tools or
hide schemas by itself. See the [Hermes MCP configuration reference](https://hermes-agent.nousresearch.com/docs/reference/mcp-config-reference/).

Plugin hosts that start the server from this plugin's `mcp.json` get the
default 18 tools. Editor-profile operations such as `video_repurpose_plan` and
`video_repurpose` are still callable there through their operation family
(`video_plan_ops`). The skills say so, and say that
`KINOCUT_TOOLS=profile:editor` plus a server restart lists them by name.

For other hosts, use their tool-filtering controls if available.

## Want it set up for you?

KyaniteLabs installs and configures Hermes Agent setups for a fixed price: <https://kyanitelabs.tech/hermes-setup>

## Links

- Website: https://kinocut.dev/
- Source and issues: https://github.com/KyaniteLabs/kinocut
- License: Apache-2.0

Kinocut is an independent project by KyaniteLabs and is not endorsed by Nous Research.
