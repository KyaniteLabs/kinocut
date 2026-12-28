"""Ownership and containment for the pieces Kinocut puts into an Omarchy home.

Kinocut recognises its own pieces by the exact lines it writes into them (the hook's
``# kinocut-omarchy-theme-follow``, the desktop entry's ``X-Kinocut-Installed=true``, the icon's
``data-kinocut-installed="true"``) and, for skill links, by a link that resolves to the packaged
skill Kinocut would link, or that the link ledger recorded Kinocut making. A marker with another
value, one merely mentioned, or a symlink standing where Kinocut writes a regular file is someone
else's. Markers travel with the file, so ownership survives a moved or wiped data directory. A piece
Kinocut did not create is never replaced or removed; callers refuse with a typed error naming the
path.

Writes and removals also refuse to follow a symlinked parent that leaves the home directory. A
symlinked parent that stays inside the home is a normal user arrangement and is followed.

This module also keeps the one record of what following Omarchy changed: the bay that preceded it, so
``--remove`` can put it back.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from . import film_chemistry_themes as fct
from . import omarchy_theme
from .errors import MCPVideoError
from .output_ledger import owns_symlink

FOLLOW_WAS_FILENAME = "omarchy-follow-was.json"

__all__ = [
    "escape_reason",
    "follow_plan",
    "follow_was_on_record",
    "follow_was_path",
    "is_our_icon",
    "is_our_link",
    "is_ours",
    "read_text",
    "record_follow_was",
    "require_contained",
    "restore_follow",
]


def read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
    except OSError:
        return None


def atomic_write(path: Path, text: str, mode: int) -> None:
    """Write through a temporary file in the same directory, so a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(text)
        os.replace(tmp, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def is_ours(path: Path, marker: str) -> bool:
    """True when the file carries Kinocut's marker as a whole line, exactly as its writer writes it."""
    if path.is_symlink():  # a link standing where Kinocut writes a regular file is someone else's
        return False
    text = read_text(path)
    return text is not None and marker in text.splitlines()


def is_our_icon(path: Path, pair: str) -> bool:
    """True when the icon carries the exact attribute pair Kinocut's writer puts inside its first tag."""
    if path.is_symlink():  # as above: a regular file is what Kinocut writes here
        return False
    text = read_text(path)
    return text is not None and pair in text


def is_our_link(target: Path, source: Path | None) -> bool:
    """A link Kinocut made: it resolves to the packaged skill Kinocut would link, or the ledger recorded it."""
    if not target.is_symlink():
        return False
    try:
        if source is not None and target.resolve() == source.resolve():
            return True
    except OSError:
        pass
    return owns_symlink(target)  # Kinocut's own receipt of the very link object it made


def resolves_inside_home(path: Path, home: Path) -> bool:
    """True when *path*, resolved, still lands under *home*."""
    try:
        return path.expanduser().resolve().is_relative_to(home.expanduser().resolve())
    except OSError:
        return False


def escape_reason(path: Path, home: Path, *, leaf_is_directory: bool = False) -> str | None:
    """Why a write or removal beside *path* would land outside the home, or None.

    What is checked is the deepest real directory the mutation goes through: the parent chain of a
    file — a file or link of that name is replaced or removed as itself, never followed, which is why
    Kinocut's skill links may point at the packaged skill outside the home — or the directory itself
    when Kinocut creates entries inside it (``leaf_is_directory``).
    """
    through = path if leaf_is_directory else path.parent
    try:
        resolved = through.expanduser().resolve()
    except OSError:
        return "the directory Kinocut would write through cannot be resolved, so Kinocut will not write through it"
    if not resolves_inside_home(resolved, home):
        return "the directory Kinocut would write through is a symlink that leaves the home directory"
    return None


def require_contained(path: Path, home: Path, *, leaf_is_directory: bool = False, where: str = "the target") -> None:
    """Refuse a write or a removal that would be redirected outside the home directory.

    ``where`` names the well-known location in the user-facing refusal: the paths here are Kinocut's
    own fixed places under the home, never a name the caller supplied, and the exact computed path
    still travels in the conflicts payload.
    """
    if escape_reason(path, home, leaf_is_directory=leaf_is_directory) is None:
        return
    raise MCPVideoError(
        f"Kinocut refuses to write at {where}: the directory it would write through is a symlink that "
        "leaves the home directory",
        error_type="validation_error",
        code="path_escapes_home",
    )


# ---------------------------------------------------------------- the record of what following changed


def follow_was_path() -> Path:
    """Beside ``theme.json``, so the record moves with ``KINOCUT_DATA_DIR`` like every state file."""
    return fct.theme_config_path().parent / FOLLOW_WAS_FILENAME


def record_follow_was(system: str) -> None:
    """Remember the bay that preceded Omarchy, so ``--remove`` can put it back."""
    atomic_write(follow_was_path(), json.dumps({"system": system, "recorded": int(time.time())}) + "\n", 0o600)


def follow_was_on_record() -> str | None:
    try:
        data = json.loads(read_text(follow_was_path()) or "")
    except ValueError:
        return None
    system = data.get("system") if isinstance(data, dict) else None
    return system if isinstance(system, str) and fct.normalize_theme_system(system) else None


def follow_plan() -> dict[str, Any]:
    """What ``--remove`` does about following: put the recorded bay back, or say plainly what it leaves."""
    current = fct.load_theme_config()["system"]
    if current != omarchy_theme.OMARCHY_SYSTEM_ID:
        return {"was": current, "restored": None, "left": None}
    if (was := follow_was_on_record()) is None:
        return {
            "was": current,
            "restored": None,
            "left": "the theme still follows Omarchy; Kinocut has no record of the bay before it "
            "(kino theme set <bay> changes it)",
        }
    return {"was": current, "restored": was, "left": None}


def restore_follow(plan: dict[str, Any]) -> dict[str, Any]:
    if plan["restored"] is not None:
        fct.save_theme_config(system=plan["restored"])
    if plan["restored"] is not None or plan["left"] is None:
        with contextlib.suppress(OSError):
            follow_was_path().unlink()  # the record served its purpose, or would only go stale
    return plan
