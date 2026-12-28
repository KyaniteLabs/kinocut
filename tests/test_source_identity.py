"""Hostile tests for verified source handles on every platform Kinocut ships on."""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

import pytest

from kinocut.errors import MCPVideoError
from kinocut.ffmpeg_helpers import _run_command

_CHILD_READS = "import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read(16))"
_ACCESS_MODE = getattr(
    os, "O_ACCMODE", 0o3
)  # Windows names no O_ACCMODE; the low two bits are the access mode everywhere
_RIVAL = b"a-rival-wrote-itself-here"


def _identity_of(payload: bytes):
    """The identity the product must report, derived here and not by the product's own hashing."""
    from kinocut.source_identity import SourceIdentity

    return SourceIdentity(asset_id="sha256:" + hashlib.sha256(payload).hexdigest(), byte_size=len(payload))


def _payload_source(tmp_path, payload: bytes):
    source = tmp_path / "source.mp4"
    source.write_bytes(payload)
    return str(source), _identity_of(payload)


def test_this_platform_can_hold_a_verified_snapshot(tmp_path):
    """Never skipped: a platform that lost its mechanism must fail here, not skip a hundred tests.

    Asking which mechanism this kernel is supposed to offer is not enough: the probe only checks that
    the calls exist. A one-byte copy proves the mechanism works here and now, for example where a
    container policy forbids the call Linux needs.
    """
    import kinocut.source_identity as identity

    mechanism = identity._snapshot_mechanism()
    assert mechanism is not None, (
        f"{sys.platform} can no longer hold a verified source snapshot; "
        "video_audio_bed, video_body_swap and video_salvage refuse to run here"
    )
    source, expected = _payload_source(tmp_path, b"x")
    handle = identity.copy_verified_snapshot(source, tmp_path / "one-byte.mp4", expected)
    try:
        assert handle.verify() == expected
    finally:
        handle.close()


@pytest.mark.parametrize(
    "platform_name,os_name,seals,descriptor_directory,mechanism",
    [
        ("linux", "posix", True, True, "sealed"),
        ("linux", "posix", True, False, "sealed"),
        ("linux", "posix", False, True, None),
        ("darwin", "posix", False, True, "unlinked"),
        ("darwin", "posix", False, False, None),
        ("win32", "nt", False, False, "unshared"),
    ],
)
def test_each_platform_gets_its_strongest_mechanism_or_none(
    monkeypatch, platform_name, os_name, seals, descriptor_directory, mechanism
):
    import kinocut.source_identity as identity

    isdir = os.path.isdir
    monkeypatch.setattr(identity.sys, "platform", platform_name)
    monkeypatch.setattr(identity.os, "name", os_name)
    monkeypatch.setattr(identity, "kernel_seals_available", lambda: seals)
    monkeypatch.setattr(
        identity.os.path, "isdir", lambda path: descriptor_directory if path == "/dev/fd" else isdir(path)
    )
    assert identity._snapshot_mechanism() == mechanism
    assert identity.immutable_verified_snapshot_available() is (mechanism is not None)


def test_source_identity_equals_hashlib_and_follows_the_bytes(tmp_path):
    import kinocut.source_identity as identity

    source = tmp_path / "source.mp4"
    source.write_bytes(b"first-source-bytes")
    assert identity.stream_source_identity(str(source)) == _identity_of(b"first-source-bytes")
    source.write_bytes(b"other-source-bytes")
    assert identity.stream_source_identity(str(source)) == _identity_of(b"other-source-bytes")


def test_verified_snapshot_copy_fails_closed_on_source_race(monkeypatch, tmp_path):
    import kinocut.source_identity as identity

    if not identity.immutable_verified_snapshot_available():
        pytest.skip("immutable verified source snapshots are unavailable")

    source = tmp_path / "source.mp4"
    source.write_bytes(b"verified-source-bytes")
    expected = _identity_of(b"verified-source-bytes")
    destination = tmp_path / "snapshot.mp4"
    original_fdopen = identity.os.fdopen
    raced = False

    class RacingReader:
        def __init__(self, wrapped):
            self.wrapped = wrapped

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return self.wrapped.__exit__(*args)

        def fileno(self):
            return self.wrapped.fileno()

        def read(self, size):
            nonlocal raced
            chunk = self.wrapped.read(size)
            if chunk and not raced:
                raced = True
                source.write_bytes(b"raced-source-bytes")
            return chunk

    def racing_fdopen(fd, mode):
        wrapped = original_fdopen(fd, mode)
        return RacingReader(wrapped) if mode == "rb" else wrapped

    monkeypatch.setattr(identity.os, "fdopen", racing_fdopen)
    monkeypatch.setattr(identity, "DEFAULT_BODY_SWAP_HASH_BUFFER_BYTES", 4)
    with pytest.raises(MCPVideoError, match="changed"):
        identity.copy_verified_snapshot(str(source), destination, expected)

    assert raced is True
    assert not destination.exists()


def test_a_failed_create_leaves_whatever_was_already_at_the_destination_alone(tmp_path):
    """The exclusive create failing must not delete the file this invocation never created."""
    import kinocut.source_identity as identity

    source, expected = _payload_source(tmp_path, b"snapshot-source-bytes")
    destination = tmp_path / "occupied.mp4"
    destination.write_bytes(b"mine")
    with pytest.raises(MCPVideoError, match="operating system error 17"):
        identity.copy_verified_snapshot(source, destination, expected)
    assert destination.read_bytes() == b"mine", "the file that was already there survives untouched"


def test_a_copy_that_fails_midway_still_removes_its_own_partial_file(monkeypatch, tmp_path):
    """A midway failure removes the partial file this invocation created, and only it."""
    import kinocut.source_identity as identity

    if not identity.immutable_verified_snapshot_available():
        pytest.skip("immutable verified source snapshots are unavailable")

    source, expected = _payload_source(tmp_path, b"snapshot-source-bytes")
    destination = tmp_path / "snapshot.mp4"

    def refused_sync(fd):
        raise OSError(5, "sync refused")

    monkeypatch.setattr(identity.os, "fsync", refused_sync)
    with pytest.raises(MCPVideoError, match="operating system error 5"):
        identity.copy_verified_snapshot(source, destination, expected)
    assert not destination.exists(), "the partial file this invocation created does not linger"


def test_verified_snapshot_identity_is_bound_to_exact_returned_fd(monkeypatch, tmp_path):
    import kinocut.source_identity as identity

    if not identity.immutable_verified_snapshot_available():
        pytest.skip("immutable verified source snapshots are unavailable")

    source = tmp_path / "source.mp4"
    source.write_bytes(b"declared-source-bytes")
    expected = _identity_of(b"declared-source-bytes")
    destination = tmp_path / "snapshot.mp4"
    original_open = identity.os.open
    read_opens = 0

    def replace_before_returned_fd_open(path, flags, *args):
        nonlocal read_opens
        if os.fspath(path) == os.fspath(destination) and flags & _ACCESS_MODE == os.O_RDONLY:
            read_opens += 1
            if read_opens == 1:
                # The copy is read-only from the instant it exists, so the only way in is a rival
                # made under another name and moved in by rename.
                rival = tmp_path / "returned-fd-rival.bin"
                rival.write_bytes(b"different-returned-fd-bytes")
                os.replace(rival, destination)
        return original_open(path, flags, *args)

    monkeypatch.setattr(identity.os, "open", replace_before_returned_fd_open)
    with pytest.raises(MCPVideoError, match="changed"):
        identity.copy_verified_snapshot(str(source), destination, expected)

    assert read_opens == 1
    assert destination.read_bytes() == b"different-returned-fd-bytes", "the rival is not Kinocut's to delete"


def test_verified_snapshot_fails_closed_where_no_mechanism_exists(monkeypatch, tmp_path):
    import kinocut.source_identity as identity

    source = tmp_path / "source.mp4"
    source.write_bytes(b"verified-source-bytes")
    expected = _identity_of(b"verified-source-bytes")
    destination = tmp_path / "snapshot.mp4"
    monkeypatch.setattr(identity, "_snapshot_mechanism", lambda: None)

    with pytest.raises(MCPVideoError) as excinfo:
        identity.copy_verified_snapshot(str(source), destination, expected)

    assert excinfo.value.code == "source_identity_changed"
    assert "unavailable on this operating system" in str(excinfo.value)
    assert not destination.exists()


def test_verified_snapshot_is_kernel_write_sealed(tmp_path):
    import kinocut.source_identity as identity

    if not identity.kernel_seals_available():
        pytest.skip("kernel write seals are unavailable")

    fcntl = pytest.importorskip("fcntl")

    source = tmp_path / "source.mp4"
    source.write_bytes(b"sealed-source-bytes")
    expected = _identity_of(b"sealed-source-bytes")
    handle = identity.copy_verified_snapshot(str(source), tmp_path / "snapshot.mp4", expected)
    try:
        seals = fcntl.fcntl(handle.fd, fcntl.F_GET_SEALS)
        assert seals & fcntl.F_SEAL_WRITE
        assert seals & fcntl.F_SEAL_GROW
        assert seals & fcntl.F_SEAL_SHRINK
    finally:
        handle.close()


def test_verified_snapshot_without_kernel_seals_is_unnamed_and_read_only(tmp_path):
    import kinocut.source_identity as identity

    if identity._snapshot_mechanism() != "unlinked":
        pytest.skip("only macOS holds its snapshot as an unlinked read-only file")

    source, expected = _payload_source(tmp_path, b"unlinked-source-bytes")
    work = tmp_path / "work"
    work.mkdir()
    handle = identity.copy_verified_snapshot(source, work / "snapshot.mp4", expected)
    try:
        assert list(work.iterdir()) == [], "the copy has no name left to reach it by"
        assert os.fstat(handle.fd).st_mode & 0o777 == 0o400
        assert handle.path == f"/dev/fd/{handle.fd}" and handle.pass_fds == (handle.fd,)
        with pytest.raises(OSError):
            os.write(handle.fd, b"x")
        with pytest.raises(OSError):
            os.open(handle.path, os.O_WRONLY)  # a child holding the descriptor cannot reopen it for writing
        os.fchmod(handle.fd, 0o600)
        with pytest.raises(OSError):
            os.open(handle.path, os.O_WRONLY | os.O_TRUNC)
        os.fchmod(handle.fd, 0o400)
        assert handle.verify() == expected, "still the verified bytes afterwards"
    finally:
        handle.close()


def test_verified_snapshot_on_windows_cannot_be_changed_replaced_or_removed_while_held(tmp_path):
    import kinocut.source_identity as identity

    if identity._snapshot_mechanism() != "unshared":
        pytest.skip("only Windows holds its snapshot by a handle that denies write and delete sharing")

    payload = b"windows-source-bytes"
    source, expected = _payload_source(tmp_path, payload)
    work = tmp_path / "work"
    work.mkdir()
    handle = identity.copy_verified_snapshot(source, work / "snapshot.mp4", expected)
    path = work / "snapshot.mp4"
    try:
        assert Path(path).read_bytes() == payload
        assert handle.path == str(path) and handle.pass_fds == ()

        def write_to_the_held_copy() -> None:
            with open(path, "r+b") as writer:
                writer.write(b"x")

        with pytest.raises(OSError):
            write_to_the_held_copy()
        with pytest.raises(OSError):
            path.unlink()
        with pytest.raises(OSError):
            path.rename(work / "moved.mp4")
        assert handle.verify() == expected, "still the verified bytes afterwards"
    finally:
        handle.close()
    assert not path.exists(), "the private copy goes away with the handle"


def test_every_hand_off_starts_at_byte_zero_after_an_earlier_reader_stopped_where_it_pleased(tmp_path):
    import kinocut.source_identity as identity

    if not identity.immutable_verified_snapshot_available():
        pytest.skip("verified source snapshots are unavailable")

    payload = b"0123456789" * 100
    source, expected = _payload_source(tmp_path, payload)
    handle = identity.copy_verified_snapshot(source, tmp_path / "snapshot.mp4", expected)
    try:
        for _ in range(2):
            done = _run_command([sys.executable, "-c", _CHILD_READS, handle.path], timeout=60, pass_fds=handle.pass_fds)
            assert (done.returncode, done.stdout) == (0, payload[:16].decode())
    finally:
        handle.close()


def test_verified_snapshot_fd_starts_at_zero_and_remains_inheritable(tmp_path):
    import kinocut.source_identity as identity

    if not identity.immutable_verified_snapshot_available():
        pytest.skip("immutable verified source snapshots are unavailable")

    payload = b"anonymous-descriptor-payload"
    source, expected = _payload_source(tmp_path, payload)
    handle = identity.copy_verified_snapshot(source, tmp_path / "snapshot.mp4", expected)
    fd = handle.fd
    try:
        assert os.read(fd, len(payload)) == payload
        os.lseek(fd, 0, os.SEEK_SET)
        reader = "import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())"
        result = _run_command([sys.executable, "-c", reader, handle.path], timeout=60, pass_fds=handle.pass_fds)
        assert result.stdout.encode() == payload
        assert handle.identity == expected
    finally:
        handle.close()

    with pytest.raises(OSError):
        os.fstat(fd)


def _open_descriptors() -> list[str]:
    return sorted(os.listdir("/dev/fd"))


def test_an_unlinked_snapshot_closes_its_descriptor_when_the_unlink_is_refused(tmp_path, monkeypatch):
    import kinocut.source_identity as identity

    if identity._snapshot_mechanism() != "unlinked":
        pytest.skip("only macOS holds its snapshot as an unlinked read-only file")
    source, expected = _payload_source(tmp_path, b"unlink-refused-bytes")
    before = _open_descriptors()
    monkeypatch.setattr(
        identity.os, "unlink", lambda path, *args, **options: (_ for _ in ()).throw(PermissionError(13, "refused"))
    )
    with pytest.raises(MCPVideoError, match="operating system error 13"):
        identity.copy_verified_snapshot(source, tmp_path / "snapshot.mp4", expected)
    assert _open_descriptors() == before, "the descriptor of the copy must not leak"


def test_a_foreign_file_that_stole_the_path_before_the_handover_survives(monkeypatch, tmp_path):
    """The unlinked handover unlinks the object this invocation wrote, never a replacement."""
    import kinocut.source_identity as identity

    if identity._snapshot_mechanism() != "unlinked":
        pytest.skip("only macOS hands over by unlinking the path from under the copy")

    source, expected = _payload_source(tmp_path, b"snapshot-source-bytes")
    destination = tmp_path / "snapshot.mp4"
    original_open = identity.os.open

    def steal_the_path_before_the_read(path, flags, *args):
        if os.fspath(path) == os.fspath(destination) and flags & _ACCESS_MODE == os.O_RDONLY:
            # Made under another name while this run's copy still exists, then moved in by rename:
            # unlinking and recreating at the same path can hand back the freed inode on Linux.
            sabotage = destination.with_name("sabotage.bin")
            sabotage.write_bytes(b"sabotage")
            os.replace(sabotage, destination)
        return original_open(path, flags, *args)

    monkeypatch.setattr(identity.os, "open", steal_the_path_before_the_read)
    with pytest.raises(MCPVideoError, match="changed"):
        identity.copy_verified_snapshot(source, destination, expected)
    assert destination.read_bytes() == b"sabotage", "the file that replaced ours is not ours to delete"


def test_a_rival_that_takes_the_name_at_the_permission_change_survives_and_fails_the_copy(monkeypatch, tmp_path):
    """No permission change sits between the identity check and the removal.

    The fifth audit installed a rival during that change and the removal took the rival while the
    copy reported success. The change now comes first, so the check sees the rival.
    """
    import kinocut.source_identity as identity

    if identity._snapshot_mechanism() != "unlinked":
        pytest.skip("only macOS hands over by unlinking the path from under the copy")
    source, expected = _payload_source(tmp_path, b"permission-race-source-bytes")
    destination = tmp_path / "snapshot.mp4"
    rival = tmp_path / "permission-race-rival.bin"
    rival.write_bytes(_RIVAL)
    real_fchmod = os.fchmod
    fired = []

    def rival_arrives_at_the_permission_change(fd, mode):
        real_fchmod(fd, mode)
        if not fired:
            fired.append(fd)
            os.replace(rival, destination)
        return None

    monkeypatch.setattr(identity.os, "fchmod", rival_arrives_at_the_permission_change)
    error = _finished_copy(identity, str(source), destination, expected)
    assert fired, "the copy did change permissions, so the hook stood where a rival would"
    assert error is not None and error.code == "source_identity_changed"
    assert destination.read_bytes() == _RIVAL, "the rival is not Kinocut's to delete"
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["snapshot.mp4", "source.mp4"], (
        "nothing of Kinocut's remains"
    )


def test_nothing_can_write_the_copy_through_its_name_while_it_is_filled(monkeypatch, tmp_path):
    """A writer that opens the name during the copy would change the bytes Kinocut later holds.

    The fifth audit kept such a writer open and rewrote the held copy after the handover. POSIX
    never offers the name for writing: macOS removes it before the first byte, Linux makes the
    copy read-only from the instant it exists. Windows keeps the name writable, and there the
    hold refuses a copy that another handle still holds.
    """
    import kinocut.source_identity as identity

    source, expected = _payload_source(tmp_path, b"filled-source-bytes")
    destination = tmp_path / "snapshot.mp4"
    real_fsync = os.fsync
    opened = []

    def writer_opens_the_name_at_the_last_byte(fd):
        real_fsync(fd)
        try:
            opened.append(os.open(destination, os.O_WRONLY))
        except OSError as error:
            opened.append(error)

    def close_what_the_writer_got() -> None:
        for entry in opened:
            if isinstance(entry, int):
                os.close(entry)

    monkeypatch.setattr(identity.os, "fsync", writer_opens_the_name_at_the_last_byte)
    if os.name == "nt":
        # Windows keeps the copy writable by name. Its hold cannot open a copy that another
        # handle holds, so the copy refuses and hands nothing back.
        try:
            with pytest.raises(MCPVideoError, match="operating system error"):
                identity.copy_verified_snapshot(source, destination, expected)
            assert isinstance(opened[0], int), "on Windows the writer does get in, which is why the hold refuses"
        finally:
            close_what_the_writer_got()
        return
    handle = identity.copy_verified_snapshot(source, destination, expected)
    try:
        assert len(opened) == 1 and isinstance(opened[0], OSError), "the name was open for writing during the copy"
        assert handle.verify() == expected
    finally:
        handle.close()


def test_the_held_copy_never_had_a_name_once_it_held_a_byte(monkeypatch, tmp_path):
    """On macOS the name goes before the first byte, so no other process ever reached the bytes by name."""
    import kinocut.source_identity as identity

    if identity._snapshot_mechanism() != "unlinked":
        pytest.skip("only macOS holds its snapshot as an unlinked read-only file")
    source, expected = _payload_source(tmp_path, b"unnamed-from-the-start-bytes")
    destination = tmp_path / "snapshot.mp4"
    real_fsync = os.fsync
    named_at_the_last_byte = []

    def look_at_the_name_at_the_last_byte(fd):
        real_fsync(fd)
        named_at_the_last_byte.append(destination.exists())

    monkeypatch.setattr(identity.os, "fsync", look_at_the_name_at_the_last_byte)
    handle = identity.copy_verified_snapshot(source, destination, expected)
    try:
        assert named_at_the_last_byte == [False], "the copy still had its name while it was being written"
        assert handle.verify() == expected
    finally:
        handle.close()


def test_held_sources_are_rewound_before_each_hand_off(tmp_path):
    import kinocut.source_identity as identity

    if sys.platform != "darwin":
        pytest.skip("only macOS hands a child the same open file description, offset included")
    source, expected = _payload_source(tmp_path, b"0123456789" * 10)
    handle = identity.copy_verified_snapshot(source, tmp_path / "snapshot.mp4", expected)
    other = os.open(source, os.O_RDONLY)
    try:
        assert os.read(handle.fd, 5) == b"01234"
        identity.rewind_held_sources(handle.pass_fds)
        assert os.lseek(handle.fd, 0, os.SEEK_CUR) == 0, "a held source starts over for the next child"
        assert os.read(other, 3) == b"012"
        identity.rewind_held_sources((other,))
        assert os.lseek(other, 0, os.SEEK_CUR) == 3, "a descriptor Kinocut does not hold is left alone"
    finally:
        os.close(other)
        handle.close()


def _open_for_writing(path) -> None:
    with open(path, "r+b"):
        pass


def test_verified_snapshot_on_windows_holds_against_other_named_routes_to_the_same_file(tmp_path):
    import ctypes

    import kinocut.source_identity as identity

    if identity._snapshot_mechanism() != "unshared":
        pytest.skip("only Windows holds its snapshot by a handle that denies write and delete sharing")
    source, expected = _payload_source(tmp_path, b"windows-source-bytes")
    work = tmp_path / "work"
    work.mkdir()
    handle = identity.copy_verified_snapshot(source, work / "snapshot.mp4", expected)
    path = work / "snapshot.mp4"
    try:
        with pytest.raises(OSError):
            _open_for_writing(f"{path}::$DATA")  # the main data stream, named explicitly
        alias = work / "alias.mp3"
        try:
            os.link(path, alias)
        except OSError:
            pass
        else:
            with pytest.raises(OSError):
                _open_for_writing(alias)  # another name for the same file is no way in
        with pytest.raises(OSError):
            work.rename(tmp_path / "moved-workspace")  # the workspace cannot be moved out from under the render
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = ctypes.c_void_p
        kernel32.CreateFileW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_void_p,
        ]
        generic_write, share_everything, open_existing, backup_semantics = 0x40000000, 7, 3, 0x02000000
        assert (
            kernel32.CreateFileW(
                str(path), generic_write, share_everything, None, open_existing, backup_semantics, None
            )
            == ctypes.c_void_p(-1).value
        )
        assert handle.verify() == expected, "still the verified bytes afterwards"
    finally:
        handle.close()
    assert not path.exists()


def _stand_in_for_the_platform(monkeypatch, identity, mechanism):
    """Pin the mechanism selector; where its platform calls do not exist, stand in with POSIX ones."""
    monkeypatch.setattr(identity, "_snapshot_mechanism", lambda: mechanism)
    if mechanism == "sealed" and not identity.kernel_seals_available():
        # No memfd_create here: a duplicate keeps the held descriptor reading this run's copied
        # bytes, which is all the handover's named-cleanup decisions need.
        monkeypatch.setattr(identity, "_sealed_snapshot_fd", lambda source_fd: os.dup(source_fd))
    if mechanism == "unshared" and os.name != "nt":
        # No CreateFileW here: a plain read-only open stands in for the no-sharing handle.
        monkeypatch.setattr(
            identity,
            "_unshared_read_fd",
            lambda path: os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)),
        )


def _finished_copy(identity, source, destination, expected):
    """Run one snapshot copy to its end, close anything it returns, return its error (None on success)."""
    try:
        handle = identity.copy_verified_snapshot(source, destination, expected)
    except MCPVideoError as error:
        return error
    handle.close()
    return None


@pytest.mark.parametrize("mechanism", ["unlinked", "sealed", "unshared"])
def test_a_rival_that_appears_while_the_descriptor_is_hashed_survives_and_fails_the_copy(
    monkeypatch, tmp_path, mechanism
):
    """The hash runs after the handover's named step, so a rival there is never Kinocut's to delete."""
    import kinocut.source_identity as identity

    if os.name == "nt":
        pytest.skip(
            "on Windows the handover holds the name open without delete sharing, so no rival can "
            "appear there, and the POSIX simulations of the other branches need os.fchmod"
        )
    _stand_in_for_the_platform(monkeypatch, identity, mechanism)
    source, expected = _payload_source(tmp_path, b"hash-race-source-bytes")
    destination = tmp_path / "snapshot.mp4"
    real_stream_identity = identity._stream_fd_identity

    def rival_arrives_during_the_hash(fd):
        if mechanism == "unlinked":
            # The handover already unlinked this run's copy, so the name is free and the rival
            # simply takes it; nothing standing is being replaced.
            destination.write_bytes(_RIVAL)
        else:
            # This run's copy still owns the name: the rival is made under another name and moved
            # in by rename, never created over the occupied path.
            rival = tmp_path / "hash-race-rival.bin"
            rival.write_bytes(_RIVAL)
            os.replace(rival, destination)
        return real_stream_identity(fd)

    monkeypatch.setattr(identity, "_stream_fd_identity", rival_arrives_during_the_hash)
    error = _finished_copy(identity, str(source), destination, expected)
    assert error is not None and error.code == "source_identity_changed"
    assert "changed" in str(error)
    assert destination.read_bytes() == _RIVAL, "the rival is not Kinocut's to delete"
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["snapshot.mp4", "source.mp4"], (
        "nothing of Kinocut's remains"
    )


@pytest.mark.parametrize("mechanism", ["unlinked", "sealed", "unshared"])
def test_a_rival_that_appears_midway_through_a_failing_copy_survives_the_cleanup(monkeypatch, tmp_path, mechanism):
    """A failing copy removes the object it created and only that; a rival swapped in midway stays."""
    import kinocut.source_identity as identity

    if os.name == "nt":
        pytest.skip("the partial file is held open without delete sharing, so Windows cannot rename over it")
    _stand_in_for_the_platform(monkeypatch, identity, mechanism)
    source, expected = _payload_source(tmp_path, b"midway-rival-source-bytes")
    destination = tmp_path / "snapshot.mp4"

    def rival_replaces_the_partial_then_the_sync_refuses(fd):
        # The partial still owns the name, so the rival is made under another name and moved in by
        # rename, never created over the occupied path.
        rival = tmp_path / "midway-rival.bin"
        rival.write_bytes(_RIVAL)
        os.replace(rival, destination)
        raise OSError(5, "sync refused")

    monkeypatch.setattr(identity.os, "fsync", rival_replaces_the_partial_then_the_sync_refuses)
    error = _finished_copy(identity, str(source), destination, expected)
    assert error is not None and error.code == "source_identity_changed"
    assert "operating system error 5" in str(error)
    assert destination.read_bytes() == _RIVAL, "the rival is not Kinocut's to delete"
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["snapshot.mp4", "source.mp4"], (
        "nothing of Kinocut's remains"
    )


def _open_descriptor_count() -> int:
    """How many descriptors this process holds, by the host's own route: procfs on Linux, ``/dev/fd`` on macOS, the CRT on Windows."""
    if os.name == "nt":
        import msvcrt

        count = 0
        for descriptor in range(1024):
            try:
                msvcrt.get_osfhandle(descriptor)
            except OSError:
                continue
            count += 1
        return count
    return len(os.listdir("/proc/self/fd" if sys.platform == "linux" else "/dev/fd"))


def test_an_interrupt_while_the_held_snapshot_is_opened_leaks_no_handle(tmp_path, monkeypatch):
    """A ``KeyboardInterrupt`` inside the host's own snapshot call propagates and closes what it opened.

    Each host runs its own branch: the sealed copy on Linux, the unnamed copy on macOS, the
    unshared copy on Windows. The sealed copy cleaned up only on ``OSError`` and left its memory
    file open until the process exited; the other two clean up on any exception, and this pins
    that they still do. Nothing here is skipped: a host that can hold a snapshot runs its branch.
    """
    import kinocut.source_identity as identity

    source, _expected = _payload_source(tmp_path, b"interrupted-copy-bytes")
    work = tmp_path / "work"
    work.mkdir()
    mechanism = identity._snapshot_mechanism()
    if mechanism == "sealed":
        source_fd = os.open(source, os.O_RDONLY)
        real_read = os.read

        def interrupt(fd, size):
            if fd == source_fd:
                raise KeyboardInterrupt
            return real_read(fd, size)

        before = _open_descriptor_count()
        monkeypatch.setattr(identity.os, "read", interrupt)
        try:
            with pytest.raises(KeyboardInterrupt):
                identity._sealed_snapshot_fd(source_fd)
        finally:
            monkeypatch.undo()
            os.close(source_fd)
        assert _open_descriptor_count() == before, "the sealed copy's descriptor must not outlive the interrupt"
    elif mechanism == "unlinked":
        destination = work / "snapshot.mp4"
        created_fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        created = os.fstat(created_fd)
        os.close(created_fd)
        before = _open_descriptor_count()
        monkeypatch.setattr(Path, "unlink", lambda self, *args, **options: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            identity._unnamed_read_fd(destination, created)
        monkeypatch.undo()
        assert _open_descriptor_count() == before, "the unnamed copy's descriptor must not outlive the interrupt"
        assert destination.exists(), "the copy keeps its name: its unlink never ran"
        os.unlink(destination)
    else:
        import msvcrt

        destination = work / "snapshot.mp4"
        destination.write_bytes(b"a private copy")
        monkeypatch.setattr(msvcrt, "open_osfhandle", lambda handle, flags: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            identity._unshared_read_fd(destination)
        monkeypatch.undo()
        os.unlink(destination)  # while the handle stood without delete sharing, this was refused


def test_a_denying_umask_leaves_the_copy_held_the_way_this_host_holds_it(tmp_path):
    """The copy is created through a umask that denies everything, and ends held as this host holds it.

    A create mode passes through the umask: under 0o777 the disk copy is born with no permission at
    all, and the reopen by name that every host's snapshot takes would be refused. The copy is put
    at 0o400 after it is created instead, so it does not depend on the umask; Windows has no such
    bits and keeps its copy writable by name, as removing it needs.
    """
    import kinocut.source_identity as identity

    payload = b"umask-source-bytes"
    source, expected = _payload_source(tmp_path, payload)
    work = tmp_path / "work"
    work.mkdir()
    previous = os.umask(0o777)
    try:
        handle = identity.copy_verified_snapshot(source, work / "snapshot.mp4", expected)
    finally:
        os.umask(previous)
    try:
        assert handle.verify() == expected, "the copy exists and holds the verified bytes"
        if os.name == "nt":
            assert os.access(handle.path, os.W_OK), "the private copy stays writable by name"
        else:
            assert os.fstat(handle.fd).st_mode & 0o777 == 0o400, "the copy is read-only"
            opened = os.open(handle.path, os.O_RDONLY)
            try:
                assert os.read(opened, len(payload)) == payload, "the copy opens read-only by the held descriptor"
            finally:
                os.close(opened)
    finally:
        handle.close()
