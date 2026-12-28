"""Forgetting a review page removes only the object that was inspected.

The removal answers to the identity taken at the inspection: a link or file
substituted for the inspected object between the ledger judgement and the
removal must survive untouched, with its target. The real ledger pair is
exercised throughout: the substitution is staged at the narrowest seam, the
final ``lstat`` inside ``unlink_identity``, so the judgement judges the very
object that was inspected and the final look sees the rival.
"""

from __future__ import annotations

import contextlib
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest

from kinocut.errors import MCPVideoError
from kinocut.output_ledger import owns_symlink, record_output
from kinocut.publication import _ledger
from kinocut.review_open import clear_media, forget_page, link_media


@contextlib.contextmanager
def swap_at_the_final_lstat(original: Path, moved: Path, rival: Path) -> Iterator[None]:
    """Rename *original* away and move *rival* in, just before unlink_identity's final look.

    The rival is made under its own name while the original still stands at the shared
    one and moved in with a rename, so the name never loses its object and gains a
    fresh one: a file made anew at the name can be handed the freed inode number again
    (Linux does) and would then pass for the original by device and inode.
    """
    real_lstat = os.lstat
    swapped = False

    def lstat_while_swapping(path: object, *args: object, **kwargs: object) -> object:
        nonlocal swapped
        if not swapped and os.fspath(path) == str(original) and sys._getframe(1).f_code.co_name == "unlink_identity":
            swapped = True  # the inspection took the very object receipted; before the final look,
            original.rename(moved)  # ... the inspected object is renamed away, and
            os.replace(rival, original)  # a rival that existed beside all along is moved in
        return real_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

    with patch("os.lstat", lstat_while_swapping):
        yield


def test_a_page_swapped_for_a_link_mid_judgement_survives_with_its_target(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere.html"
    target.write_text("<html>kinocut page elsewhere</html>", encoding="utf-8")
    record_output(str(target))
    page = tmp_path / "review.html"
    page.write_text("<html>kinocut page</html>", encoding="utf-8")
    record_output(str(page))  # a page Kinocut wrote and receipted earlier
    rival = tmp_path / "rival-link.html"
    rival.symlink_to(target)  # a link made beside, while the page still stood at the name

    with swap_at_the_final_lstat(page, tmp_path / "review-moved-away.html", rival):
        forget_page(tmp_path)

    assert page.is_symlink() and os.readlink(page) == str(target), "the substituted link survives"
    assert target.exists(), "and its target with it"
    away = tmp_path / "review-moved-away.html"
    assert away.is_file(), "the inspected page, renamed away, stays"


def test_a_media_link_swapped_in_before_the_removal_survives(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_text("clip", encoding="utf-8")
    link_media(tmp_path, str(clip))  # Kinocut's own receipted link at media.mp4
    mine = tmp_path / "mine.mp4"
    mine.write_text("mine", encoding="utf-8")
    link = tmp_path / "media.mp4"
    rival = tmp_path / "mine-link.mp4"
    rival.symlink_to(mine)  # a link made beside, while Kinocut's still stood at the name

    with swap_at_the_final_lstat(link, tmp_path / "kinocut-link-moved-away.mp4", rival):
        clear_media(tmp_path)

    assert link.is_symlink() and os.readlink(link) == str(mine), "the swapped-in link survives"
    assert mine.exists(), "and what it points at with it"
    away = tmp_path / "kinocut-link-moved-away.mp4"
    assert away.is_symlink() and os.readlink(away) == str(clip), "the inspected link, renamed away, stays"


def test_a_rival_taking_the_name_between_the_creation_and_the_receipt_is_never_receipted(
    tmp_path: Path,
) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_text("clip", encoding="utf-8")
    bay = tmp_path / "bay"
    bay.mkdir()
    mine = tmp_path / "mine.mp4"
    mine.write_text("mine", encoding="utf-8")
    rival = tmp_path / "rival-link.mp4"
    rival.symlink_to(mine)  # the rival exists beside, under its own name, before any of this
    link = bay / "media.mp4"
    real_rename = _ledger.rename_into_place

    def rival_takes_the_name(directory: Path, staged: str, final: str) -> None:
        if os.fspath(Path(directory) / final) == str(link):
            os.replace(rival, link)  # a rival that existed beside all along takes the name,
        real_rename(directory, staged, final)  # ... and the exclusive move still refuses it

    with patch.object(_ledger, "rename_into_place", rival_takes_the_name), pytest.raises(MCPVideoError) as refused:
        link_media(bay, str(clip))

    assert refused.value.code == "media_name_taken", "the refusal is the typed one"
    assert link.is_symlink() and os.readlink(link) == str(mine), "the rival stands there"
    assert not owns_symlink(str(link)), "the ledger never made the rival Kinocut's"
    clear_media(bay)
    assert link.is_symlink() and os.readlink(link) == str(mine), "the unreceipted rival survives the clearing"
    assert [p.name for p in bay.iterdir() if p.name.startswith(".")] == [], (
        "the staged link Kinocut did not publish is cleaned away"
    )


def test_a_name_taken_before_the_link_is_made_is_refused_and_left_alone(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_text("clip", encoding="utf-8")
    bay = tmp_path / "bay"
    bay.mkdir()
    foreign = bay / "media.mp4"
    real_symlink = os.symlink

    def plant_a_file_of_the_users(target: str, path: str) -> None:
        foreign.write_text("mine", encoding="utf-8")  # a file of the user's takes the name right at the create
        real_symlink(target, path)

    with patch("kinocut.review_open.os.symlink", plant_a_file_of_the_users), pytest.raises(MCPVideoError) as refused:
        link_media(bay, str(clip))

    assert refused.value.code == "media_name_taken", "the refusal is the typed one, never a bare FileExistsError"
    assert foreign.is_file() and not foreign.is_symlink(), "the file that took the name survives"


def test_a_cleared_link_whose_name_is_taken_again_before_the_new_link_is_refused(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_text("clip", encoding="utf-8")
    bay = tmp_path / "bay"
    bay.mkdir()
    link_media(bay, str(clip))  # Kinocut's own link from an earlier open, cleared as the new open starts
    foreign = bay / "media.mp4"
    real_symlink = os.symlink

    def clear_then_plant(target: str, path: str) -> None:
        foreign.write_text("mine", encoding="utf-8")  # by the time the link is made, the name is taken again
        real_symlink(target, path)

    with patch("kinocut.review_open.os.symlink", clear_then_plant), pytest.raises(MCPVideoError) as refused:
        link_media(bay, str(clip))

    assert refused.value.code == "media_name_taken", "the refusal is the typed one, never a bare FileExistsError"
    assert foreign.is_file() and not foreign.is_symlink(), "what took the name survives"
