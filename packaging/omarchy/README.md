# Kinocut on Omarchy (Arch Linux + Hyprland)

Run Kinocut's guarded local video editing, Edit-Bay cinema-glass review UIs, and
live Omarchy theme follow on Arch / Hyprland with zero cloud account or API key.

All published launch pins below stay on **`kinocut==2.6.1`**.

## 1. Install

```bash
sudo pacman -S ffmpeg uv
uv tool install kinocut==2.6.1
uvx --from kinocut==2.6.1 kino doctor
```

`uv tool` keeps Kinocut, and the `mcp` package it needs, in an environment of its
own, apart from the system packages. Arch users can also build the AUR recipe in
`packaging/aur` once a release that runs on mcp 2.x is on PyPI.

## 2. Hook Kinocut into Omarchy

One command does all of it (add `--dry-run` to see what it would write):

```bash
kino theme omarchy --install
```

- **Theme follow.** Kinocut's theme follows Omarchy's. After every theme switch,
  and every light/dark change, Omarchy runs the hook Kinocut put at
  `~/.config/omarchy/hooks/theme-set.d/kinocut`, and a review page or audition
  deck already open picks up the new theme within about 1.5 seconds.
- **Launcher entry.** *Kinocut Studio* appears in the launcher (`Super+Space`),
  with its icon, and opens the Edit Bay on a clip when a file is dropped on it.
- **Agent skill.** The `kinocut` skill is linked into `~/.agents/skills`,
  `~/.claude/skills`, `~/.codex/skills`, `~/.pi/agent/skills`,
  `~/.gemini/config/skills`, `~/.hermes/skills` and every Hermes profile's
  skills folder, the way Omarchy links its own skills. A folder of your own
  named `kinocut` in one of them is left alone.

Each piece can be left out (`--no-hook`, `--no-launcher`, `--no-skill`,
`--no-follow`). `kino theme omarchy --remove` takes every piece out again. The
install and the removal each replace or remove a piece only while it is still
Kinocut's own, judged right before the rename by its device, inode, file type and
change time, so a file that is not Kinocut's is left in place. An install whose
folder cannot be used, a skills folder that is a symlink to a missing path
included, refuses before it writes anything.

The helper script does the same and can also register the browser Companion:

```bash
./packaging/omarchy/install-omarchy.sh --dry-run
./packaging/omarchy/install-omarchy.sh --browser chromium --extension-id <32-CHAR-EXTENSION-ID>
```

## 3. Live theme follow and the theme mapping

Kinocut reads `~/.local/state/omarchy/current` (modern Omarchy), falling back to
`~/.config/omarchy/current` (legacy); override with `KINOCUT_OMARCHY_DIR`. To see
what it resolves, and whether every piece above is in place:

```bash
kino theme omarchy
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

## 4. Chromium / Brave / Chrome Companion

1. Load `extensions/chrome/` unpacked at `chrome://extensions` (or `brave://extensions` / `chromium://extensions`) with Developer mode enabled.
2. Copy the 32-character extension ID.
3. Register the local Native Messaging host (`tech.kyanitelabs.kinocut`):

```bash
./packaging/omarchy/install-omarchy.sh --browser chromium --extension-id <EXTENSION_ID>
# or directly (using kino's own interpreter so uv tool installs resolve kinocut):
"$(head -n1 "$(command -v kino)" | sed 's/^#!//')" -m kinocut.native_messaging --install --browser brave --extension-id <EXTENSION_ID>
```

When connected, the popup syncs Edit-Bay theme state with the local host via the
`theme` Native Messaging action (`op: "get" | "set"`), including live Omarchy
resolution. When disconnected, it continues offline using `chrome.storage.local`.

## 5. MCP Host Wiring

Use the same published stdio launcher across hosts on Omarchy:

- **Claude Code:** `claude mcp add kinocut -- uvx --from kinocut==2.6.1 kino --mcp`
- **Codex CLI (`~/.codex/config.toml`):** `command = "uvx"`, `args = ["--from", "kinocut==2.6.1", "kino", "--mcp"]`
- **OpenCode (`~/.config/opencode/opencode.json`):** `command: ["uvx", "kinocut==2.6.1"]`
- **T3 Code:** copy `plugins/kinocut/t3-code/.mcp.json` into the environment's MCP settings
- **Hermes Agent & Desktop:** `hermes plugins install kinocut`

## 6. Edit-Bay Cinema-Glass GUI Workflows

| Surface | Entry point | Theme support |
| --- | --- | --- |
| Compact QC review card | `video_review_card` / `render_review_card` | Active `kino theme` + Omarchy |
| Projection-gate & blinded A/B review UI | `write_review_surface` / `write_blinded_review_surface` | `kinocut-fonts.css` + `B` switches bays, Bay Inspector (`Shift+B`); follows the live theme when opened from disk |
| Audio A/B audition page | `build_ab_audition` (`kinocut.audio_sync`) | Active `kino theme`; follows the live theme when opened from disk |
| CLI theme control | `kino theme list\|status\|set\|mode\|solid\|css\|omarchy` | `theme.json` (`0600`) |

## 7. The Edit Bay, recordings, notices, checks

```bash
kino review-ui --open --media cut.mp4            # the launcher entry's call: open the bay on a clip
kino review-ui --open --latest-recording         # the newest Omarchy screen recording
kino review-ui --open                            # an empty bay; drop a rendered cut on the page
```

The bay lives in Kinocut's own review folder (`~/.mcp-video/review`, or
`$KINOCUT_DATA_DIR/review`). A clip is linked beside the page as `media.<ext>`,
never copied. To put the newest recording one keypress away, add a line to
`~/.config/hypr/bindings.lua`:

```lua
o.bind("SUPER + ALT + K", "Kinocut: review the last screen recording", "kino review-ui --open --latest-recording")
```

A `kino` command that runs for ten seconds or longer posts a desktop notice when
it finishes, through `omarchy notification send`, or `notify-send` where Omarchy's
notifier is absent. Lookups and viewers (`doctor`, `info`, `theme`, `review-ui`)
stay quiet, and `KINOCUT_NOTIFY=0` turns notices off.

`kino doctor` shows an Omarchy section on Omarchy: the Omarchy version, the
active theme and the bay it maps to, and the state of the follow, hook, launcher,
skill and notifier. Its `vaapi` row tries each render node with one real frame until one encodes,
so a machine whose FFmpeg lists `h264_vaapi` without a usable encoder is told
so. Kinocut reads VA-API; it does not route exports through it yet, and uses its
fallback encoder there.
