"""The Omarchy side that only looks and tells: desktop notices, and Omarchy's screen recordings.

Split out of ``omarchy_native`` so that module stays under the project's size ceiling; the names are
re-exported there, so callers keep importing them from one place.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

from .defaults import DEFAULT_OMARCHY_NOTICE_TIMEOUT

Which = Callable[[str], str | None]
RECORDING_GLOB = "screenrecording-*.mp4"

__all__ = ["latest_recording", "notices_enabled", "notifier", "recordings_dir", "send_notice"]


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
