"""Where Kinocut keeps downloaded models, fonts and CRUSH shaders.

KINOCUT_DATA_DIR (for example a host plugin data directory) moves all of it.
A relative value is resolved against the current directory once, so later
chdir calls cannot move the data.
Without it the pre-rename home paths stay in use so existing installs keep
their caches.
"""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path

from .errors import MCPVideoError


@cache
def _resolve_override(raw: str) -> Path:
    return Path(raw).expanduser().resolve()


def _override() -> Path | None:
    raw = os.environ.get("KINOCUT_DATA_DIR", "").strip()
    return _resolve_override(raw) if raw else None


def crush_home() -> Path:
    """Root that holds crush-js/src (legacy: ~/.mcp-video)."""
    return _override() or Path.home() / ".mcp-video"


def cache_home() -> Path:
    """Root for downloaded models and fonts (legacy: ~/.cache/mcp-video)."""
    override = _override()
    return override / "cache" if override else Path.home() / ".cache" / "mcp-video"


def make_directory(path: Path, piece: str) -> None:
    """Make the directory *path* is written through when it is missing; refuse one that cannot carry the write.

    A file, or a link whose target is gone, standing where the directory should be fails the write; the
    refusal is typed ``unusable_directory`` and says that, instead of an error number or a name taken.
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise MCPVideoError(
            f"Kinocut cannot write the {piece} at {path}: the directory it would write through cannot be used, "
            f"so the {piece} was not written",
            error_type="validation_error",
            code="unusable_directory",
        ) from None
