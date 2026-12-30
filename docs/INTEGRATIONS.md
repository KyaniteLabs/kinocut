# Integrations

## Claude Code

```bash
pip install kinocut==2.6.1
claude mcp add kinocut -- uvx --from kinocut==2.6.1 kino --mcp
kino doctor
```

Then use prompts from [PROMPTS.md](PROMPTS.md) or `$kinocut` skill.

## Cursor

Add MCP server config:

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

Restart Cursor; confirm the 18 default tools appear; call `list_operations` with `trim`, `receipt` or `workflow` to find operations beyond them.

## Native MCP 2.x protocol support

Kinocut 2.6.1 requires `mcp>=2.3,<3` (verified on `2.3.0` and `2.4.1`) and speaks MCP 2.x
natively over stdio and Streamable HTTP:

- **Form elicitation:** Clients that advertise elicitation prompt directly before
  `video_direct_apply(confirm=False)` or an `output_exists` overwrite; declines, cancels,
  and transport errors fail closed. Other clients keep dry-run and refusal behavior unchanged.
- **Stage-named progress:** Emits `starting`, `palettegen`, `normalize`, `filtergraph`,
  `encode`, `render`, and `complete` without breaking existing callbacks.
- **Async task lifecycle:** Task-augmented `tools/call` jobs run in a bounded in-memory
  store (`MAX_ACTIVE_TASKS=8`, `MAX_STORED_TASKS=64`) supporting `tasks/get`, `tasks/list`,
  `tasks/result`, and `tasks/cancel`.
- **Metadata and cache hints:** `serverInfo` declares `websiteUrl` (`https://kinocut.dev/`)
  and PNG/SVG `icons`; `2026-07-28` list responses emit `cache_hints` (`300_000 ms` public
  for tools/prompts/templates, `60_000 ms` private for resources).

## Homebrew (macOS & Linux)

```bash
brew install kyanitelabs/tap/kinocut
kino doctor
```

## T3 Code

Configure `uvx --from kinocut==2.6.1 kino --mcp` in T3 Code's MCP settings (or load the
Claude Code plugin provider). See [plugins/kinocut/t3-code/README.md](../plugins/kinocut/t3-code/README.md).

## Hermes Agent & Hermes Desktop

```bash
hermes plugins install kinocut
```

Ships the MCP server, two skills (`kinocut`, `kinocut-repurpose`), and the opt-in Hermes
Desktop Studio pane (`9:16` safe-zone guides, inline QC card, live render ETA). See
[plugins/kinocut/README.md](../plugins/kinocut/README.md).

## Codex CLI

```toml
[mcp_servers.kinocut]
command = "uvx"
args = ["--from", "kinocut==2.6.1", "kino", "--mcp"]
```

Repo-local marketplace metadata lives in `.agents/plugins/marketplace.json`.

## Chrome / Chromium / Brave Companion (MV3)

Download the deterministic archive from
[`kinocut-chrome-companion-latest.zip`](https://kyanitelabs.github.io/kinocut/downloads/kinocut-chrome-companion-latest.zip)
([`.sha256`](https://kyanitelabs.github.io/kinocut/downloads/kinocut-chrome-companion-latest.zip.sha256)),
load it unpacked at `chrome://extensions`, and register the Native Messaging host:

```bash
python -m kinocut.native_messaging --install --extension-id <EXTENSION_ID>
```

Supports `B` bay switching, Bay Inspector (`Shift+B`), and bidirectional `theme` sync with
`kino theme`. See [extensions/chrome/README.md](../extensions/chrome/README.md) and
[INSTALL_PLATFORMS.md](INSTALL_PLATFORMS.md) for Windsurf, Zed, Cline, Roo Code, OpenCode,
Kimi Code, MiniMax, Nix, AUR, and Omarchy.

## Generic MCP client (stdio)

Command: `uvx`

Args: `--from kinocut==2.6.1 kino --mcp`

Transport: stdio

Registry id: `tech.kyanitelabs/kinocut`.

## Gemini CLI

Current supported Gemini CLI releases support MCP servers directly. Add this to
the appropriate settings file (project `.gemini/settings.json` or user
`~/.gemini/settings.json`):

```json
{
  "mcpServers": {
    "kinocut": {
      "command": "uvx",
      "args": ["--from", "kinocut==2.6.1", "kino", "--mcp"],
      "trust": false
    }
  }
}
```

Alternatively, use the current Gemini CLI's project-scoped configuration command:

```bash
gemini mcp add --scope project kinocut uvx -- --from kinocut==2.6.1 kino --mcp
gemini mcp list
```

Install FFmpeg, verify `kino doctor`, then use `/mcp` in Gemini CLI to inspect
connection status and discovered tools. Retain the client's workspace trust and
tool-confirmation controls. Start with a metadata-only inspection; a registered
optional tool does not establish that its model or provider is available.

Kinocut runs the media operation locally through stdio. The host agent may send
prompts and returned tool results to its model provider. Local execution alone
does not establish zero data egress: review the client's settings and the exact
tool result before passing private transcripts, frames, paths or media bytes.

The Google Gen AI Python SDK also documents **experimental** MCP session support.
That is a separate SDK integration, not a guarantee for every Gemini product or
the Live API. Native Gemini CLI MCP setup does not require an OpenAPI gateway.
A hosted gateway would need its own authentication, path confinement, resource
limits and data-boundary design.

Primary references: [Gemini CLI MCP documentation](https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/mcp-server.md)
and [Google Gen AI Python SDK](https://github.com/googleapis/python-genai#model-context-protocol-mcp-support-experimental).

## Host plugin packages

MCP transport and host plugin packaging are different contracts. Claude plugins,
Gemini CLI extensions and Agent Plugins have host-specific manifests and supported
components. Follow the selected client's current documentation; one `plugin.json`
does not establish compatibility with every agent client. Kinocut's existing MCP
configuration is sufficient for the direct stdio integrations above.

## Python automation / CI

```bash
pip install kinocut==2.6.1
python -c "from kinocut import Client; print(Client().info('clip.mp4'))"
```

CI tips:

- Install FFmpeg in the job image  
- Run `kino doctor --json` and assert `required_ok`  
- Optional: `python scripts/golden_path.py` on a runner with FFmpeg  

## Hyperframes

Optional code-to-video path. Needs Node 22+ and Hyperframes CLI.  
Post-process renders with Kinocut FFmpeg tools. See tool reference Hyperframes section in [TOOLS.md](TOOLS.md).

## FFmpeg

Required system dependency — not bundled. Kinocut wraps FFmpeg with validation and guardrails; it does not replace installing FFmpeg.

## MCPB / Desktop

Staged package in `mcpb/`. Not a fully self-contained native bundle yet. [MCPB.md](MCPB.md).

## Compatibility

Former `mcp-video` CLI/import/env still work during the compatibility window. [RENAME.md](RENAME.md).
