# Install Kinocut Across Platforms

All configurations below launch the published **2.6.0** local stdio MCP server via [uv](https://docs.astral.sh/uv/) (`uvx`) with Kinocut's default **18-tool** surface (8 hot-path tools, 8 operation families, `list_operations`, and `describe_operation`).

**Prerequisites:** [FFmpeg](https://ffmpeg.org/) on `PATH` and `uv` (or `pip install kinocut==2.6.0`). Verify your machine with:

```bash
uvx --from kinocut==2.6.0 kino doctor
```

To expose a named profile or every tool by name, add `"KINOCUT_TOOLS": "profile:editor"` or `"KINOCUT_TOOLS": "all"` to your client's server environment block and restart the host. See [INSTALL.md](INSTALL.md) for optional extras.

---

## VS Code & GitHub Copilot

- **One-click install:** <a href="vscode:mcp/install?%7B%22name%22%3A%22kinocut%22%2C%22command%22%3A%22uvx%22%2C%22args%22%3A%5B%22--from%22%2C%22kinocut%3D%3D2.6.0%22%2C%22kino%22%2C%22--mcp%22%5D%7D">Install Kinocut in VS Code</a>
- **Workspace config:** copy [examples/vscode_mcp.json](../examples/vscode_mcp.json) to `.vscode/mcp.json`:

```json
{
  "servers": {
    "kinocut": {
      "type": "stdio",
      "command": "uvx",
      "args": ["--from", "kinocut==2.6.0", "kino", "--mcp"]
    }
  }
}
```

## Cursor

- **One-click install:** <a href="cursor://anysphere.cursor-deeplink/mcp/install?name=kinocut&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyItLWZyb20iLCJraW5vY3V0PT0yLjYuMCIsImtpbm8iLCItLW1jcCJdfQ%3D%3D">Install Kinocut in Cursor</a>
- **Manual config (`.cursor/mcp.json` or `~/.cursor/mcp.json`):**

```json
{
  "mcpServers": {
    "kinocut": {
      "command": "uvx",
      "args": ["--from", "kinocut==2.6.0", "kino", "--mcp"]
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
args = ["--from", "kinocut==2.6.0", "kino", "--mcp"]
```

Codex skill metadata lives in [skills/kinocut/agents/openai.yaml](../skills/kinocut/agents/openai.yaml) and [skills/kinocut-repurpose/agents/openai.yaml](../skills/kinocut-repurpose/agents/openai.yaml).

## Windsurf

Add Kinocut to `~/.codeium/windsurf/mcp_config.json`:

```json
{
  "mcpServers": {
    "kinocut": {
      "command": "uvx",
      "args": ["--from", "kinocut==2.6.0", "kino", "--mcp"]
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
        "args": ["--from", "kinocut==2.6.0", "kino", "--mcp"]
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
      "args": ["--from", "kinocut==2.6.0", "kino", "--mcp"],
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
      "command": ["uvx", "kinocut==2.6.0"],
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
claude mcp add kinocut -- uvx --from kinocut==2.6.0 kino --mcp
```

**Claude Desktop (`claude_desktop_config.json`):** copy [examples/claude_mcp_config.json](../examples/claude_mcp_config.json), or build the local `.mcpb` desktop extension as documented in [MCPB.md](MCPB.md).

## Gemini CLI

Add Kinocut to `~/.gemini/settings.json` (or install via the repository's [gemini-extension.json](../gemini-extension.json)):

```json
{
  "mcpServers": {
    "kinocut": {
      "command": "uvx",
      "args": ["kinocut==2.6.0"]
    }
  }
}
```

## Chrome Companion Extension

The local Chrome Companion MV3 extension lives under [extensions/chrome/](../extensions/chrome/README.md) (and is published as a deterministic archive at [`kinocut-chrome-companion-latest.zip`](https://kyanitelabs.github.io/kinocut/downloads/kinocut-chrome-companion-latest.zip) with [`.sha256`](https://kyanitelabs.github.io/kinocut/downloads/kinocut-chrome-companion-latest.zip.sha256)) and talks to your local Kinocut installation over Chrome Native Messaging (`tech.kyanitelabs.kinocut`) with zero remote server or account.

1. Install the local CLI: `pip install kinocut==2.6.0` (or `brew install kyanitelabs/tap/kinocut`, or `pip install -e .` from this checkout).
2. Download and unzip [`kinocut-chrome-companion-latest.zip`](https://kyanitelabs.github.io/kinocut/downloads/kinocut-chrome-companion-latest.zip) (or use `extensions/chrome/` from this checkout), load it as an unpacked extension at `chrome://extensions` (Developer mode), and copy its 32-character extension ID.
3. Register the local Native Messaging host manifest: `python -m kinocut.native_messaging --install --extension-id <EXTENSION_ID>`.
   - On Windows, `--install` and `--uninstall` automatically register and remove `HKCU\Software\<Browser>\NativeMessagingHosts\tech.kyanitelabs.kinocut` for Chrome, Chromium, Brave, and Edge (skipped when `--target-dir` is explicitly overridden unless requested programmatically).

## Homebrew (macOS & Linux)

Install via the official KyaniteLabs Homebrew tap (depends on `ffmpeg` and `uv`; invokes `uvx --from kinocut==2.6.0` so Python packages stay isolated):

```bash
brew install kyanitelabs/tap/kinocut
kino doctor
```

## Nix & Arch Linux (AUR)

- **Nix Flake (hermetic with `ffmpeg` bundled):** `nix run github:KyaniteLabs/kinocut -- doctor` (or `-- --mcp` for stdio MCP mode). Supported systems: `x86_64-linux`, `aarch64-linux`, `x86_64-darwin`, `aarch64-darwin`.
- **Arch Linux / Omarchy (`PKGBUILD`):** A recipe lives at [packaging/aur/PKGBUILD](../packaging/aur/PKGBUILD), built from the published PyPI sdist against the system's `python-mcp` (2.x). Its `check()` completes a real MCP handshake, which releases older than the mcp 2.x port (2.5.0 and earlier) fail; as of 2.5.1, it builds against system `python-mcp` 2.x, or install on Arch with `uv tool install` (below).

## Omarchy (Arch / Hyprland)

Run Kinocut natively on Omarchy with live theme follow, a launcher entry, a desktop notice when a long command finishes, and zero cloud account:

1. Install: `sudo pacman -S ffmpeg uv && uv tool install kinocut==2.6.0`. `uv tool` keeps Kinocut and its own `mcp` in an isolated environment, apart from the system Python packages.
2. Hook Kinocut into Omarchy: `kino theme omarchy --install` (preview with `--dry-run`). It hooks the theme switch, adds a **Kinocut Studio** entry to the launcher (`Super+Space`) with its icon, links the `kinocut` skill into every agent's skill directory, and switches the theme to follow Omarchy. `kino theme omarchy --remove` takes all of it out again.
3. Check it: `kino doctor` shows an Omarchy section (version, theme, follow, hook, launcher, skill, notifier, VA-API).
4. Optional, for the Chromium/Brave/Chrome Companion: `./packaging/omarchy/install-omarchy.sh --browser chromium --extension-id <EXTENSION_ID>` (supports `--dry-run` and `--skip-theme`).

Open the Edit Bay on the newest screen recording with `kino review-ui --open --latest-recording`. To bind it to a key, add one line to `~/.config/hypr/bindings.lua`:

```lua
o.bind("SUPER + ALT + K", "Kinocut: review the last screen recording", "kino review-ui --open --latest-recording")
```

See [packaging/omarchy/README.md](../packaging/omarchy/README.md) for the theme-mapping table, the launcher and skill details, and MCP host wiring.

## Edit-Bay Cinema-Glass GUI & Theme Parity Across Hosts

All hosts launch the same published `kinocut==2.6.0` runtime and share the Edit-Bay cinema-glass theme engine (`01 Calcite` / `02 Edit Bay` / `03 Safelight`, plus `omarchy` live follow, `kino theme`, and self-hosted fonts):

| Host / Surface | Launcher / Package | Edit-Bay Cinema-Glass GUI | Theme Control & Sync |
| --- | --- | --- | --- |
| Hermes Desktop | `hermes plugins install kinocut` | Inline QC card + Studio drawer + renders pane | `kino theme` + Studio drawer (`01`/`02`/`03`) |
| T3 Code | `plugins/kinocut/t3-code/.mcp.json` | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| Claude Code / Desktop MCPB | `uvx --from kinocut==2.6.0 kino --mcp` / `.mcpb` | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| Codex CLI | `uvx --from kinocut==2.6.0 kino --mcp` | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| Cursor | `uvx --from kinocut==2.6.0 kino --mcp` | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| OpenCode | `uvx kinocut==2.6.0` | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| Gemini CLI | `uvx kinocut==2.6.0` | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| Kimi Code | `plugins/kinocut/kimi.plugin.json` (`uvx kinocut==2.6.0`) | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| MiniMax | `plugins/kinocut/.minimax-plugin/plugin.json` (`uvx kinocut==2.6.0`) | `video_review_card`, `review.html`, `build_ab_audition` | `kino theme` (`theme.json` / env) |
| Chrome / Chromium / Brave Companion | `extensions/chrome/` + Native Messaging | MV3 popup with `B` switching bays and Bay Inspector (`Shift+B`) | Bidirectional `theme` Native Messaging sync + offline `chrome.storage.local` |
| Omarchy (Arch / Hyprland) | `kino theme omarchy --install` (launcher entry) | Companion + `review.html` + `video_review_card` | Follows the live theme through Omarchy's own theme-set hook (`~/.local/state/omarchy/current`, falling back to `~/.config/omarchy/current`) |
