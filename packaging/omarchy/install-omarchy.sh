#!/usr/bin/env bash
set -euo pipefail

# Kinocut installer helper for Omarchy (Arch Linux + Hyprland).
# Prints pacman/yay hints instead of escalating privileges automatically.

DRY_RUN=0
SKIP_THEME=0
EXT_ID=""
BROWSER="chromium"
RUNTIME_PIN="kinocut==2.6.1"
# The first Kinocut that knows `kino theme omarchy --install` (the pinned runtime may not yet).
OMARCHY_INSTALL_FIRST_VERSION="2.5.1"

usage() {
  cat <<'EOF'
Usage: install-omarchy.sh [options]

Options:
  --extension-id <id>   Register Chrome/Chromium/Brave Native Messaging host (32 chars, a-p)
  --browser <name>      Target browser: chromium (default), chrome, brave, edge
  --skip-theme          Do not run `kino theme omarchy --install`
  --dry-run             Print actions without modifying system state
  -h, --help            Show this help
EOF
}

while (($# > 0)); do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --skip-theme) SKIP_THEME=1; shift ;;
    --extension-id)
      [[ $# -ge 2 ]] || { echo "error: --extension-id requires a value" >&2; exit 2; }
      EXT_ID="$2"
      shift 2
      ;;
    --browser)
      [[ $# -ge 2 ]] || { echo "error: --browser requires a value" >&2; exit 2; }
      BROWSER="$2"
      shift 2
      ;;
    -h|--help) usage; exit 0 ;;
    *) echo "error: unknown option" >&2; usage >&2; exit 2 ;;
  esac
done

case "$BROWSER" in
  chrome|chromium|brave|edge) ;;
  *) echo "error: --browser must be one of chrome, chromium, brave, edge" >&2; exit 2 ;;
esac

if [[ -n "$EXT_ID" && ! "$EXT_ID" =~ ^[a-p]{32}$ ]]; then
  echo "error: --extension-id must be 32 lowercase characters (a-p)" >&2
  exit 2
fi

run_cmd() {
  if ((DRY_RUN)); then
    printf '[dry-run] %s\n' "$*"
  else
    "$@"
  fi
}

echo "== Kinocut Omarchy setup (${RUNTIME_PIN}) =="

if command -v uv >/dev/null 2>&1 || command -v uvx >/dev/null 2>&1; then
  echo "[ok] uv/uvx found"
else
  echo "[hint] uv not found. Install on Arch/Omarchy: sudo pacman -S uv"
fi

if command -v ffmpeg >/dev/null 2>&1 && command -v ffprobe >/dev/null 2>&1; then
  echo "[ok] ffmpeg and ffprobe found"
else
  echo "[hint] ffmpeg/ffprobe not found. Install on Arch/Omarchy: sudo pacman -S ffmpeg"
fi

# Same lookup order as kino (kinocut.omarchy_theme): KINOCUT_OMARCHY_DIR when set,
# then the modern state directory, then the legacy config directory.
OMARCHY_DIR="${KINOCUT_OMARCHY_DIR:-}"
OMARCHY_DIR="${OMARCHY_DIR/#\~/$HOME}"
if [[ -z "$OMARCHY_DIR" ]]; then
  OMARCHY_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/omarchy/current"
  if [[ ! -d "$OMARCHY_DIR" && -d "${XDG_CONFIG_HOME:-$HOME/.config}/omarchy/current" ]]; then
    OMARCHY_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/omarchy/current"
  fi
fi

if [[ -d "$OMARCHY_DIR" ]]; then
  echo "[ok] Omarchy current theme directory detected: ${OMARCHY_DIR}"
else
  echo "[info] Omarchy theme directory not found; kino will fall back to ecn2-bath (dark)"
  echo "[info] Non-standard Omarchy layout? Set KINOCUT_OMARCHY_DIR to its current theme directory"
fi

if [[ -n "$EXT_ID" ]]; then
  PYTHON_BIN=""
  if command -v kino >/dev/null 2>&1; then
    KINO_PATH="$(command -v kino)"
    KINO_SHEBANG="$(head -n 1 "$KINO_PATH" 2>/dev/null || true)"
    if [[ "$KINO_SHEBANG" == '#!'* ]]; then
      CAND_PY="${KINO_SHEBANG#\#!}"
      CAND_PY="${CAND_PY#"${CAND_PY%%[![:space:]]*}"}"
      if [[ "$CAND_PY" != *"/env "* && -x "$CAND_PY" ]] && "$CAND_PY" -c 'import kinocut.native_messaging' >/dev/null 2>&1; then
        PYTHON_BIN="$CAND_PY"
      fi
    fi
  fi
  if [[ -z "$PYTHON_BIN" ]]; then
    for cand in python3 python; do
      if command -v "$cand" >/dev/null 2>&1 && "$cand" -c 'import kinocut.native_messaging' >/dev/null 2>&1; then
        PYTHON_BIN="$(command -v "$cand")"
        break
      fi
    done
  fi
  if [[ -z "$PYTHON_BIN" ]]; then
    PYTHON_BIN="$(command -v python3 || command -v python || true)"
  fi
  if [[ -z "$PYTHON_BIN" ]]; then
    echo "error: python3 is required to register the Native Messaging host" >&2
    exit 1
  fi
  echo "== Registering Native Messaging host (${BROWSER}) =="
  run_cmd "$PYTHON_BIN" -m kinocut.native_messaging --install --extension-id "$EXT_ID" --browser "$BROWSER"
else
  echo "[info] Skipping Native Messaging host registration (pass --extension-id <id> to enable)"
fi

if ((SKIP_THEME)); then
  echo "[info] Skipping Omarchy integration (--skip-theme)"
elif command -v kino >/dev/null 2>&1; then
  # Feature-detect without triggering SIGPIPE under `set -o pipefail`.
  OMARCHY_HELP="$(kino theme omarchy --help 2>&1 || true)"
  if ! printf '%s\n' "$OMARCHY_HELP" | grep -q -- '--install'; then
    echo "error: the kino on PATH (the pinned ${RUNTIME_PIN}) does not know 'kino theme omarchy --install'" >&2
    echo "error: that flag first ships in Kinocut ${OMARCHY_INSTALL_FIRST_VERSION}; upgrade the kino on PATH (uv tool install --force ${RUNTIME_PIN}) and rerun, or pass --skip-theme" >&2
    exit 1
  fi
  echo "== Hooking Kinocut into Omarchy: theme follow, launcher entry, agent skill =="
  extra=()
  ((DRY_RUN)) && extra=(--dry-run)
  # ${extra[@]+...} keeps `set -u` happy on Bash 4.3 and older when the array is empty.
  run_cmd kino theme omarchy --install ${extra[@]+"${extra[@]}"}
else
  echo "[hint] kino CLI not on PATH. Install with: uv tool install ${RUNTIME_PIN}"
  echo "[hint] Then: kino theme omarchy --install"
fi

echo "== Done =="
