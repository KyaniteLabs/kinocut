# Kinocut on Omarchy (Arch Linux + Hyprland)

Run Kinocut's guarded local video editing, Edit-Bay cinema-glass review UIs, and
live Omarchy theme sync on Arch / Hyprland with zero cloud account or API key.

All published launch pins below stay on **`kinocut==2.5.0`**.

## 1. Prerequisites

```bash
sudo pacman -S ffmpeg uv
uv tool install kinocut==2.5.0
uvx --from kinocut==2.5.0 kino doctor
```

Or run the helper script (add `--dry-run` to preview without changing anything):

```bash
./packaging/omarchy/install-omarchy.sh --dry-run
./packaging/omarchy/install-omarchy.sh --browser chromium --extension-id <32-CHAR-EXTENSION-ID>
```

The script checks `uv` / `ffmpeg` / `ffprobe` (printing Arch install hints
without running `sudo`), optionally registers the Chromium/Brave/Chrome Native
Messaging host, and runs `kino theme set omarchy` when `kino` is on `PATH`.

## 2. Live Omarchy Theme Sync (Hyprland / Waybar)

Enable automatic tracking of `~/.local/state/omarchy/current` (modern Omarchy)
with fallback to `~/.config/omarchy/current` (legacy); override with
`KINOCUT_OMARCHY_DIR`:

```bash
kino theme set omarchy
kino theme omarchy --json
kino theme status
```

How Kinocut maps your active Omarchy theme (bounded reads <= 64 KiB, zero shell
execution, falls back to `ecn2-bath` / `dark` when Omarchy is absent):

| Omarchy signal | Kinocut system | Polarity |
| --- | --- | --- |
| `theme/light.mode` marker, `mode = "light"` in `colors.toml`, or parsed background luma > 140 | `silver-halide` (`01 Calcite`) | `light` |
| Warm name (`kanagawa`, `gruvbox`, `rose-pine`, `ristretto`, `sunset`, `crimson`, `solarized-dark-warm`, `ember`, `ruby`) or warm red/amber accent hue | `safelight-fixer` (`03 Safelight`) | `dark` |
| Cool / basalt / cyan dark themes (`tokyo-night`, `catppuccin`, `nord`, `everforest`, `matte-black`, `osaka-jade`, default) | `ecn2-bath` (`02 Edit Bay`) | `dark` |

## 3. Chromium / Brave / Chrome Companion

1. Load `extensions/chrome/` unpacked at `chrome://extensions` (or `brave://extensions` / `chromium://extensions`) with Developer mode enabled.
2. Copy the 32-character extension ID.
3. Register the local Native Messaging host (`tech.kyanitelabs.kinocut`):

```bash
./packaging/omarchy/install-omarchy.sh --browser chromium --extension-id <EXTENSION_ID>
# or directly:
python3 -m kinocut.native_messaging --install --browser brave --extension-id <EXTENSION_ID>
```

When connected, the popup syncs Edit-Bay theme state with the local host via the
`theme` Native Messaging action (`op: "get" | "set"`), including live Omarchy
resolution. When disconnected, it continues offline using `chrome.storage.local`.

## 4. MCP Host Wiring

Use the same published stdio launcher across hosts on Omarchy:

- **Claude Code:** `claude mcp add kinocut -- uvx --from kinocut==2.5.0 kino --mcp`
- **Codex CLI (`~/.codex/config.toml`):** `command = "uvx"`, `args = ["--from", "kinocut==2.5.0", "kino", "--mcp"]`
- **OpenCode (`~/.config/opencode/opencode.json`):** `command: ["uvx", "kinocut==2.5.0"]`
- **T3 Code:** copy `plugins/kinocut/t3-code/.mcp.json` into the environment's MCP settings
- **Hermes Agent & Desktop:** `hermes plugins install kinocut`

## 5. Edit-Bay Cinema-Glass GUI Workflows

| Surface | Entry point | Theme support |
| --- | --- | --- |
| Compact QC review card | `video_review_card` / `render_review_card` | Active `kino theme` + Omarchy |
| Projection-gate & blinded A/B review UI | `write_review_surface` / `write_blinded_review_surface` | `kinocut-fonts.css` + `B` switches bays, Bay Inspector (`Shift+B`) |
| Audio A/B audition page | `build_ab_audition` (`kinocut.audio_sync`) | Active `kino theme` |
| CLI theme control | `kino theme list\|status\|set\|mode\|solid\|css\|omarchy` | `theme.json` (`0600`) |
