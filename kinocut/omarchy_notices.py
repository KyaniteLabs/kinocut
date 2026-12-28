"""The Omarchy side that only looks and tells: desktop notices, screen recordings, and doctor rows.

Split out of ``omarchy_native`` so that module stays under the project's size ceiling; the names are
re-exported there, so callers keep importing them from one place.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import film_chemistry_themes as fct
from .defaults import DEFAULT_OMARCHY_NOTICE_TIMEOUT
from .errors import MCPVideoError

Which = Callable[[str], str | None]
RECORDING_GLOB = "screenrecording-*.mp4"

__all__ = ["latest_recording", "notices_enabled", "notifier", "recordings_dir", "send_notice", "skill_count"]


def notifier(which: Which | None = None) -> list[str] | None:
    """The command that shows a desktop notice here: Omarchy's own first, libnotify's second."""
    which = which or shutil.which
    if which("omarchy") is not None:
        return ["omarchy", "notification", "send", "--app-name", "kinocut"]
    if which("notify-send") is not None:
        return ["notify-send", "--app-name", "Kinocut"]
    return None


def notices_enabled(env: dict[str, str] | None = None) -> bool:
    value = (os.environ if env is None else env).get("KINOCUT_NOTIFY", "").strip().lower()
    return value not in {"0", "off", "false", "no"}


def send_notice(title: str, body: str, *, which: Which | None = None) -> bool:
    """Post one notice. A desktop that cannot show it is not an error."""
    command = notifier(which)
    if command is None:
        return False
    try:
        done = subprocess.run(  # noqa: S603 - a notifier found on PATH, given two short strings of our own
            [*command, title, body],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=DEFAULT_OMARCHY_NOTICE_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def skill_count(count: int) -> str:
    """``3 agent skill directories``, for the two places that report it."""
    return f"{count} agent skill {'directory' if count == 1 else 'directories'}"


def _check(name: str, ok: bool, version: str, hint: str | None = None, **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "category": "omarchy",
        "required": False,
        "ok": ok,
        "path": None,
        "version": version if ok else None,
        "install_hint": None if ok else hint,
        **extra,
    }


def _theme_row(theme: dict[str, Any] | None) -> dict[str, Any]:
    if theme is None:
        return _check(
            "omarchy-theme",
            False,
            "",
            "No Omarchy theme state found; Kinocut uses Edit Bay (dark) until Omarchy sets a theme",
        )
    spec = fct.FILM_CHEMISTRY_SYSTEMS[theme["system"]]
    return _check(
        "omarchy-theme", True, f"{theme['theme_name']} → {spec.code} {spec.short_label} ({theme['polarity']})"
    )


def _integration_rows(status: dict[str, Any]) -> list[dict[str, Any]]:
    follow, hook = status["follow"], status["follow"]["hook"]
    launcher, skill = status["launcher"], status["skill"]
    install_hint = "kino theme omarchy --install"
    hint = (
        install_hint if not hook["installed"] else "the hook names a kino that moved; run kino theme omarchy --install"
    )
    send_command = status["notifier"]
    return [
        _check("omarchy", True, status["version"] or "version unknown"),
        _theme_row(status["theme"]),
        _check("omarchy-follow", follow["requested"], "follows the Omarchy theme", "kino theme set omarchy"),
        _check(
            "omarchy-hook",
            hook["installed"] and hook["current"],
            "theme switches refresh open pages",
            hint,
            detail=dict(hook),
        ),
        _check("omarchy-launcher", launcher["installed"], "Kinocut Studio", install_hint),
        _check(
            "omarchy-skill", bool(skill["linked"]), f"linked into {skill_count(len(skill['linked']))}", install_hint
        ),
        _check(
            "omarchy-notify",
            send_command is not None,
            " ".join(send_command or []),
            "no desktop notifier found; notices are skipped",
        ),
    ]


def _vaapi_row() -> dict[str, Any] | None:
    """Only where FFmpeg advertises VA-API at all: elsewhere the row would say nothing."""
    from .encoder_contract import _available_encoders_for_binary, probe_vaapi_device
    from .engine_runtime_utils import _ffmpeg

    try:
        ffmpeg_bin: str | None = _ffmpeg()
    except MCPVideoError:
        ffmpeg_bin = None
    advertised = _available_encoders_for_binary(ffmpeg_bin) if ffmpeg_bin else None
    if not (advertised and {"h264_vaapi", "hevc_vaapi"} & advertised):
        return None
    vaapi = probe_vaapi_device(ffmpeg_bin)
    return _check(
        "vaapi",
        vaapi["usable"],
        f"h264_vaapi encodes on {vaapi['node']}" if vaapi["usable"] else "",
        "FFmpeg lists VA-API encoders, but no render node here can encode with one; "
        "Kinocut skips h264_vaapi/hevc_vaapi and uses its fallback encoder",
        detail=vaapi,
    )


def recordings_dir(env: dict[str, str] | None = None, home: Path | None = None) -> Path:
    """Where Omarchy's screen recorder puts its files."""
    env = os.environ if env is None else env
    for key in ("OMARCHY_SCREENRECORD_DIR", "XDG_VIDEOS_DIR"):
        if raw := env.get(key, "").strip():
            return Path(raw).expanduser()
    return (home or Path.home()) / "Videos"


def latest_recording(env: dict[str, str] | None = None, home: Path | None = None) -> Path | None:
    directory = recordings_dir(env, home)
    if not directory.is_dir():
        return None
    files = [path for path in directory.glob(RECORDING_GLOB) if path.is_file()]
    return max(files, key=lambda path: path.stat().st_mtime) if files else None
