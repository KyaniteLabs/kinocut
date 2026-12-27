"""Live Omarchy (Arch / Hyprland) theme detection for Kinocut film-chemistry themes."""

from __future__ import annotations

import colorsys
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

OMARCHY_SYSTEM_ID = "omarchy"
OMARCHY_MAX_READ_BYTES = 65_536
OMARCHY_THEME_FILES: tuple[str, ...] = ("colors.toml", "alacritty.toml", "hyprland.conf", "waybar.css")

_WARM_NAME_RE = re.compile(
    r"(?:kanagawa|gruvbox|rose[-_]?pine|ristretto|sunset|crimson|solarized[-_]?dark[-_]?warm|ember|ruby)",
    re.IGNORECASE,
)
_BG_HEX_RE = re.compile(
    r"(?:^|[\s;{])(?:background|bg|base00|base|window[-_]?bg|bg0)\s*[:=]\s*['\"]?#([0-9a-fA-F]{6})\b",
    re.IGNORECASE | re.MULTILINE,
)
_ACCENT_HEX_RE = re.compile(
    r"(?:^|[\s;{])(?:accent|primary|col\.active_border|border[-_]?active|active|color1|red|orange|highlight)"
    r"\s*[:=]\s*['\"]?(?:rgba?\(|#)?([0-9a-fA-F]{6})(?:[0-9a-fA-F]{2})?\)?\b",
    re.IGNORECASE | re.MULTILINE,
)
_WAYBAR_COLOR_RE = re.compile(
    r"@define-color\s+(background|bg|base|accent|primary|active)\s+#([0-9a-fA-F]{6})\b",
    re.IGNORECASE,
)
_LIGHT_MODE_TOML_RE = re.compile(r'^\s*mode\s*=\s*["\']light["\']', re.IGNORECASE | re.MULTILINE)


def is_omarchy_request(raw: object) -> bool:
    """Return True if *raw* explicitly requests live Omarchy theme following."""
    return isinstance(raw, str) and raw.strip().lower() == OMARCHY_SYSTEM_ID


def _has_omarchy_state(candidate: Path) -> bool:
    return candidate.is_dir() or (candidate / "theme").is_dir() or (candidate / "theme.name").is_file()


def _xdg_base(env_name: str, fallback: tuple[str, ...]) -> Path:
    raw = os.environ.get(env_name, "").strip()
    return Path(raw).expanduser() if raw else Path.home().joinpath(*fallback)


def _default_omarchy_dir(omarchy_dir: Path | None = None) -> Path:
    if omarchy_dir is not None:
        return Path(omarchy_dir)
    env_dir = os.environ.get("KINOCUT_OMARCHY_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    state_dir = _xdg_base("XDG_STATE_HOME", (".local", "state")) / "omarchy" / "current"
    config_dir = _xdg_base("XDG_CONFIG_HOME", (".config",)) / "omarchy" / "current"
    for candidate in (state_dir, config_dir):
        if _has_omarchy_state(candidate):
            return candidate
    return state_dir


def _read_bounded(path: Path) -> str | None:
    try:
        if not path.is_file():
            return None
        with path.open("rb") as fh:
            return fh.read(OMARCHY_MAX_READ_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return None


def _avg_luma_255(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    return 0.2126 * int(h[0:2], 16) + 0.7152 * int(h[2:4], 16) + 0.0722 * int(h[4:6], 16)


def _is_warm_accent(hex_color: str) -> bool:
    h = hex_color.lstrip("#")
    hue, sat, _ = colorsys.rgb_to_hsv(int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)
    deg = hue * 360.0
    return sat >= 0.25 and (deg <= 50.0 or deg >= 315.0)


def _extract_palette_hex(theme_dir: Path) -> tuple[str | None, str | None]:
    bg_hex: str | None = None
    accent_hex: str | None = None
    for fname in OMARCHY_THEME_FILES:
        text = _read_bounded(theme_dir / fname)
        if not text:
            continue
        if bg_hex is None and (m_bg := _BG_HEX_RE.search(text)):
            bg_hex = f"#{m_bg.group(1).lower()}"
        if accent_hex is None and (m_acc := _ACCENT_HEX_RE.search(text)):
            accent_hex = f"#{m_acc.group(1).lower()}"
        if fname.endswith(".css") and (bg_hex is None or accent_hex is None):
            for key, val in _WAYBAR_COLOR_RE.findall(text):
                low = key.lower()
                if bg_hex is None and low in {"background", "bg", "base"}:
                    bg_hex = f"#{val.lower()}"
                elif accent_hex is None and low in {"accent", "primary", "active"}:
                    accent_hex = f"#{val.lower()}"
        if bg_hex is not None and accent_hex is not None:
            break
    return bg_hex, accent_hex


def _read_theme_name(base_dir: Path, theme_dir: Path) -> str:
    raw_name = _read_bounded(base_dir / "theme.name")
    if raw_name:
        for line in raw_name.splitlines():
            if cleaned := line.strip():
                return cleaned[:128]
    try:
        if theme_dir.is_symlink() and (basename := Path(os.readlink(theme_dir)).name.strip()):
            return basename[:128]
        resolved = theme_dir.resolve()
        if resolved.name and resolved.name != "theme":
            return resolved.name[:128]
    except OSError:
        pass
    return ""


def detect_omarchy_theme(omarchy_dir: Path | None = None, *, include_path: bool = False) -> dict[str, Any] | None:
    """Detect active Omarchy theme and map it to a canonical Kinocut theme system."""
    base_dir = _default_omarchy_dir(omarchy_dir)
    theme_dir = base_dir / "theme"
    if not _has_omarchy_state(base_dir):
        return None
    theme_name = _read_theme_name(base_dir, theme_dir)
    light_marker = (theme_dir / "light.mode").exists()
    colors_toml = _read_bounded(theme_dir / "colors.toml") if theme_dir.is_dir() else None
    toml_light_mode = bool(colors_toml and _LIGHT_MODE_TOML_RE.search(colors_toml))
    bg_hex, accent_hex = _extract_palette_hex(theme_dir) if theme_dir.is_dir() else (None, None)
    if light_marker:
        system, polarity, reason = "silver-halide", "light", "light_mode_marker"
    elif toml_light_mode:
        system, polarity, reason = "silver-halide", "light", "colors_toml_light_mode"
    elif bg_hex is not None and _avg_luma_255(bg_hex) > 140.0:
        system, polarity, reason = "silver-halide", "light", "light_background_luma"
    elif theme_name and _WARM_NAME_RE.search(theme_name.replace(" ", "-")):
        system, polarity, reason = "safelight-fixer", "dark", "theme_name_warm"
    elif accent_hex is not None and _is_warm_accent(accent_hex):
        system, polarity, reason = "safelight-fixer", "dark", "accent_hue_warm"
    else:
        system, polarity, reason = "ecn2-bath", "dark", "cool_dark_default"
    result: dict[str, Any] = {
        "theme_name": theme_name or "unknown",
        "polarity": polarity,
        "system": system,
        "reason": reason,
        "background": bg_hex,
        "accent": accent_hex,
    }
    if include_path:
        result["source_dir"] = str(base_dir)
    return result


def resolve_system_request(
    arg_system: object,
    env_system: object,
    persisted_system: object,
    normalize_fn: Callable[[object], Any],
    default_system: str,
) -> tuple[str, str, dict[str, Any] | None]:
    """Resolve explicit arg, env, or persisted system including ``omarchy``."""
    for candidate in (arg_system, env_system, persisted_system):
        if is_omarchy_request(candidate):
            info = detect_omarchy_theme()
            return (
                ((normalize_fn(info["system"]) or default_system) if info else default_system),
                OMARCHY_SYSTEM_ID,
                info,
            )
        if (norm := normalize_fn(candidate)) is not None:
            return norm, norm, None
    return default_system, default_system, None
