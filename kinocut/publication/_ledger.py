"""A durable record of the files Kinocut wrote, so cleanup can prove ownership.

A filename such as ``clip_trimmed.mp4`` says nothing about who made the file.
Every output Kinocut writes is recorded here with its file identity (device,
inode, size, modification time). ``video_cleanup`` deletes a file only when
its current identity matches a recorded one, so a user's own file with a
Kinocut-looking name, or a new file that later took over the same path, is
never treated as Kinocut's.

Recording is best effort: if the ledger cannot be written, the output still
succeeds and cleanup simply refuses to delete that file later (fail closed).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import stat
import threading
from collections.abc import Iterator
from pathlib import Path

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows
    _fcntl = None

from ..errors import MCPVideoError
from ._anchor import _rename_exclusive

_LEDGER_NAME = "outputs.jsonl"
# Past this size the ledger is compacted down to entries that still match a file.
_COMPACT_BYTES = 1024 * 1024
# Windows has no O_NOFOLLOW; there the realpath() resolution is the guard.
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_Snapshot = frozenset[tuple[str, tuple[int, ...]]]
_StatKey = tuple[int, int, int, int]
_cached: tuple[str, _StatKey, bytes, _Snapshot] | None = None
_THREAD_LOCK = threading.Lock()


@contextlib.contextmanager
def _ledger_lock() -> Iterator[None]:
    """Serialize ledger appends and compactions across threads and POSIX processes."""
    with _THREAD_LOCK:
        if _fcntl is None:
            yield
            return
        directory = state_dir()
        os.makedirs(directory, mode=0o700, exist_ok=True)
        lock_path = os.path.join(directory, f".{_LEDGER_NAME}.lock")
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | _NOFOLLOW | getattr(os, "O_CLOEXEC", 0), 0o600)
        try:
            _fcntl.flock(fd, _fcntl.LOCK_EX)
            try:
                yield
            finally:
                with contextlib.suppress(OSError):
                    _fcntl.flock(fd, _fcntl.LOCK_UN)
        finally:
            os.close(fd)


def state_dir() -> str:
    explicit = os.environ.get("KINOCUT_STATE_DIR")
    if explicit:
        return os.path.expanduser(explicit)
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "kinocut")


def _ledger_path() -> str:
    return os.path.join(state_dir(), _LEDGER_NAME)


def _identity(st: os.stat_result) -> list[int]:
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]


def _open_ledger(flags: int) -> int:
    directory = state_dir()
    os.makedirs(directory, mode=0o700, exist_ok=True)
    return os.open(_ledger_path(), flags | _NOFOLLOW | getattr(os, "O_CLOEXEC", 0), 0o600)


def record_output(path: str) -> None:
    """Remember that Kinocut wrote ``path`` with its current identity."""
    with contextlib.suppress(OSError, ValueError):
        resolved = os.path.realpath(path)
        current = os.stat(resolved, follow_symlinks=False)
        _record_identity(resolved, current)


def _record_identity(resolved: str, current: os.stat_result) -> None:
    global _cached
    with contextlib.suppress(OSError, ValueError), _ledger_lock():
        line = json.dumps({"path": resolved, "id": _identity(current)}, separators=(",", ":")) + "\n"
        fd = _open_ledger(os.O_WRONLY | os.O_APPEND | os.O_CREAT)
        try:
            os.write(fd, line.encode("utf-8"))
            size = os.fstat(fd).st_size
        finally:
            os.close(fd)
        _cached = None
        if size > _COMPACT_BYTES:
            _compact_unlocked()


def _entries() -> _Snapshot:
    global _cached
    path = _ledger_path()
    key_path = path if os.path.isabs(path) else os.path.abspath(path)
    try:
        st = os.stat(path, follow_symlinks=False)
    except OSError:
        return frozenset()
    if not stat.S_ISREG(st.st_mode):
        return frozenset()
    stat_key: _StatKey = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    cached = _cached
    if cached is not None and cached[0] == key_path and cached[1] == stat_key:
        return cached[3]
    try:
        fd = _open_ledger(os.O_RDONLY)
    except OSError:
        return frozenset()
    with os.fdopen(fd, "rb") as stream:
        f_st = os.fstat(stream.fileno())
        stat_key = (f_st.st_dev, f_st.st_ino, f_st.st_size, f_st.st_mtime_ns)
        raw = stream.read()
    digest = hashlib.blake2b(raw, digest_size=16).digest()
    if cached is not None and cached[0] == key_path and cached[2] == digest:
        _cached = key_path, stat_key, digest, cached[3]
        return cached[3]
    rows = set()
    for line in raw.decode("utf-8", errors="replace").split("\n"):
        if not line:
            continue
        with contextlib.suppress(ValueError, TypeError, KeyError):
            row = json.loads(line)
            rows.add((str(row["path"]), tuple(int(v) for v in row["id"])))
    snapshot = frozenset(rows)
    _cached = key_path, stat_key, digest, snapshot
    return snapshot


def owns(path: str) -> bool:
    """True when ``path`` is, right now, a file Kinocut recorded writing."""
    resolved = os.path.realpath(path)
    try:
        current = _identity(os.stat(resolved, follow_symlinks=False))
    except OSError:
        return False
    return (resolved, tuple(current)) in _entries()


def record_symlink_identity(path: str, current: os.stat_result) -> None:
    """Receipt the link the caller published at ``path``, only while it still stands there.

    The caller created the link under a private staging name, read its target back from that name,
    and moved it onto ``path`` with the exclusive rename, so the stat in hand is the identity of
    the very link that was standing at ``path`` a moment ago. Before anything is receipted, the
    object standing at ``path`` right now must still be that very link: a replacement that took
    the name between the move and this recording is refused with the staged-link mismatch error,
    and nothing is written to the ledger for it. The receipt is written under the plain absolute
    name and, when the folder holding the link is reached through a symlinked component, under
    the parent-resolved spelling of the same place — the leaf is kept as named either way, since
    resolving it would read through the link to its target.
    """
    try:
        standing = os.lstat(path)
    except OSError:  # gone since the move: there is nothing here to receipt
        raise _staged_link_mismatch(published=True) from None
    if not _is_the_same_object(standing, current):  # a replacement took the name: it is never Kinocut's
        raise _staged_link_mismatch(published=True)
    with contextlib.suppress(OSError, ValueError):
        if stat.S_ISLNK(current.st_mode):
            absolute = os.path.abspath(path)
            resolved = _resolved_parent_name(absolute)
            _record_identity(absolute, current)
            if resolved != absolute:  # a symlinked parent component: the same folder under another name
                _record_identity(resolved, current)


class _StagingAnchor:
    """The rename-facing surface of the publication anchor, without its no-follow ancestry walk.

    Link staging publishes into directories that legitimately sit behind symlinked components (a
    home or a profile directory symlinked into a dotfiles repo); the anchored walk refuses those,
    so the descriptor here is opened the way ``os.symlink`` has always resolved them. Where the
    platform gives no directory-relative rename, ``fd`` stays ``None`` and the exclusive rename
    refuses, exactly as it does for publication.
    """

    def __init__(self, path: str):
        self.path = path
        self.fd = (
            os.open(path, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0))
            if os.name == "posix" and os.open in os.supports_dir_fd
            else None
        )

    def name(self, basename: str) -> str:
        return basename if self.fd is not None else os.path.join(self.path, basename)


def rename_into_place(directory: Path, staged: str, final: str) -> None:
    """Move the staged link onto *final* and never replace what the name has come to hold.

    The publication layer's exclusive rename (``RENAME_NOREPLACE`` on Linux, ``RENAME_EXCL`` on
    macOS) runs against this directory, so a name taken between the plan and the move makes the
    rename fail with ``FileExistsError`` and whatever took the name stays. Windows ``os.rename``
    refuses an existing destination by itself, so the same call shape serves it.
    """
    anchor = _StagingAnchor(os.fspath(directory))
    try:
        _rename_exclusive(anchor, staged, final)
    finally:
        if anchor.fd is not None:
            os.close(anchor.fd)


def _staged_link_mismatch(published: bool = False) -> MCPVideoError:
    """The typed refusal when the link at a name is not the link Kinocut made there.

    ``published`` names the later of the two moments it is raised at: the link was moved onto
    its public name and something else stands there before the receipt is written. Kinocut
    then owns nothing at that name, and the message says so rather than that nothing was
    published, which a reader would take to mean the name is free.
    """
    return MCPVideoError(
        "The link Kinocut published was replaced before its receipt was written; nothing is receipted for it"
        if published
        else "The link Kinocut staged did not read back as the link it made; nothing was published",
        error_type="processing_error",
        code="staged_link_mismatch",
    )


def _is_the_same_object(one: os.stat_result, other: os.stat_result) -> bool:
    """Whether two stats name the same directory entry: device, inode and file type."""
    return (one.st_dev, one.st_ino, stat.S_IFMT(one.st_mode)) == (
        other.st_dev,
        other.st_ino,
        stat.S_IFMT(other.st_mode),
    )


def _holds_the_staged_link(staged: Path, link_target: str, made: os.stat_result | None) -> bool:
    """Whether the staged name holds, right now, the link this call made.

    Failure cleanup may remove only what this call created: the name goes when it still reads back
    as the link Kinocut made — the target read there equals *link_target* and, once the link's
    identity was taken, the object standing there now is still that very link. Anything
    substituted over the staged name, between the creation and the inspection or after it, is
    somebody else's and a failure leaves it standing.
    """
    try:
        if os.readlink(staged) != link_target:
            return False
        if made is None:
            return True
        standing = os.lstat(staged)
    except OSError:  # gone, or whatever stands there is not readable as a link
        return False
    return _is_the_same_object(standing, made)


def stage_and_publish_symlink(directory: Path, final: Path, link_target: str) -> os.stat_result:
    """Link *link_target* under a private staged name in *directory*, then move it onto *final*.

    The link is created and inspected at a name nothing else reaches (a random staging name in
    the same directory), so the stat taken there is the identity of the link Kinocut made: a
    rival that substitutes itself at *final* between the plan and the move can never be the
    object the caller receipts. The inspection reads the target back first and only then takes
    the identity, and takes it again to be sure the read-back and the identity are one object —
    so a substitution between the creation and the inspection is caught before any identity is
    handed out, and refuses with the staged-link mismatch. The staged name is read once more
    right before the move, so a substitution after the inspection is refused there and nothing
    of somebody else's is ever moved onto *final* but in the instant between that read and the
    rename; ``record_symlink_identity`` catches one that takes *final* after the move. The
    move itself refuses a taken
    *final* with ``FileExistsError`` while leaving whatever took the name standing. On failure a
    staged name is removed only while it still holds the link this call made; a substitution over
    the private name is somebody else's and stays, and a staging name that was held before the
    draw is never touched. The returned ``lstat`` is the stat to receipt for *final* with
    :func:`record_symlink_identity`.
    """
    staged = directory / f".kinocut-link.{secrets.token_hex(8)}.staging"
    made: os.stat_result | None = None
    created = False
    try:
        os.symlink(link_target, staged)
        created = True  # a refused draw means the name was held before this call: its occupant stays
        try:
            drawn = os.lstat(staged)
            if os.readlink(staged) != link_target:  # read THERE: what stands at the staged name must be that link
                raise _staged_link_mismatch()
            made = os.lstat(staged)  # the identity of the very link Kinocut made, taken once it read back
            if not _is_the_same_object(made, drawn):  # the read-back and the identity must be one object
                raise _staged_link_mismatch()
        except OSError:  # a substitution that left the name unreadable as a link is the same refusal
            raise _staged_link_mismatch() from None
        if not _holds_the_staged_link(staged, link_target, made):
            raise _staged_link_mismatch()  # the staged name no longer holds the link inspected: nothing is moved
        rename_into_place(directory, staged.name, final.name)
        return made  # the stat taken at the staging name: the very link now standing at *final*
    except BaseException:
        if created and _holds_the_staged_link(staged, link_target, made):
            with contextlib.suppress(OSError):
                os.unlink(staged)  # removed only while it still is the link this call made
        raise


def owns_symlink(path: str) -> bool:
    """True when ``path`` is, right now, the very symlink object Kinocut recorded writing.

    The receipt may stand under either spelling of the folder holding the link — the one named
    here, or the parent-resolved one — so both are consulted; the identity judgement itself is
    unchanged.
    """
    try:
        link_path = os.path.abspath(path)
        current = os.lstat(link_path)
    except OSError:  # gone, or the leaf of a path that is not a directory any more
        return False
    if not stat.S_ISLNK(current.st_mode):
        return False
    ident = tuple(_identity(current))
    return any((key, ident) in _entries() for key in (link_path, _resolved_parent_name(link_path)))


def _resolved_parent_name(absolute: str) -> str:
    """The same leaf name over its parent directory resolved: the other spelling of the same place.

    A folder reached through a symlinked component (``/tmp`` against ``/private/tmp`` on macOS, a
    home or profile directory symlinked into a dotfiles repo) gives one file two absolute names;
    a receipt recorded under one spelling has to be found under the other.
    """
    return os.path.join(os.path.realpath(os.path.dirname(absolute)), os.path.basename(absolute))


def _ledger_keys(path: str) -> tuple[str, ...]:
    """The name forms the ledger may hold ``path`` under: absolute, fully resolved, parent-resolved."""
    absolute = os.path.abspath(path)
    return absolute, os.path.realpath(absolute), _resolved_parent_name(absolute)


def owns_identity(path: str, current: os.stat_result) -> bool:
    """True when the object the caller stat'd at ``path`` is one Kinocut recorded writing there.

    Judges the identity in hand, never the path's present occupant: ``path`` itself is not
    stat'd again here, so an object substituted between the caller's inspection and this
    judgement never passes for Kinocut's.
    """
    ident = tuple(_identity(current))
    return any((key, ident) in _entries() for key in _ledger_keys(path))


def unlink_identity(path: str, current: os.stat_result) -> bool:
    """Unlink ``path`` only while it still is the object ``current`` was taken from.

    A final ``lstat`` must show that very object again, by device, inode and file type, before
    anything is removed; anything else standing there is left alone. Between that final ``lstat``
    and the ``unlink`` POSIX has no atomic compare-and-unlink, so the window is shrunk to that
    one pair of calls, and no further. An object removed and made anew at the name can also be
    handed the old inode number again (some filesystems re-use a freed number at once), and then
    passes for the old one; whoever can write in that folder could have removed it themselves.
    """
    try:
        now = os.lstat(path)
    except OSError:  # gone since the judgement
        return False
    if (now.st_dev, now.st_ino) != (current.st_dev, current.st_ino):
        return False
    if stat.S_IFMT(now.st_mode) != stat.S_IFMT(current.st_mode):  # another kind of file took the name
        return False
    try:
        os.unlink(path)
    except OSError:  # gone, or standing where a file may not be removed
        return False
    return True


def _compact_unlocked() -> None:
    global _cached
    keep: dict[str, tuple[int, ...]] = {}
    for p, ident in _entries():
        with contextlib.suppress(OSError):
            if tuple(_identity(os.stat(p, follow_symlinks=False))) == ident:
                keep[p] = ident
    staged = _ledger_path() + f".{os.getpid()}.{secrets.token_hex(8)}.tmp"
    replaced = False
    try:
        fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW | getattr(os, "O_CLOEXEC", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            for p, ident in keep.items():
                stream.write(json.dumps({"path": p, "id": ident}, separators=(",", ":")) + "\n")
            stream.flush()
            with contextlib.suppress(OSError):
                os.fsync(stream.fileno())
        os.replace(staged, _ledger_path())
        replaced = True
        _cached = None
    except OSError:
        return
    finally:
        if not replaced:
            with contextlib.suppress(OSError):
                os.unlink(staged)


def _compact() -> None:
    with contextlib.suppress(OSError), _ledger_lock():
        _compact_unlocked()
