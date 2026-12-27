# Install Kinocut Across Platforms

All configurations below launch the published **2.5.0** local stdio MCP server via [uv](https://docs.astral.sh/uv/) (`uvx`) with Kinocut's default **18-tool** surface (8 hot-path tools, 8 operation families, `list_operations`, and `describe_operation`).

**Prerequisites:** [FFmpeg](https://ffmpeg.org/) on `PATH` and `uv` (or `pip install kinocut==2.5.0`). Verify your machine with:

```bash
uvx --from kinocut==2.5.0 kino doctor
```

To expose a named profile or every tool by name, add `"KINOCUT_TOOLS": "profile:editor"` or `"KINOCUT_TOOLS": "all"` to your client's server environment block and restart the host. See [INSTALL.md](INSTALL.md) for optional extras.

---

## VS Code & GitHub Copilot

- **One-click install:** <a href="vscode:mcp/install?%7B%22name%22%3A%22kinocut%22%2C%22command%22%3A%22uvx%22%2C%22args%22%3A%5B%22--from%22%2C%22kinocut%3D%3D2.5.0%22%2C%22kino%22%2C%22--mcp%22%5D%7D">Install Kinocut in VS Code</a>
- **Workspace config:** copy [examples/vscode_mcp.json](../examples/vscode_mcp.json) to `.vscode/mcp.json`:

```json
{
  "servers": {
    "kinocut": {
      "type": "stdio",
      "command": "uvx",
      "args": ["--from", "kinocut==2.5.0", "kino", "--mcp"]
    }
  }
}
```

## Cursor

- **One-click install:** <a href="cursor://anysphere.cursor-deeplink/mcp/install?name=kinocut&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyItLWZyb20iLCJraW5vY3V0PT0yLjUuMCIsImtpbm8iLCItLW1jcCJdfQ%3D%3D">Install Kinocut in Cursor</a>
- **Manual config (`.cursor/mcp.json` or `~/.cursor/mcp.json`):**

```json
{
  "mcpServers": {
    "kinocut": {
      "command": "uvx",
      "args": ["--from", "kinocut==2.5.0", "kino", "--mcp"]
    }
  }
}
```

Cursor marketplace bundle manifests also live in [plugins/kinocut/.cursor-plugin/plugin.json](../plugins/kinocut/.cursor-plugin/plugin.json).

## T3 Code

Use the [local T3 Code integration](../plugins/kinocut/t3-code/README.md) to configure
Kinocut in T3's MCP settings or load it in the Claude Code provider.

## Codex CLI

Add Kinocut to `~/.codex/config.toml` (template: [examples/codex_config.toml](../examples/codex_config.toml)):

```toml
[mcp_servers.kinocut]
command = "uvx"
args = ["--from", "kinocut==2.5.0", "kino", "--mcp"]
```

Codex skill metadata lives in [skills/kinocut/agents/openai.yaml](../skills/kinocut/agents/openai.yaml) and [skills/kinocut-repurpose/agents/openai.yaml](../skills/kinocut-repurpose/agents/openai.yaml).

## Windsurf

Add Kinocut to `~/.codeium/windsurf/mcp_config.json`:

```json
{
  "mcpServers": {
    "kinocut": {
      "command": "uvx",
      "args": ["--from", "kinocut==2.5.0", "kino", "--mcp"]
    }
  }
}
```

## Zed

Add Kinocut under `context_servers` in your Zed `settings.json`:

```json
{
  "context_servers": {
    "kinocut": {
      "command": {
        "path": "uvx",
        "args": ["--from", "kinocut==2.5.0", "kino", "--mcp"]
      }
    }
  }
}
```

## Cline & Roo Code

Add Kinocut to `cline_mcp_settings.json` (Cline) or `.roo/mcp.json` (Roo Code):

```json
{
  "mcpServers": {
    "kinocut": {
      "command": "uvx",
      "args": ["--from", "kinocut==2.5.0", "kino", "--mcp"],
      "disabled": false
    }
  }
}
```

## OpenCode

Copy [plugins/kinocut/opencode-plugin/opencode.json](../plugins/kinocut/opencode-plugin/opencode.json) into your project root or `~/.config/opencode/opencode.json`, or load `plugins/kinocut/opencode-plugin/index.js`. See [plugins/kinocut/opencode-plugin/README.md](../plugins/kinocut/opencode-plugin/README.md).

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "kinocut": {
      "type": "local",
      "command": ["uvx", "kinocut==2.5.0"],
      "enabled": true
    }
  }
}
```

## Hermes Agent & Hermes Desktop

Install the unified Hermes plugin (MCP server, skills, and opt-in Desktop renders pane):

```bash
hermes plugins install kinocut
```

For manual `config.yaml` setup or tool allowlists, see [plugins/kinocut/README.md](../plugins/kinocut/README.md).

## Claude (Claude Code & Claude Desktop)

**Claude Code:**

```bash
claude mcp add kinocut -- uvx --from kinocut==2.5.0 kino --mcp
```

**Claude Desktop (`claude_desktop_config.json`):** copy [examples/claude_mcp_config.json](../examples/claude_mcp_config.json), or build the local `.mcpb` desktop extension as documented in [MCPB.md](MCPB.md).

## Gemini CLI

Add Kinocut to `~/.gemini/settings.json` (or install via the repository's [gemini-extension.json](../gemini-extension.json)):

```json
{
  "mcpServers": {
    "kinocut": {
      "command": "uvx",
      "args": ["kinocut==2.5.0"]
    }
  }
}
```

## Chrome Companion Extension

The local Chrome Companion MV3 extension lives under [extensions/chrome/](../extensions/chrome/README.md) and talks to your local Kinocut installation over Chrome Native Messaging (`tech.kyanitelabs.kinocut`) with zero remote server or account.

1. Install the local CLI: `pip install kinocut==2.5.0` (or `pip install -e .` from this checkout).
2. Load `extensions/chrome/` as an unpacked extension at `chrome://extensions` (Developer mode) and copy its 32-character extension ID.
3. Register the local Native Messaging host manifest: `python -m kinocut.native_messaging --install --extension-id <EXTENSION_ID>`.
   - On Windows, `--install` and `--uninstall` automatically register and remove `HKCU\Software\<Browser>\NativeMessagingHosts\tech.kyanitelabs.kinocut` for Chrome, Chromium, Brave, and Edge (skipped when `--target-dir` is explicitly overridden unless requested programmatically).

## Nix & Arch Linux (AUR)

- **Nix Flake (hermetic with `ffmpeg` bundled):** `nix run github:KyaniteLabs/kinocut -- doctor` (or `-- --mcp` for stdio MCP mode). Supported systems: `x86_64-linux`, `aarch64-linux`, `x86_64-darwin`, `aarch64-darwin`.
- **Arch Linux / Omarchy (`PKGBUILD`):** Build locally from [packaging/aur/PKGBUILD](../packaging/aur/PKGBUILD) via `cd packaging/aur && makepkg -si` (tracks the currently published `2.5.0` PyPI sdist). See [packaging/aur/README.md](../packaging/aur/README.md) for maintainer checksum refresh instructions.

## Omarchy (Arch / Hyprland)

Run Kinocut natively on Omarchy with live Hyprland/Waybar theme sync, Chromium/Brave Companion support, and zero cloud account:

1. Install prerequisites: `sudo pacman -S ffmpeg uv && uv tool install kinocut==2.5.0`
2. Run the helper script: `./packaging/omarchy/install-omarchy.sh --browser chromium --extension-id <EXTENSION_ID>` (supports `--dry-run` and `--skip-theme`).
3. Enable live theme tracking: `kino theme set omarchy` (inspect with `kino theme omarchy --json`).

See [packaging/omarchy/README.md](../packaging/omarchy/README.md) for the full Omarchy theme-mapping table and MCP host wiring.

## Edit-Bay Cinema-Glass GUI & Theme Parity Across Hosts

All hosts launch the same published `kinocut==2.5.0` runtime and share the Edit-Bay cinema-glass theme engine (`01 Calcite` / `02 Edit Bay` / `03 Safelight`, plus `omarchy` live follow, `kino theme`, and self-hosted fonts):

| Host / Surface | Launcher / Package | Edit-Bay Cinema-Glass GUI | Theme Control & Sync |
| --- | --- | --- | --- |
| Hermes Desktop | `hermes plugins install kinocut` | Inline QC card + Studio drawer + renders pane | `kino theme` + Studio drawer (`01`/`02`/`03`) |
| T3 Code | `plugins/kinocut/t3-code/.mcp.json` | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| Claude Code / Desktop MCPB | `uvx --from kinocut==2.5.0 kino --mcp` / `.mcpb` | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| Codex CLI | `uvx --from kinocut==2.5.0 kino --mcp` | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| Cursor | `uvx --from kinocut==2.5.0 kino --mcp` | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| OpenCode | `uvx kinocut==2.5.0` | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| Gemini CLI | `uvx kinocut==2.5.0` | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| Kimi Code | `plugins/kinocut/kimi.plugin.json` (`uvx kinocut==2.5.0`) | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| MiniMax | `plugins/kinocut/.minimax-plugin/plugin.json` (`uvx kinocut==2.5.0`) | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| Chrome / Chromium / Brave Companion | `extensions/chrome/` + Native Messaging | MV3 popup with `B` switching bays and Bay Inspector (`Shift+B`) | Bidirectional `theme` Native Messaging sync + offline `chrome.storage.local` |
| Omarchy (Arch / Hyprland) | `packaging/omarchy/install-omarchy.sh` | Companion + `review.html` + `video_review_card` | `kino theme set omarchy` (live `~/.local/state/omarchy/current`, falling back to `~/.config/omarchy/current`) |
