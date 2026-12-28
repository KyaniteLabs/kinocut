"""The review bay's link is receipted by the identity taken under its private staging name.

The link Kinocut makes is created and inspected at a staging name nothing else reaches, then
moved onto ``media.<ext>`` with the exclusive rename, so a rival to the same target that takes
the public name can never be the link the receipt covers. Both rival windows are exercised by
substitution by rename: the rival is made under its own name while Kinocut's link still stands
at the shared one, and moved in with ``os.replace`` — the name never loses its object and gains
a fresh one, which some filesystems would hand the freed inode number of the old object.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from kinocut.errors import MCPVideoError
from kinocut.publication._ledger import owns_symlink
from kinocut.review_open import clear_media, link_media


def test_a_same_target_rival_taking_the_name_before_the_receipt_is_never_receipted(tmp_path: Path) -> None:
    """The rival replaces the link between the create and the receipt: it is never receipted.

    On a runtime that receipts by the ``lstat`` taken at the public name right after
    ``os.symlink``, this same-target rival reads back as the link Kinocut made, passes the
    check, is receipted in the rival's place — and the next clearing deletes it.
    """
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"clip")
    bay = tmp_path / "bay"
    bay.mkdir()
    link = bay / "media.mp4"
    target = os.path.realpath(clip)  # the target the way Kinocut writes it into the link
    rival = tmp_path / "rival-link.mp4"
    rival.symlink_to(target)  # the same target, beside, under its own name, before any of this
    away = tmp_path / "kinocut-link-aside.mp4"
    real_symlink = os.symlink

    def rival_replaces_the_link(link_target: str, link_path: str) -> None:
        real_symlink(link_target, link_path)  # Kinocut's link is made at the public name,
        if Path(link_path) == link:
            os.rename(link_path, away)  # ... renamed aside but still Kinocut's, and
            os.replace(rival, link_path)  # the same-target rival that existed beside takes the name

    with patch("os.symlink", rival_replaces_the_link):
        link_media(bay, str(clip))  # the staged name is not the public one, so the rival never gets in

    assert os.readlink(link) == target and owns_symlink(str(link)), "what stands there is Kinocut's receipted link"
    assert rival.is_symlink(), "the rival beside is never consumed into Kinocut's receipt"
    clear_media(bay)
    assert rival.is_symlink() and os.readlink(rival) == target, "the rival survives the clearing untouched"


def test_a_same_target_rival_taking_the_name_between_the_receipt_and_the_publish_is_refused(
    tmp_path: Path,
) -> None:
    """The rival takes the name the moment Kinocut has inspected its own link, before the move."""
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"clip")
    bay = tmp_path / "bay"
    bay.mkdir()
    link = bay / "media.mp4"
    target = os.path.realpath(clip)
    rival = tmp_path / "rival-link.mp4"
    rival.symlink_to(target)  # the same target, beside, under its own name, before any of this
    away = tmp_path / "kinocut-link-aside.mp4"
    real_readlink = os.readlink

    def rival_takes_the_name(path: object, *args: object, **kwargs: object) -> str:
        result = real_readlink(path, *args, **kwargs)  # Kinocut's own link is what it read back
        inspection = sys._getframe(1).f_code.co_name in ("link_media", "stage_and_publish_symlink")
        if inspection and Path(path).parent == link.parent:  # the bay's own readback only
            if link.is_symlink():  # the runtime that inspected at the public name:
                os.rename(link, away)  # Kinocut's link, renamed aside but still Kinocut's
            if not link.is_symlink():
                os.replace(rival, link)  # the same-target rival that existed beside takes the name
        return result

    with (
        patch("os.readlink", rival_takes_the_name),
        pytest.raises(MCPVideoError) as refused,
    ):
        link_media(bay, str(clip))

    assert refused.value.code == "media_name_taken", "the refusal is the typed one"
    assert os.readlink(link) == target, "the rival stands there, untouched"
    assert not owns_symlink(str(link)), "the ledger never made the rival Kinocut's"
    assert [p.name for p in bay.iterdir()] == ["media.mp4"], "the staged link Kinocut did not publish is cleaned away"
    clear_media(bay)
    assert link.is_symlink() and os.readlink(link) == target, "the unreceipted rival survives the clearing"


def test_a_healthy_link_is_receipted_by_its_own_identity_and_the_clearing_takes_it_down(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"clip")
    bay = tmp_path / "bay"
    bay.mkdir()
    link = bay / "media.mp4"
    linked = link_media(bay, str(clip))

    assert (linked["name"], Path(linked["link"])) == ("media.mp4", link)
    assert os.readlink(link) == os.path.realpath(clip), "the link reads back as the clip"
    assert owns_symlink(str(link)), "the link Kinocut made is receipted"
    clear_media(bay)
    assert not link.is_symlink() and list(bay.iterdir()) == [], "the receipted link goes, and nothing lingers"


def test_kinocut_s_own_link_is_replaced_by_the_next_open(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"clip")
    other = tmp_path / "other.mov"
    other.write_bytes(b"other")
    bay = tmp_path / "bay"
    bay.mkdir()
    link_media(bay, str(clip))
    linked = link_media(bay, str(other))

    assert linked["name"] == "media.mov"
    assert os.readlink(bay / "media.mov") == os.path.realpath(other), "the new link is in place"
    assert [p.name for p in bay.iterdir()] == ["media.mov"], "the earlier link is gone, no staging lingers"
    assert owns_symlink(str(bay / "media.mov")), "the replacement is receipted by its own identity"
    clear_media(bay)
    assert list(bay.iterdir()) == [], "and the clearing takes the replacement down"
