"""Follow-up hostile tests for the verified-snapshot copy's own two hands: its descriptors and its window.

The copy wraps the raw source and target descriptors in file objects after the exclusive create,
and on macOS takes the copy's name away before its first byte. These tests hold each of those
steps against a failure injected at exactly that step: a wrap that refuses must not leave the
descriptor it never took over behind, and a rival hard link taken in the window before the
unlink must fail the copy instead of leaving the snapshot rewritable through the other name.
"""

from __future__ import annotations

import hashlib
import os

import pytest

from kinocut.errors import MCPVideoError


def _identity_of(payload: bytes):
    """The identity the product must report, derived here and not by the product's own hashing."""
    from kinocut.source_identity import SourceIdentity

    return SourceIdentity(asset_id="sha256:" + hashlib.sha256(payload).hexdigest(), byte_size=len(payload))


def _payload_source(tmp_path, payload: bytes):
    source = tmp_path / "source.mp4"
    source.write_bytes(payload)
    return str(source), _identity_of(payload)


def _open_descriptors() -> list[str]:
    return sorted(os.listdir("/dev/fd"))


@pytest.mark.skipif(os.name == "nt", reason="Windows has no /dev/fd to count open descriptors by")
@pytest.mark.parametrize("mode", ["rb", "wb"])
def test_a_failed_descriptor_wrap_closes_what_it_never_took_over(monkeypatch, tmp_path, mode):
    """A wrap that raises must close the raw descriptor, and the copy must still refuse as typed."""
    import kinocut.source_identity as identity

    if not identity.immutable_verified_snapshot_available():
        pytest.skip("immutable verified source snapshots are unavailable")
    source, expected = _payload_source(tmp_path, b"wrap-failure-source-bytes")
    destination = tmp_path / "snapshot.mp4"
    original_fdopen = identity.os.fdopen

    def refusing_fdopen(fd, open_mode, *args, **options):
        if open_mode == mode:
            raise OSError(22, "wrap refused")
        return original_fdopen(fd, open_mode, *args, **options)

    monkeypatch.setattr(identity.os, "fdopen", refusing_fdopen)
    before = _open_descriptors()
    with pytest.raises(MCPVideoError) as refused:
        identity.copy_verified_snapshot(source, destination, expected)
    assert _open_descriptors() == before, f"the descriptor the {mode} wrap never took over must not leak"
    assert refused.value.code == "source_identity_changed", "the refusal stays the typed identity error"
    assert not destination.exists(), "no partial file of this invocation's remains"


def test_a_hard_link_taken_before_the_name_goes_fails_the_copy(monkeypatch, tmp_path):
    """A same-user hard link in the window before the unlink would keep the snapshot rewritable."""
    import kinocut.source_identity as identity

    if identity._snapshot_mechanism() != "unlinked":
        pytest.skip("only macOS holds its snapshot as an unlinked read-only file")
    source, expected = _payload_source(tmp_path, b"rival-link-source-bytes")
    destination = tmp_path / "snapshot.mp4"
    rival = tmp_path / "rival-link.bin"
    real_unnamed = identity._unnamed_read_fd

    def link_before_the_name_goes(destination_, created):
        os.link(destination_, rival)  # a same-user process hard-links the empty copy in the window
        return real_unnamed(destination_, created)

    monkeypatch.setattr(identity, "_unnamed_read_fd", link_before_the_name_goes)
    before = _open_descriptors()
    with pytest.raises(MCPVideoError) as refused:
        identity.copy_verified_snapshot(source, destination, expected)
    assert refused.value.code == "source_identity_changed", "the copy refuses, it does not hand out a rewritable fd"
    assert rival.exists(), "the other name is not Kinocut's to remove"
    assert _open_descriptors() == before, "the refused copy's descriptor must not leak"


class _ReaderThatHandsTheNumberOn:
    """A reader stand-in whose close hands the descriptor's number to the next open."""

    def __init__(self, wrapped, reopen):
        self._wrapped = wrapped
        self._reopen = reopen

    def __enter__(self):
        self._wrapped.__enter__()
        return self

    def __exit__(self, *args):
        return self._wrapped.__exit__(*args)

    def fileno(self):
        return self._wrapped.fileno()

    def read(self, size):
        return self._wrapped.read(size)

    def close(self):
        self._wrapped.close()  # the reader closes the descriptor it owns, freeing its number
        self._reopen()


@pytest.mark.skipif(os.name == "nt", reason="Windows has no /dev/fd to count open descriptors by")
def test_a_descriptor_number_reused_during_a_failed_wrap_is_not_closed_again(monkeypatch, tmp_path):
    """The wrapped reader owns its descriptor: the failed wrap never closes the number again.

    The reader's own close frees the source descriptor's number, and the next open takes it. A
    cleanup that then closes the number by hand kills that unrelated open file — the audit's
    forced reuse closed a descriptor Kinocut never held.
    """
    import kinocut.source_identity as identity

    if not identity.immutable_verified_snapshot_available():
        pytest.skip("immutable verified source snapshots are unavailable")
    source, expected = _payload_source(tmp_path, b"wrap-reuse-source-bytes")
    destination = tmp_path / "snapshot.mp4"
    original_fdopen = identity.os.fdopen
    wrapped: list[int] = []
    reused: list[int] = []
    spares: list[int] = []

    def hand_the_number_on() -> None:
        opened = os.open(source, os.O_RDONLY)  # the number the reader just freed is the lowest free one
        while opened != wrapped[0] and len(spares) < 64:  # a lower free number first: keep going until the very one
            spares.append(opened)
            opened = os.open(source, os.O_RDONLY)
        reused.append(opened)

    def refusing_writer_and_reusing_reader(fd, open_mode, *args, **options):
        if open_mode == "wb":
            raise OSError(22, "wrap refused")
        reader = original_fdopen(fd, open_mode, *args, **options)
        wrapped.append(fd)
        return _ReaderThatHandsTheNumberOn(reader, hand_the_number_on)

    monkeypatch.setattr(identity.os, "fdopen", refusing_writer_and_reusing_reader)
    before = _open_descriptors()
    with pytest.raises(MCPVideoError) as refused:
        identity.copy_verified_snapshot(source, destination, expected)

    assert refused.value.code == "source_identity_changed", "the refusal stays the typed identity error"
    assert wrapped and reused and reused[0] == wrapped[0], (
        "the hook ran: the reader's close really handed its number to another open"
    )
    assert os.pread(reused[0], 5, 0) == b"wrap-", (
        "the unrelated descriptor that took the number is still open and readable"
    )
    assert not destination.exists(), "no partial file of this invocation's remains"
    for fd in (*reused, *spares):
        os.close(fd)
    assert _open_descriptors() == before, "nothing else leaked either"
