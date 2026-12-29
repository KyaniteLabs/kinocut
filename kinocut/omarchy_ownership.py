"""Ownership and containment for the pieces Kinocut puts into an Omarchy home.

Kinocut recognises its own pieces by the exact marks it writes into them (the hook's
``# kinocut-omarchy-theme-follow``, the desktop entry's ``X-Kinocut-Installed=true``, the icon's
``data-kinocut-installed="true"`` sitting in the root ``<svg>`` start tag, the live theme file's
``window.__kinocutLiveTheme`` call around its payload, the follow record's ``"kinocut"`` key) and,
for skill links, by a link that resolves to the packaged skill Kinocut would link, or that the link
ledger recorded Kinocut making. A marker with another value, one merely mentioned, or a symlink
standing where Kinocut writes a regular file is someone else's. A previous-theme record is
Kinocut's when it carries its ``"kinocut"`` key, or exactly the two fields Kinocut's earlier writer
wrote before that key existed. Markers travel with the file, so
ownership survives a moved or wiped data directory. A piece Kinocut did not create is never replaced
or removed; callers refuse with a typed error naming the path.

A write is also bound to what was planned: every planned path's identity (its device, inode,
file type and change time, or "absent") is recorded first, and the write replaces only the object that
was planned — a name that came to hold someone else's piece between the plan and the write is refused
and left in place. The change time matters because an inode number is used again: on a Linux
filesystem a file made again at once at the same name takes the number the old one freed, and the
number alone would read it as the old one. A removal is bound the same way: the object at the name is
judged once, and unlinked only while a final lstat still shows that very object; anything else
standing there is left alone.

Writes and removals also refuse to follow a symlinked parent that leaves the home directory. A
symlinked parent that stays inside the home is a normal user arrangement and is followed. Before an
install writes any piece, every directory its writes go through is resolved too: a dangling alias,
or a chain member that is not a directory at all, is named in the plan as a conflict instead of
failing halfway through with the earlier pieces already standing.

This module also keeps the one record of what following Omarchy changed: the bay that preceded it, so
``--remove`` can put it back.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path
from typing import Any

from . import data_dirs
from . import film_chemistry_themes as fct
from . import omarchy_theme
from .errors import MCPVideoError
from .output_ledger import owns_symlink

FOLLOW_WAS_FILENAME = "omarchy-follow-was.json"
LIVE_THEME_FILENAME = "omarchy-live-theme.js"  # the one-line script write_live_theme keeps beside theme.json
FOLLOW_WAS_KEY = "kinocut"  # the key record_follow_was puts in: a JSON state file without it is not Kinocut's
LEGACY_RECORD_KEYS = frozenset({"system", "recorded"})  # the earlier writer's whole payload, before the key existed
# The exact call write_live_theme wraps its payload in: the proof a live theme file carries.
LIVE_THEME_PROOF = "window.__kinocutLiveTheme&&window.__kinocutLiveTheme("
_ROOT_SVG_TAG = re.compile(r"\A<svg(?=[\s>])[^>]*>")  # the first tag, and only if it really is the root svg

__all__ = [
    "LIVE_THEME_FILENAME",
    "default_data_dir_conflicts",
    "escape_reason",
    "exists",
    "follow_plan",
    "follow_was_on_record",
    "follow_was_path",
    "identity",
    "is_our_icon",
    "is_our_link",
    "is_our_live_theme",
    "is_our_record",
    "is_ours",
    "live_theme_conflict",
    "live_theme_path",
    "live_theme_write_conflicts",
    "live_theme_write_refusal",
    "name_taken_while_working",
    "read_text",
    "record_follow_was",
    "require_contained",
    "require_planned_identity",
    "restore_follow",
    "unlink_identity",
    "unusable_directory",
    "write_planned",
]


def read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
    except OSError:
        return None


def exists(path: Path) -> bool:
    """True while the name holds anything at all — Kinocut's file, or a link of someone's standing there."""
    return path.exists() or path.is_symlink()


def _staged(path: Path, text: str, mode: int) -> Path:
    """A temporary file beside *path*, fully written and closed, waiting to be moved into place."""
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            if hasattr(os, "fchmod"):
                os.fchmod(handle.fileno(), mode)
            handle.write(text)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return Path(tmp)


def write_exclusive(path: Path, text: str, mode: int) -> None:
    """Create *path* with *text* only while the name is free, and refuse instead of ever replacing.

    The body is written to a temporary file beside the target and linked into place, so a name that
    something else took after the caller planned it fails the link instead of replacing that object.
    """
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            if hasattr(os, "fchmod"):
                os.fchmod(handle.fileno(), mode)
            handle.write(text)
        os.link(tmp, path)  # fails with FileExistsError when anything at all took the name
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    os.unlink(tmp)


def write_planned(
    path: Path,
    text: str,
    mode: int,
    planned: tuple[int, int, int, int] | None,
    *,
    piece: str,
    code: str,
) -> None:
    """The one rule every planned write follows: create a free name exclusively, replace only our own.

    A name the plan found free is linked into place without replacing anything, so a piece of
    someone else's that appears at the name between the plan and the write is refused with *code*
    and left standing. A name that held Kinocut's own piece is replaced only after the replacement
    is fully staged, when ``require_planned_identity`` still finds that very object standing there,
    immediately before the rename — a file planted during the staging is refused and left in place,
    one made again at the name and given the freed inode number included (``identity``).
    Between that check and the rename there is no atomic compare-and-rename, so the window is kept
    down to that one pair of calls, and no further. The directory is made before anything is staged or
    linked (``data_dirs.make_directory``): every caller names the chain before it plans
    (``unusable_directory``), so a refusal here means the chain changed after that, and it is typed for
    what it is, never for a piece of someone else's appearing at the name.
    """
    data_dirs.make_directory(path, piece)
    if planned is None:
        try:
            write_exclusive(path, text, mode)  # the link into place fails while anything took the name
        except FileExistsError:
            raise name_taken_while_working(path, piece, code) from None
        return
    tmp = _staged(path, text, mode)
    try:
        require_planned_identity(path, planned, piece=piece, code=code)  # judged after the staging, before the move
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


_TAG_WHITESPACE = " \t\r\n\f"


def _root_svg_attributes(text: str) -> list[str] | None:
    """The root ``<svg>`` start tag's attributes, each recorded exactly as it was written; None when it is not one.

    A small tokenizer over the start tag's interior: a name, then optionally ``=`` and one value,
    single- or double-quoted or bare, kept as the literal slice so only the written form can match.
    A quoted value that never closes inside the tag means this is not a start tag Kinocut's writer
    could have made, so no attributes are reported at all.
    """
    root = _ROOT_SVG_TAG.match(text)
    if root is None:
        return None
    inner = root.group(0)[4:-1]
    written: list[str] = []
    i, end = 0, len(inner)
    while i < end:
        while i < end and (inner[i] in _TAG_WHITESPACE or inner[i] == "/"):
            i += 1
        if i >= end:
            break
        start = i
        while i < end and inner[i] not in _TAG_WHITESPACE and inner[i] not in "=/":
            i += 1
        name_end = i
        j = i
        while j < end and inner[j] in _TAG_WHITESPACE:
            j += 1
        if j >= end or inner[j] != "=":  # a boolean attribute carries no value
            written.append(inner[start:name_end])
            i = name_end
            continue
        i = j + 1
        while i < end and inner[i] in _TAG_WHITESPACE:
            i += 1
        if i < end and inner[i] in "\"'":
            close = inner.find(inner[i], i + 1)
            if close == -1:  # the value runs past the start tag's end: not the tag Kinocut writes
                return None
            i = close + 1
        else:
            while i < end and inner[i] not in _TAG_WHITESPACE:
                i += 1
        written.append(inner[start:i])
    return written


def is_our_icon(path: Path, pair: str) -> bool:
    """True when the icon's root ``<svg>`` start tag carries the exact attribute pair Kinocut's writer puts there.

    The pair must stand as one whole attribute of that start tag, written exactly as Kinocut writes
    it: a namespaced name, a mention inside another attribute's value, a comment, a value quoted
    differently, or a name that merely ends with Kinocut's
    (``other-data-kinocut-installed="true"``) belongs to whoever wrote it.
    """
    if path.is_symlink():  # as above: a regular file is what Kinocut writes here
        return False
    text = read_text(path)
    if text is None:
        return False
    written = _root_svg_attributes(text)
    return written is not None and pair in written


def is_our_live_theme(path: Path) -> bool:
    """True when the file is the one-line call Kinocut's writer wraps its live theme payload in."""
    if path.is_symlink():  # as above: a regular file is what Kinocut writes here
        return False
    text = read_text(path)
    if text is None or not text.startswith(LIVE_THEME_PROOF) or not text.endswith(");\n"):
        return False
    try:
        payload = json.loads(text[len(LIVE_THEME_PROOF) : -3])
    except ValueError:
        return False
    return isinstance(payload, dict) and payload.get("v") == 1


def _carries_our_mark(data: object) -> bool:
    """The key today's writer puts in, or exactly the two fields the earlier Kinocut writer wrote."""
    if not isinstance(data, dict):
        return False
    if data.get(FOLLOW_WAS_KEY) is True:
        return True
    recorded = data.get("recorded")
    return (
        set(data) == LEGACY_RECORD_KEYS
        and isinstance(data.get("system"), str)
        and isinstance(recorded, int)
        and not isinstance(recorded, bool)
    )


def is_our_record(path: Path) -> bool:
    """True when the JSON state file carries the key Kinocut's writer puts in, or is exactly the earlier writer's shape."""
    if path.is_symlink():  # as above: a regular file is what Kinocut writes here
        return False
    text = read_text(path)
    if text is None:
        return False
    try:
        data = json.loads(text)
    except ValueError:
        return False
    return _carries_our_mark(data)


def is_our_link(target: Path, source: Path | None) -> bool:
    """A link Kinocut treats as its own: it resolves to the packaged skill Kinocut would link, or the ledger recorded it.

    The first rule takes a link nobody recorded, one made by hand, as long as it leads to the
    packaged skill: links made before the ledger existed have to come out too. A link Kinocut
    made and receipted is known by its receipt alone.
    """
    if not target.is_symlink():
        return False
    try:
        if source is not None and target.resolve() == source.resolve():
            return True
    except (OSError, RuntimeError):
        pass
    return owns_symlink(target)  # Kinocut's own receipt of the very link object it made


def identity(path: Path) -> tuple[int, int, int, int] | None:
    """What lstat says about *path* right now: device, inode, file type and change time, or None while the name is free.

    The change time is part of it because an inode number is used again. On a Linux filesystem a file
    that is unlinked and made again at once, in the same folder, regularly takes the number the old
    one freed, and device, inode and file type alone then read the new file as the old one: a hook of
    someone else's planted while Kinocut wrote its replacement passed for Kinocut's own and was
    overwritten. A file made after the plan carries a later change time. On a filesystem that stamps
    to the second, one made in the same second as the last change to Kinocut's own still passes.
    """
    try:
        st = path.lstat()
    except OSError:
        return None
    return (st.st_dev, st.st_ino, stat.S_IFMT(st.st_mode), st.st_ctime_ns)


def name_taken_while_working(path: Path, piece: str, code: str) -> MCPVideoError:
    """The typed refusal for a name that came to hold someone else's piece between the plan and the write."""
    return MCPVideoError(
        f"A {piece} of someone else's appeared at {path} between the plan and the write; it was left untouched",
        error_type="validation_error",
        code=code,
    )


def require_planned_identity(path: Path, planned: tuple[int, int, int, int] | None, *, piece: str, code: str) -> None:
    """Refuse unless the name still holds exactly the object the plan recorded, or is still free."""
    if identity(path) == planned:
        return
    raise name_taken_while_working(path, piece, code)


def unlink_identity(path: Path, judged: tuple[int, int, int, int] | None) -> bool:
    """Unlink *path* only while it still is the very object *judged* was taken from.

    A final lstat must show that object again, by device, inode, file type and change time, before
    anything is removed; anything else standing there is left alone, a file made again at the name
    and given the freed inode number included. Between that final lstat and the unlink
    there is no atomic compare-and-unlink, so the window is shrunk to that one pair of calls, and
    no further.
    """
    if judged is None or identity(path) != judged:
        return False
    try:
        path.unlink()
    except OSError:  # gone, or standing where a file may not be removed
        return False
    return True


def changed_while_removing(piece: str, code: str) -> MCPVideoError:
    """The typed refusal for a name that stopped holding the piece Kinocut judged between check and unlink."""
    return MCPVideoError(
        f"The {piece} changed between the check and the removal; it was left untouched",
        error_type="validation_error",
        code=code,
    )


def resolves_inside_home(path: Path, home: Path) -> bool:
    """True when *path*, resolved, still lands under *home*."""
    try:
        return path.expanduser().resolve().is_relative_to(home.expanduser().resolve())
    except (OSError, RuntimeError):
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
    except (OSError, RuntimeError):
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


def _directory_chain_refusal(through: Path) -> str | None:
    """Why no directory can be written through *through*'s chain, or None while every member allows it.

    A member that is simply not there yet is created by the write itself and is no conflict; a
    member that is a symlink has to lead to a real directory, and every other member has to be one.
    """
    for member in (through, *through.parents):
        try:
            standing = member.lstat()
        except OSError:
            continue  # the deepest missing members are created by the write; a nearer member is judged too
        if stat.S_ISLNK(standing.st_mode):
            try:
                leads_to = member.resolve()
            except (OSError, RuntimeError):
                return (
                    "the directory Kinocut would write through cannot be resolved, so Kinocut will not write through it"
                )
            if not leads_to.is_dir():
                return "the directory Kinocut would write through is a symlink that does not lead to a directory"
        elif not stat.S_ISDIR(standing.st_mode):
            return "the directory Kinocut would write through is not a directory"
    return None


def unusable_directory(path: Path, *, piece: str, leaf_is_directory: bool = False) -> dict[str, str] | None:
    """The conflict for a planned write whose directory chain cannot carry it, or None.

    Judged before any piece is written: a dangling alias — a symlink that does not lead to a
    directory — or a chain member that is not a directory at all would fail the write halfway
    through an install, with the earlier pieces already standing, so the chain is named in the plan
    instead. The path is one of Kinocut's own fixed places, never a name the caller supplied.
    """
    if (reason := _directory_chain_refusal(path if leaf_is_directory else path.parent)) is None:
        return None
    return {"piece": piece, "path": str(path), "code": "unusable_directory", "reason": reason}


# ---------------------------------------------------------------- what Kinocut refuses at a name


def default_data_dir_conflicts(home: Path) -> list[dict[str, str]]:
    """The default data directory is Kinocut's own fixed place, so it is held inside the home like the rest.

    Only the default (``~/.mcp-video``) is checked: a directory named by ``KINOCUT_DATA_DIR`` is the
    user's own choice, and Kinocut follows it wherever it leads.
    """
    if data_dirs._override() is not None:
        return []
    default = home / ".mcp-video"
    if (reason := escape_reason(default, home, leaf_is_directory=True)) is None:
        return []
    return [{"piece": "default data directory", "path": str(default), "code": "path_escapes_home", "reason": reason}]


# ---------------------------------------------------------------- the live theme file's name


def live_theme_path() -> Path:
    """Beside ``theme.json``, so it moves with ``KINOCUT_DATA_DIR`` like every other Kinocut state file."""
    return fct.theme_config_path().parent / LIVE_THEME_FILENAME


def live_theme_conflict() -> dict[str, str] | None:
    """The refusal the live theme writer would hit right now, or None when the write would go through."""
    live = live_theme_path()
    if exists(live) and not is_our_live_theme(live):
        return {
            "piece": "live theme file",
            "path": str(live),
            "code": "live_theme_name_taken",
            "reason": "a live theme file of someone else's sits there",
        }
    return None


def live_theme_write_conflicts() -> list[dict[str, str]]:
    """Containment first, then whether a write can go through, then ownership: every refusal the live
    theme writer would hit right now.

    The default data directory is held inside the home exactly as the install holds it; a directory
    named by ``KINOCUT_DATA_DIR`` stays the user's own choice and is followed wherever it leads. A
    directory no write can go through — one that is a file, or a link whose target is gone — is
    named as the install names it, so a dry run refuses what the real write would fail on.
    """
    conflicts = default_data_dir_conflicts(Path.home())
    if (blocked := unusable_directory(live_theme_path(), piece="live theme file")) is not None:
        conflicts.append(blocked)
    ownership = live_theme_conflict()
    if ownership is not None:
        conflicts.append(ownership)
    return conflicts


def live_theme_write_refusal(conflicts: list[dict[str, str]]) -> MCPVideoError:
    """The typed refusal for the first of those conflicts, containment before ownership."""
    first = conflicts[0]
    if first["code"] == "path_escapes_home":
        return MCPVideoError(
            "Kinocut's default data directory is a symlink that leaves the home directory, so the live "
            "theme file was not written",
            error_type="validation_error",
            code="path_escapes_home",
        )
    if first["code"] == "unusable_directory":
        return MCPVideoError(
            f"Kinocut cannot write the live theme file at {first['path']}: {first['reason']}, so the live "
            "theme file was not written",
            error_type="validation_error",
            code="unusable_directory",
        )
    return MCPVideoError(
        f"A live theme file of someone else's already sits at {first['path']}, so the live theme file was not written",
        error_type="validation_error",
        code=first["code"],
    )


def _refuse_foreign(path: Path, marker: str, piece: str, code: str, where: str, *, inline: bool = False) -> None:
    """A piece of someone else's by this name is never replaced."""
    if exists(path) and not (is_our_icon(path, marker) if inline else is_ours(path, marker)):
        raise MCPVideoError(
            f"A {piece} of someone else's already sits at {where}; the {piece} was not written",
            error_type="validation_error",
            code=code,
        )


def _take_conflicts(
    path: Path, marker: str, piece: str, code: str, home: Path, *, inline: bool = False
) -> list[dict[str, str]]:
    """The reasons a write at *path* would be refused: containment first, then ownership."""
    found = []
    if (reason := escape_reason(path, home)) is not None:
        found.append({"piece": piece, "path": str(path), "code": "path_escapes_home", "reason": reason})
    if exists(path) and not (is_our_icon(path, marker) if inline else is_ours(path, marker)):
        found.append(
            {"piece": piece, "path": str(path), "code": code, "reason": f"a {piece} of someone else's sits there"}
        )
    return found


def _conflict_error(action: str, conflicts: list[dict[str, str]]) -> MCPVideoError:
    listing = "; ".join(f"{c['piece']} at {c['path']} ({c['reason']})" for c in conflicts)
    did = "removed" if action == "remove" else f"{action}ed"  # "remove" takes no second e
    return MCPVideoError(
        f"Nothing was {did} — Kinocut would have had to replace or remove files it did not create: {listing}",
        error_type="validation_error",
        code=f"{action}_conflict",
        details=conflicts,
    )


# ---------------------------------------------------------------- the record of what following changed


def follow_was_path() -> Path:
    """Beside ``theme.json``, so the record moves with ``KINOCUT_DATA_DIR`` like every state file."""
    return fct.theme_config_path().parent / FOLLOW_WAS_FILENAME


def record_follow_was(system: str) -> None:
    """Remember the bay that preceded Omarchy, so ``--remove`` can put it back.

    Bound like every writer: a record of someone else's is refused, a name the plan found free is
    created exclusively, and Kinocut's own record is replaced only while it still is that file.
    """
    path = follow_was_path()
    planned = identity(path)
    if exists(path) and not is_our_record(path):
        raise MCPVideoError(
            "A previous-theme record of someone else's sits beside the theme configuration; "
            "the previous-theme record was not written",
            error_type="validation_error",
            code="follow_was_not_ours",
        )
    payload = {FOLLOW_WAS_KEY: True, "system": system, "recorded": int(time.time())}
    write_planned(
        path, json.dumps(payload) + "\n", 0o600, planned, piece="previous-theme record", code="follow_was_not_ours"
    )


def follow_was_on_record() -> str | None:
    if not is_our_record(follow_was_path()):  # a file Kinocut cannot prove is its own is never acted on
        return None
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
    record = follow_was_path()
    judged = identity(record)
    if (plan["restored"] is not None or plan["left"] is None) and is_our_record(record):
        unlink_identity(record, judged)  # gone only while it is still the file Kinocut judged
    return plan
