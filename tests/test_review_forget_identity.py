"""Forgetting a review page removes only the object that was inspected.

The removal answers to the identity taken at the inspection: a link or file
substituted for the inspected object between the ledger judgement and the
removal must survive untouched, with its target.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from kinocut.errors import MCPVideoError
from kinocut.output_ledger import owns as owns_output, owns_symlink, record_output
from kinocut.review_open import clear_media, forget_page, link_media


def test_a_page_swapped_for_a_link_mid_judgement_survives_with_its_target(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere.html"
    target.write_text("<html>kinocut page elsewhere</html>", encoding="utf-8")
    record_output(str(target))
    page = tmp_path / "review.html"
    page.write_text("<html>kinocut page</html>", encoding="utf-8")
    record_output(str(page))  # a page Kinocut wrote and receipted earlier

    def judge_while_swapping(path: str, _current: object) -> bool:
        verdict = owns_output(path)  # the judgement: the page is Kinocut's
        page.rename(tmp_path / "review-moved-away.html")  # ... and before the removal,
        page.symlink_to(target)  # a link takes its place
        return verdict

    with patch("kinocut.review_open.owns_identity", judge_while_swapping):
        forget_page(tmp_path)

    assert page.is_symlink(), "the substituted link must survive the forgetting"
    assert target.exists(), "and its target with it"
    assert (tmp_path / "review-moved-away.html").exists()


def test_a_media_link_swapped_in_before_the_removal_survives(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    clip.write_text("clip", encoding="utf-8")
    link_media(tmp_path, str(clip))  # Kinocut's own receipted link at media.mp4
    mine = tmp_path / "mine.mp4"
    mine.write_text("mine", encoding="utf-8")
    link = tmp_path / "media.mp4"
    mine_link = tmp_path / "mine-link.mp4"
    swapped = False

    def judge_then_swap(path: str, _current: object) -> bool:
        # The user's link is made beside the name and moved in: it existed while Kinocut's did,
        # so its identity is another's on every filesystem. Made at the name after an unlink, it
        # can be handed the freed inode number again (Linux does), and would then pass for
        # Kinocut's own by device and inode.
        nonlocal swapped
        verdict = owns_symlink(path)  # the judgement: this link is Kinocut's
        if not swapped:  # ... and before the removal, a link of the user's takes its place
            mine_link.symlink_to(mine)
            os.replace(mine_link, link)
            swapped = True
        return verdict

    with patch("kinocut.review_open.owns_identity", judge_then_swap):
        clear_media(tmp_path)

    assert link.is_symlink() and os.readlink(link) == str(mine), "the swapped-in link survives"
    assert mine.exists(), "and what it points at with it"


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
