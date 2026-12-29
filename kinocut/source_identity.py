"""Shared internal source-identity and verified-snapshot primitives."""

from __future__ import annotations

import hashlib
import os
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

try:
    import fcntl
except ImportError:  # pragma: no cover - unavailable on Windows
    fcntl = None

from kinocut.defaults import DEFAULT_BODY_SWAP_HASH_BUFFER_BYTES
from kinocut.errors import MCPVideoError
from kinocut.ffmpeg_helpers import _validate_input_path
from kinocut.hashing import stream_sha256
from kinocut.validation_errors import rejected_value


@dataclass(frozen=True)
class SourceIdentity:
    """One content identity bound to its canonical byte count."""

    asset_id: str
    byte_size: int


@dataclass
class VerifiedSource:
    """Held read-only source that nothing else can rewrite, handed to trusted subprocesses."""

    fd: int
    identity: SourceIdentity
    named_path: str | None = None
    """Only on Windows, where an open file keeps its name: the private copy.

    It sits in the operation's workspace next to the output, with that folder's permissions, for as
    long as the render runs. It is removed when this handle closes; a process killed outright
    mid-render leaves it behind.
    """
    named_identity: os.stat_result | None = None
    """The directory-entry identity the private copy had when this run created it.

    Named cleanup removes only the object carrying it; anything else that stands at the name is
    somebody else's and is left alone.
    """

    @property
    def path(self) -> str:
        if self.named_path is not None:
            return self.named_path
        path = f"/dev/fd/{self.fd}"
        if not os.path.isdir("/dev/fd") or not os.path.exists(path):
            raise _identity_error("descriptor-backed sources are unavailable")
        if sys.platform == "darwin":
            # A reopened /dev/fd entry shares this descriptor's offset, so every hand-off starts at byte zero.
            _rewind(self.fd)
        return path

    @property
    def pass_fds(self) -> tuple[int, ...]:
        return () if self.named_path is not None else (self.fd,)

    def close(self) -> None:
        if self.fd < 0:
            return
        fd, self.fd = self.fd, -1
        _HELD_SOURCES.discard(fd)
        try:
            os.close(fd)
        except OSError:
            raise _identity_error("verified source descriptor cleanup failed") from None
        if self.named_path is not None:
            path, self.named_path = self.named_path, None
            created, self.named_identity = self.named_identity, None
            # The handle is closed, so the name is free again; only the object this copy created goes.
            standing = _entry_at(path)
            if created is not None and standing is not None and _is_the_created_object(standing, created):
                with suppress(OSError):
                    os.unlink(path)

    def verify(self) -> SourceIdentity:
        """Re-hash the held descriptor and require its bound identity."""

        observed = _stream_fd_identity(self.fd)
        if observed != self.identity:
            raise _identity_error("verified source descriptor changed")
        return observed


def _identity_error(message: str) -> MCPVideoError:
    return MCPVideoError(
        message,
        error_type="validation_error",
        code="source_identity_changed",
    )


def _entry_at(path: str | Path) -> os.stat_result | None:
    """The directory entry at ``path``, or ``None`` when nothing stands there."""
    try:
        return os.lstat(path)
    except OSError:
        return None


def _is_the_created_object(observed: os.stat_result, created: os.stat_result) -> bool:
    """Whether an observed entry is the very object a copy created: device, inode and file type."""
    return (observed.st_dev, observed.st_ino, stat.S_IFMT(observed.st_mode)) == (
        created.st_dev,
        created.st_ino,
        stat.S_IFMT(created.st_mode),
    )


@contextmanager
def _stable_source(path: str) -> Iterator[BinaryIO]:
    try:
        validated = _validate_input_path(path)
    except MCPVideoError as exc:
        raise _identity_error("source identity cannot be verified") from exc
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(validated, flags)
        with os.fdopen(fd, "rb") as source:
            before = os.fstat(source.fileno())
            yield source
            after = os.fstat(source.fileno())
    except OSError:
        raise _identity_error("source identity cannot be verified") from None
    markers = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
    if any(getattr(before, field) != getattr(after, field) for field in markers):
        raise _identity_error("source changed while verifying identity")


def stable_source_sha256(path: str | Path) -> str:
    """Hash raw bytes without relaxing descriptor stability or input validation."""
    with _stable_source(str(path)) as source:
        return "sha256:" + stream_sha256(source)


def stream_source_identity(path: str) -> SourceIdentity:
    """Hash one stable source stream and bind its byte count."""
    digest = hashlib.sha256()
    size = 0
    with _stable_source(path) as source:
        while chunk := source.read(DEFAULT_BODY_SWAP_HASH_BUFFER_BYTES):
            digest.update(chunk)
            size += len(chunk)
    return SourceIdentity(asset_id="sha256:" + digest.hexdigest(), byte_size=size)


def assert_source_identity(path: str, expected: SourceIdentity) -> None:
    """Require current bytes to equal an earlier verified identity."""

    if stream_source_identity(path) != expected:
        raise _identity_error("verified source identity changed")


def _stream_fd_identity(fd: int) -> SourceIdentity:
    """Hash the exact held descriptor and restore its offset for consumers."""

    digest = hashlib.sha256()
    size = 0
    try:
        before = os.fstat(fd)
        os.lseek(fd, 0, os.SEEK_SET)
        while chunk := os.read(fd, DEFAULT_BODY_SWAP_HASH_BUFFER_BYTES):
            digest.update(chunk)
            size += len(chunk)
        after = os.fstat(fd)
        os.lseek(fd, 0, os.SEEK_SET)
    except OSError:
        raise _identity_error("verified source descriptor cannot be read") from None
    markers = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
    if any(getattr(before, field) != getattr(after, field) for field in markers):
        raise _identity_error("verified source descriptor changed")
    return SourceIdentity("sha256:" + digest.hexdigest(), size)


def _rewind(fd: int) -> None:
    try:
        os.lseek(fd, 0, os.SEEK_SET)
    except OSError:
        raise _identity_error("verified source descriptor cannot be read") from None


_HELD_SOURCES: set[int] = set()


def rewind_held_sources(pass_fds: tuple[int, ...]) -> None:
    """Start each held source at byte zero before a child reopens it.

    macOS hands a child the same open file description, offset included, so a source read by one
    command would hand the next one an empty file. Linux gives every reopen its own offset.
    """
    if sys.platform != "darwin":
        return
    for fd in pass_fds:
        if fd in _HELD_SOURCES:
            _rewind(fd)


def kernel_seals_available() -> bool:
    """Return whether this host can seal an anonymous memory file against every write (Linux)."""
    os_names = ("memfd_create", "MFD_ALLOW_SEALING")
    fcntl_names = ("F_ADD_SEALS", "F_SEAL_WRITE", "F_SEAL_GROW", "F_SEAL_SHRINK", "F_SEAL_SEAL")
    return (
        fcntl is not None
        and all(hasattr(os, name) for name in os_names)
        and all(hasattr(fcntl, name) for name in fcntl_names)
    )


def _snapshot_mechanism() -> str | None:
    if kernel_seals_available():
        return "sealed"
    if sys.platform == "darwin" and os.path.isdir("/dev/fd"):
        return "unlinked"
    if os.name == "nt":
        return "unshared"
    return None


def immutable_verified_snapshot_available() -> bool:
    """Return whether this host can hold a verified snapshot that nothing can rewrite while it is rendered.

    Each host gets the strongest mechanism its kernel offers. Linux seals an anonymous memory file.
    macOS holds an unnamed file by a read-only descriptor: the copy loses its name before its first
    byte is written, and the kernel refuses to reopen that descriptor for writing. Windows keeps the
    private copy open without write or delete sharing, so no other process can change, replace or
    remove it until the handle closes.
    """
    return _snapshot_mechanism() is not None


def _sealed_snapshot_fd(source_fd: int) -> int:
    """Copy one descriptor into an immutable memfd when the kernel supports it."""

    if not kernel_seals_available():
        raise _identity_error("immutable verified source snapshots are unavailable")

    flags = os.MFD_ALLOW_SEALING | getattr(os, "MFD_CLOEXEC", 0)
    sealed_fd = os.memfd_create("kinocut-verified-source", flags)
    try:
        os.lseek(source_fd, 0, os.SEEK_SET)
        while chunk := os.read(source_fd, DEFAULT_BODY_SWAP_HASH_BUFFER_BYTES):
            remaining = memoryview(chunk)
            while remaining:
                written = os.write(sealed_fd, remaining)
                if written <= 0:
                    raise OSError("verified source snapshot write failed")
                remaining = remaining[written:]
        os.fchmod(sealed_fd, 0o400)
        seals = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
        fcntl.fcntl(sealed_fd, fcntl.F_ADD_SEALS, seals)
        os.lseek(sealed_fd, 0, os.SEEK_SET)
        return sealed_fd
    except BaseException:
        with suppress(OSError):
            os.close(sealed_fd)
        raise


def _unshared_read_fd(path: Path) -> int:
    """Open the private copy for reading and let no other process write, replace or remove it until it closes."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes, close.restype = [wintypes.HANDLE], wintypes.BOOL
    generic_read, share_read_only, open_existing = 0x80000000, 0x1, 3
    # FILE_FLAG_OPEN_REPARSE_POINT opens a planted reparse point itself, never its target, so the
    # identity check below sees the bytes that are really there.
    handle = create(str(path), generic_read, share_read_only, None, open_existing, 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise OSError(ctypes.get_last_error(), "verified source snapshot cannot be opened")
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        close(handle)
        raise


def _unnamed_read_fd(destination: Path, created: os.stat_result) -> int:
    """Hold this run's still-empty copy read-only and take its name away before its first byte (macOS).

    Both the path and the descriptor must still be the object this invocation created: a file that
    stole the name meanwhile is somebody else's and stays. Nothing stands between that check and
    the removal, so a rival can no longer be mistaken for this run's copy and removed. And once
    the name is gone the copy must hold no other name either: an unlinked-but-open file reports
    no links, so a hard link taken in the window before the removal refuses the copy — that other
    name is not Kinocut's to take away.
    """
    snapshot_fd = os.open(destination, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        at_path = destination.lstat()
        at_fd = os.fstat(snapshot_fd)
        ours = (
            at_path.st_dev,
            at_path.st_ino,
            stat.S_IFMT(at_path.st_mode),
            at_fd.st_dev,
            at_fd.st_ino,
        ) == (
            created.st_dev,
            created.st_ino,
            stat.S_IFMT(created.st_mode),
            created.st_dev,
            created.st_ino,
        )
        if not ours:
            raise _identity_error("source changed while creating verified snapshot")
        destination.unlink()
        if os.fstat(snapshot_fd).st_nlink != 0:  # a hard link taken before the name went keeps a writable name
            raise _identity_error("source changed while creating verified snapshot")
    except BaseException:
        with suppress(OSError):
            os.close(snapshot_fd)
        raise
    return snapshot_fd


def _held_snapshot_fd(snapshot_fd: int, destination: Path, mechanism: str | None) -> int:
    """Return the descriptor Kinocut will hold; ``snapshot_fd`` is closed unless it is that descriptor."""
    try:
        if mechanism == "sealed":
            return _sealed_snapshot_fd(snapshot_fd)
        if mechanism == "unshared":
            return _unshared_read_fd(destination)
        raise _identity_error("verified source snapshots are unavailable on this operating system")
    finally:
        with suppress(OSError):
            os.close(snapshot_fd)


def _hand_over_held_snapshot(
    held_fd: int, destination: Path, mechanism: str | None, completed: SourceIdentity, created: os.stat_result
) -> VerifiedSource:
    """Finish the handover: nothing of this run's stays named, and the copy is held the strong way.

    The held descriptor has just been hashed, so anything now standing at the destination appeared
    during the handover. Only the object this run created may be removed by name; a replacement is
    left alone and fails the copy.
    """
    standing = _entry_at(destination)
    if mechanism == "unshared":
        # Windows keeps the private copy named, so the name must still hold the object we created.
        if standing is None or not _is_the_created_object(standing, created):
            raise _identity_error("source changed while creating verified snapshot")
        return VerifiedSource(fd=held_fd, identity=completed, named_path=str(destination), named_identity=created)
    if standing is not None:
        if mechanism == "sealed" and _is_the_created_object(standing, created):
            destination.unlink()
        else:
            # Unlinked: this run's copy was already unlinked, so anything here appeared during the
            # handover. Sealed: the disk copy was replaced. Either way it is somebody else's and stays.
            raise _identity_error("source changed while creating verified snapshot")
    os.fchmod(held_fd, 0o400)
    _HELD_SOURCES.add(held_fd)
    return VerifiedSource(fd=held_fd, identity=completed)


def _wrap_copy_fds(source_fd: int, target_fd: int) -> tuple[BinaryIO, BinaryIO]:
    """Wrap both raw descriptors for the copy; a failed wrap leaves none of this call's descriptors open.

    Every descriptor has exactly one owner and is closed exactly once on every path: a descriptor
    a successful wrap took over is closed only through that file object's own close, never again
    by number — by the time that close runs, another open may already hold the number, and closing
    it twice would kill the unrelated descriptor. Only a descriptor whose wrap was refused is
    still raw here, and that one is closed by hand.
    """
    reader: BinaryIO | None = None
    source_wrapped = False  # source_fd belongs to the reader from here on, not to this function
    try:
        reader = os.fdopen(source_fd, "rb")
        source_wrapped = True
        writer = os.fdopen(target_fd, "wb")
    except BaseException:
        if reader is not None:
            with suppress(OSError):
                reader.close()  # the only close source_fd gets once the wrap took it over
        if not source_wrapped:
            with suppress(OSError):
                os.close(source_fd)  # a refused first wrap never took source_fd over: closed by hand, once
        with suppress(OSError):
            os.close(target_fd)  # the writer wrap was refused, so target_fd is still raw here
        raise
    return reader, writer


def _set_snapshot_mode(target_fd: int, destination: Path) -> None:
    """Bypass umask: read-only on POSIX, writable on Windows so cleanup unlink succeeds."""
    if os.name != "nt":
        os.fchmod(target_fd, 0o400)
    else:
        os.chmod(destination, 0o600)


def copy_verified_snapshot(source_path: str, destination: Path, expected: SourceIdentity) -> VerifiedSource:
    """Copy, verify, and return the copy as a held descriptor that nothing else can rewrite."""

    try:
        source = _validate_input_path(source_path)
    except MCPVideoError as exc:
        raise _identity_error("verified source snapshot cannot be created") from exc
    digest = hashlib.sha256()
    size = 0
    held_fd = -1
    handed_over = False
    created: os.stat_result | None = None
    mechanism = _snapshot_mechanism()
    try:
        source_fd = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            # POSIX: read-only from the instant it exists, so no other process can open the name for
            # writing while the copy is filled. Windows keeps the copy writable: a read-only file
            # cannot be removed there, and its hold refuses a copy another handle holds anyway.
            target_fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if os.name == "nt" else 0o400)
            try:
                created = os.fstat(target_fd)
                _set_snapshot_mode(target_fd, destination)
                if mechanism == "unlinked":
                    held_fd = _unnamed_read_fd(destination, created)
            except BaseException:
                with suppress(OSError):
                    os.close(target_fd)
                raise
        except BaseException:
            os.close(source_fd)
            raise
        reader, writer = _wrap_copy_fds(source_fd, target_fd)
        with reader, writer:
            before = os.fstat(reader.fileno())
            while chunk := reader.read(DEFAULT_BODY_SWAP_HASH_BUFFER_BYTES):
                writer.write(chunk)
                digest.update(chunk)
                size += len(chunk)
            writer.flush()
            os.fsync(writer.fileno())
            after = os.fstat(reader.fileno())
        copied = SourceIdentity("sha256:" + digest.hexdigest(), size)
        stable = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) == (
            after.st_dev,
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
        )
        if held_fd < 0:
            snapshot_fd = os.open(destination, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            held_fd = _held_snapshot_fd(snapshot_fd, destination, mechanism)
        completed = _stream_fd_identity(held_fd)
        if not stable or copied != expected or completed != expected:
            raise _identity_error("source changed while creating verified snapshot")
        handle = _hand_over_held_snapshot(held_fd, destination, mechanism, completed, created)
        _ = handle.path
        held_fd = -1
        handed_over = True
        return handle
    except OSError as error:
        code = getattr(error, "winerror", None) or error.errno
        # The guard that keeps caller strings out of public messages lets a number through this helper alone.
        raise _identity_error(
            f"verified source snapshot cannot be created (operating system error {rejected_value(code)})"
        ) from None
    finally:
        if held_fd >= 0:
            _HELD_SOURCES.discard(held_fd)
            with suppress(OSError):
                os.close(held_fd)
        if not handed_over and created is not None:
            # Only a file this invocation created goes; one that was there before, or that replaced
            # ours meanwhile, is somebody else's.
            survivor = _entry_at(destination)
            if survivor is not None and _is_the_created_object(survivor, created):
                with suppress(OSError):
                    destination.unlink()
