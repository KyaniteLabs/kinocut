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
from kinocut.publication import _ledger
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


@pytest.mark.skipif(
    os.name == "nt",
    reason="Windows realpath resolves no symlinked parent, so the extra ledger name forms collapse onto today's there",
)
def test_a_bay_reached_through_a_symlinked_parent_is_owned_by_both_spellings(tmp_path: Path) -> None:
    """A bay linked in through one spelling of its folder is Kinocut's under the other spelling too."""
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"clip")
    real = tmp_path / "real-bay"
    real.mkdir()
    sym = tmp_path / "sym-bay"
    sym.symlink_to(real)  # the same folder under another name, the way /tmp and /private/tmp differ

    link_media(sym, str(clip))

    assert owns_symlink(str(sym / "media.mp4")), "the spelling Kinocut linked through owns its link"
    assert owns_symlink(str(real / "media.mp4")), "the real spelling of the same folder owns it too"
    clear_media(real)
    assert not (real / "media.mp4").is_symlink(), "clearing by the real spelling takes the link down"
    linked = link_media(real, str(clip))
    assert linked["name"] == "media.mp4", "relinking by the other spelling succeeds, no media_name_taken"
    assert os.readlink(real / "media.mp4") == os.path.realpath(clip)
    clear_media(sym)
    assert not (real / "media.mp4").is_symlink(), "clearing by the symlinked spelling takes that link down too"


@pytest.mark.skipif(
    os.name == "nt",
    reason="Windows realpath resolves no symlinked parent, so the extra ledger name forms collapse onto today's there",
)
def test_linking_by_the_real_spelling_clears_and_relinks_by_the_symlinked_one(tmp_path: Path) -> None:
    """The other order round trips: linked by the real spelling, cleared and relinked by the symlinked one."""
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"clip")
    real = tmp_path / "real-bay"
    real.mkdir()
    sym = tmp_path / "sym-bay"
    sym.symlink_to(real)
    link_media(real, str(clip))

    clear_media(sym)
    assert not (real / "media.mp4").is_symlink(), "the clearing by the symlinked spelling finds Kinocut's link"
    linked = link_media(sym, str(clip))
    assert linked["name"] == "media.mp4", "relinking through the symlinked spelling does not refuse Kinocut's own link"
    assert os.readlink(real / "media.mp4") == os.path.realpath(clip)
    clear_media(real)
    assert list(real.iterdir()) == [], "and the clearing by the real spelling takes that one down"


@pytest.mark.skipif(
    os.name == "nt",
    reason="Windows realpath resolves no symlinked parent, so the extra ledger name forms collapse onto today's there",
)
def test_a_link_of_the_user_s_own_survives_the_clearing_by_both_spellings(tmp_path: Path) -> None:
    """The wider lookup never loosens the judgement: a hand-made link has no receipt under any spelling."""
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"clip")
    real = tmp_path / "real-bay"
    real.mkdir()
    sym = tmp_path / "sym-bay"
    sym.symlink_to(real)
    own = real / "media.mp4"
    own.symlink_to(os.path.realpath(clip))  # a link of the user's own, no ledger row anywhere

    clear_media(real)
    assert own.is_symlink(), "clearing by the real spelling leaves a link of the user's standing"
    clear_media(sym)
    assert own.is_symlink(), "clearing by the symlinked spelling leaves it standing too"


def test_a_staging_draw_that_lands_on_a_held_name_refuses_and_its_occupant_survives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The draw of the staging name failing removes nothing: that name was never Kinocut's."""
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"clip")
    bay = tmp_path / "bay"
    bay.mkdir()
    link = bay / "media.mp4"
    occupant = bay / ".kinocut-link.0123456789abcdef.staging"
    occupant.write_bytes(b"mine")  # whoever holds the drawn staging name held it before this call
    monkeypatch.setattr(_ledger.secrets, "token_hex", lambda size: "0123456789abcdef")

    with pytest.raises(MCPVideoError) as refused:
        link_media(bay, str(clip))

    assert refused.value.code == "media_name_taken", "the caller hears the typed refusal, not a bare FileExistsError"
    assert occupant.read_bytes() == b"mine", "the occupant of the staging name is not Kinocut's to delete"
    assert not os.path.lexists(link), "the public name is untouched"


def test_a_file_substituted_at_the_staged_name_survives_the_typed_refusal(tmp_path: Path) -> None:
    """A regular file put over the private staging name is never removed and never published.

    The staged name is drawn, made, and only then inspected, so a substitution there before the
    read-back is caught before any identity is taken: the call refuses as typed and the stranger's
    file is left standing exactly where it was put.
    """
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"clip")
    bay = tmp_path / "bay"
    bay.mkdir()
    link = bay / "media.mp4"
    real_symlink = os.symlink
    fired: list[Path] = []

    def someone_takes_the_staged_name(link_target: str, link_path: Path | str) -> None:
        real_symlink(link_target, link_path)  # Kinocut's link is made at the private staging name, and
        staged = Path(link_path)
        if staged.parent == bay and staged.name.startswith(".kinocut-link."):
            fired.append(staged)  # the substitution lands on the name Kinocut really drew
            staged.unlink()
            staged.write_text("someone else's file", encoding="utf-8")  # a stranger's file now stands there

    with (
        patch("os.symlink", someone_takes_the_staged_name),
        pytest.raises(MCPVideoError) as refused,
    ):
        link_media(bay, str(clip))

    assert fired, "the hook stood where Kinocut really draws its staging name"
    assert refused.value.code == "staged_link_mismatch", "the refusal is the typed staged-link mismatch"
    assert fired[0].read_text(encoding="utf-8") == "someone else's file", "the substituted file still stands"
    assert not os.path.lexists(link), "nothing of Kinocut's was published"
    assert not owns_symlink(str(fired[0])), "the ledger never made the substituted file Kinocut's"


def test_a_link_with_another_target_substituted_at_the_staged_name_survives_the_typed_refusal(
    tmp_path: Path,
) -> None:
    """A link pointing somewhere else, put over the private staging name, is never removed either."""
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"clip")
    bay = tmp_path / "bay"
    bay.mkdir()
    link = bay / "media.mp4"
    real_symlink = os.symlink
    fired: list[Path] = []

    def someone_takes_the_staged_name(link_target: str, link_path: Path | str) -> None:
        real_symlink(link_target, link_path)  # Kinocut's link is made at the private staging name, and
        staged = Path(link_path)
        if staged.parent == bay and staged.name.startswith(".kinocut-link."):
            fired.append(staged)  # the substitution lands on the name Kinocut really drew
            staged.unlink()
            real_symlink("other", staged)  # a stranger's link, pointing elsewhere, now stands there

    with (
        patch("os.symlink", someone_takes_the_staged_name),
        pytest.raises(MCPVideoError) as refused,
    ):
        link_media(bay, str(clip))

    assert fired, "the hook stood where Kinocut really draws its staging name"
    assert refused.value.code == "staged_link_mismatch", "the refusal is the typed staged-link mismatch"
    assert os.readlink(fired[0]) == "other", "the substituted link still stands, pointing where its maker aimed"
    assert not os.path.lexists(link), "nothing of Kinocut's was published"
    assert not owns_symlink(str(fired[0])), "the ledger never made the substituted link Kinocut's"


def test_a_replacement_taking_the_name_before_the_recording_is_refused_and_nothing_is_receipted(
    tmp_path: Path,
) -> None:
    """A swap between the move onto the public name and the receipt refuses as typed.

    By the time the receipt runs, the link Kinocut moved there is gone and a stranger's link
    stands in its place, so the receipt refuses: nothing is written to the ledger, and no cleanup
    of this call touches the name again — what stands there is somebody else's.
    """
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"clip")
    bay = tmp_path / "bay"
    bay.mkdir()
    link = bay / "media.mp4"
    replacement = tmp_path / "someone-elses-link"
    replacement.symlink_to("other")  # the replacement exists beside, under its own name, before any of this
    real_record = _ledger.record_symlink_identity
    fired: list[str] = []

    def a_replacement_slips_in_before_the_recording(path: str, current: os.stat_result) -> None:
        fired.append(path)  # the link Kinocut moved here is gone by the time the receipt runs
        os.unlink(path)
        os.replace(replacement, path)
        real_record(path, current)  # the receipt judges the name against the stat in hand

    with (
        patch("kinocut.review_open.record_symlink_identity", a_replacement_slips_in_before_the_recording),
        pytest.raises(MCPVideoError) as refused,
    ):
        link_media(bay, str(clip))

    assert fired, "the hook stood where Kinocut really records its receipt"
    assert refused.value.code == "staged_link_mismatch", "the refusal is the typed staged-link mismatch"
    assert "replaced before its receipt was written" in str(refused.value), "and says the name is taken, not free"
    assert os.readlink(link) == "other", "the replacement still stands at the public name"
    assert not owns_symlink(str(link)), "nothing was receipted for it"
    assert [p.name for p in bay.iterdir()] == ["media.mp4"], "no staging lingers"
    clear_media(bay)
    assert link.is_symlink() and os.readlink(link) == "other", "the clearing never takes an unreceipted link down"


def test_a_substitution_at_the_staged_name_before_the_move_publishes_nothing(tmp_path: Path) -> None:
    """A stranger's link put over the private staging name after the inspection is never moved.

    The inspection had taken the link's identity; before the move the name holds a link
    pointing somewhere else. The staged name is read once more right before the move: the call
    refuses as typed, the public name stays free, and the stranger's link stays where it was
    put. Without that read the move carried the stranger's link onto the public name, and the
    refusal then came from the receipt, one move too late.
    """
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"clip")
    bay = tmp_path / "bay"
    bay.mkdir()
    link = bay / "media.mp4"
    real_same = _ledger._is_the_same_object
    fired: list[str] = []

    def a_replacement_takes_the_staged_name_after_the_inspection(one: os.stat_result, other: os.stat_result) -> bool:
        same = real_same(one, other)
        if not fired:  # the inspection has just judged the link Kinocut made: its last step before the move
            staged = next(bay.glob(".kinocut-link.*.staging"))
            fired.append(staged.name)
            os.unlink(staged)
            os.symlink("other", staged)
        return same

    with (
        patch(
            "kinocut.publication._ledger._is_the_same_object", a_replacement_takes_the_staged_name_after_the_inspection
        ),
        pytest.raises(MCPVideoError) as refused,
    ):
        link_media(bay, str(clip))

    assert len(fired) == 1, "the hook stood where Kinocut really finishes inspecting the link"
    assert refused.value.code == "staged_link_mismatch"
    assert "nothing was published" in str(refused.value)
    staged = bay / fired[0]
    assert os.readlink(staged) == "other", "the stranger's link was left where it was put"
    assert not os.path.lexists(link), "nothing was moved onto the public name"
