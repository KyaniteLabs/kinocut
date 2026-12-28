"""The macOS exclusive-rename branch must keep its atomicity promises.

``kinocut.publication._anchor._rename_exclusive`` reaches macOS
``renameatx_np`` with ``RENAME_EXCL`` (create without replacing a rival) or
``RENAME_SWAP`` (atomic exchange of two entries). Before this file the branch
had no test on any platform: every test that executed ``_rename_exclusive``
was Linux-gated (``renameat2``). These tests run the real syscall against
real files in a temporary directory and assert what the branch promises: an
exclusive create publishes onto a free name, refuses to replace an existing
target, a swap exchanges the two entries in place, and a refused call leaves
both files exactly as they were.
"""

import errno
import sys

import pytest

from kinocut.publication._anchor import _Directory, _rename_exclusive

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin",
    reason="exercises the macOS renameatx_np(RENAME_EXCL / RENAME_SWAP) branch; "
    "Linux is covered by the renameat2-gated tests in test_track2_surface_issues.py",
)


@pytest.fixture
def anchor(tmp_path):
    directory = _Directory(str(tmp_path))
    try:
        yield directory
    finally:
        directory.close()


def test_exclusive_create_publishes_a_free_destination(anchor, tmp_path):
    (tmp_path / "staged.bin").write_bytes(b"staged bytes")
    _rename_exclusive(anchor, "staged.bin", "final.bin")
    assert sorted(path.name for path in tmp_path.iterdir()) == ["final.bin"]
    assert (tmp_path / "final.bin").read_bytes() == b"staged bytes"


def test_exclusive_create_refuses_to_replace_an_existing_target(anchor, tmp_path):
    (tmp_path / "staged.bin").write_bytes(b"staged")
    (tmp_path / "final.bin").write_bytes(b"published")
    with pytest.raises(OSError) as conflict:
        _rename_exclusive(anchor, "staged.bin", "final.bin")
    assert conflict.value.errno == errno.EEXIST
    # The refused call must have been a no-op: the rival keeps the name and
    # the staged file is still staged under its own name.
    assert (tmp_path / "staged.bin").read_bytes() == b"staged"
    assert (tmp_path / "final.bin").read_bytes() == b"published"


def test_swap_exchanges_two_entries_in_place(anchor, tmp_path):
    (tmp_path / "a.bin").write_bytes(b"alpha")
    (tmp_path / "b.bin").write_bytes(b"beta")
    staged_inode = (tmp_path / "a.bin").stat().st_ino
    visible_inode = (tmp_path / "b.bin").stat().st_ino
    _rename_exclusive(anchor, "a.bin", "b.bin", exchange=True)
    assert (tmp_path / "a.bin").read_bytes() == b"beta"
    assert (tmp_path / "b.bin").read_bytes() == b"alpha"
    # The swap moves identities, not copies: each name now stats as the
    # other entry's original inode, which is what lets publication adopt a
    # staged tree without the visible name ever changing identity.
    assert (tmp_path / "b.bin").stat().st_ino == staged_inode
    assert (tmp_path / "a.bin").stat().st_ino == visible_inode
