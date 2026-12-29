"""A skill link Kinocut makes is receipted by the identity taken when it was made, never by a second look.

The link is created and inspected at a private staging name, then moved onto the skill's name
with the exclusive rename, so a rival to the same target that takes the public name can never
be the link the receipt covers. The rival windows are exercised by substitution by rename: the
rival is made under its own name while Kinocut's link still stands at the shared one, and moved
in with ``os.replace``.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from kinocut import omarchy_native as on
from kinocut.data_dirs import _resolve_override
from kinocut.errors import MCPVideoError
from kinocut.publication import _ledger
from kinocut.publication._ledger import owns_symlink


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A pretend home whose ledger lives under it: nothing is receipted on the real disk."""
    home = tmp_path / "home"
    data = home / "data"
    data.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("KINOCUT_DATA_DIR", str(data))
    _resolve_override.cache_clear()
    return home


def a_skill_source(home: Path) -> Path:
    """A packaged-skill stand-in under the pretend home, the way the tests pass an explicit source."""
    source = home / "kinocut-skill"
    source.mkdir(exist_ok=True)
    (source / "SKILL.md").write_text("# kinocut\n", encoding="utf-8")
    return source


def test_a_rival_taking_the_skill_link_s_name_before_the_receipt_is_never_receipted(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = home / "kinocut-skill"
    source.mkdir()
    (source / "SKILL.md").write_text("# kinocut\n", encoding="utf-8")
    foreign = home / "mine" / "someone-elses-skill"
    foreign.mkdir(parents=True)
    target = home / on.SKILL_DIRECTORIES[0] / on.SKILL_NAME
    rival = home / "rival-link"
    rival.symlink_to(foreign)  # the rival exists beside, under its own name, before any of this
    real_rename = _ledger.rename_into_place

    def rival_takes_the_name(directory: Path, staged: str, final: str) -> None:
        if os.fspath(Path(directory) / final) == str(target):
            os.replace(rival, target)  # a rival that existed beside all along takes the name,
        real_rename(directory, staged, final)  # ... and the exclusive move still refuses it

    monkeypatch.setattr(_ledger, "rename_into_place", rival_takes_the_name)
    with pytest.raises(MCPVideoError) as refused:
        on.link_skill(home, source)

    assert refused.value.code == "skill_link_taken", "the refusal is the typed one"
    assert os.readlink(target) == str(foreign), "the rival stands there"
    assert not owns_symlink(str(target)), "the ledger never made the rival Kinocut's"
    assert str(target) not in on.unlink_skill(home), "a later removal does not take the rival down"
    assert os.readlink(target) == str(foreign), "the unreceipted rival survives the removal"
    assert [p.name for p in target.parent.iterdir() if p.name.startswith(".")] == [], (
        "the staged link Kinocut did not publish is cleaned away"
    )


def test_a_same_target_rival_taking_the_name_before_the_receipt_is_never_receipted(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rival replaces the link between the create and the receipt: it is never receipted.

    On a runtime that receipts by the ``lstat`` taken at the public name right after
    ``os.symlink``, this same-target rival reads back as the link Kinocut made, passes the
    check, is receipted in the rival's place — and the next removal deletes it.
    """
    source = a_skill_source(home)
    target = home / on.SKILL_DIRECTORIES[0] / on.SKILL_NAME
    rival = home / "same-target-rival"
    rival.symlink_to(source.resolve())  # the same target, beside, under its own name, before any of this
    away = home / "kinocut-link-aside"
    real_symlink = os.symlink

    def rival_replaces_the_link(link_target: str, link_path: str) -> None:
        real_symlink(link_target, link_path)  # Kinocut's link is made at the public name,
        if Path(link_path) == target:
            os.rename(link_path, away)  # ... renamed aside but still Kinocut's, and
            os.replace(rival, link_path)  # the same-target rival that existed beside takes the name

    monkeypatch.setattr(os, "symlink", rival_replaces_the_link)
    on.link_skill(home, source)  # the staged name is not the skill's name, so the rival never gets in

    assert os.readlink(target) == str(source.resolve()) and owns_symlink(str(target)), (
        "what stands there is Kinocut's receipted link"
    )
    assert rival.is_symlink(), "the rival beside is never consumed into Kinocut's receipt"
    on.unlink_skill(home)
    assert rival.is_symlink() and os.readlink(rival) == str(source.resolve()), "the rival survives the removal"


def test_a_same_target_rival_taking_the_name_between_the_receipt_and_the_publish_is_refused(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rival takes the name the moment Kinocut has inspected its own link, before the move."""
    source = a_skill_source(home)
    target = home / on.SKILL_DIRECTORIES[0] / on.SKILL_NAME
    rival = home / "same-target-rival"
    rival.symlink_to(source.resolve())  # the same target, beside, under its own name, before any of this
    away = home / "kinocut-link-aside"
    real_readlink = os.readlink

    def rival_takes_the_name(path: object, *args: object, **kwargs: object) -> str:
        result = real_readlink(path, *args, **kwargs)  # Kinocut's own link is what it read back
        inspection = sys._getframe(1).f_code.co_name in ("link_skill", "stage_and_publish_symlink")
        if inspection and Path(path).parent == target.parent:  # this directory's readback only
            if target.is_symlink():  # the runtime that inspected at the public name:
                os.rename(target, away)  # Kinocut's link, renamed aside but still Kinocut's
            if not target.is_symlink():
                os.replace(rival, target)  # the same-target rival that existed beside takes the name
        return result

    monkeypatch.setattr(os, "readlink", rival_takes_the_name)
    with pytest.raises(MCPVideoError) as refused:
        on.link_skill(home, source)

    assert refused.value.code == "skill_link_taken", "the refusal is the typed one"
    assert os.readlink(target) == str(source.resolve()), "the rival stands there, untouched"
    assert not owns_symlink(str(target)), "the ledger never made the rival Kinocut's"
    assert [p.name for p in target.parent.iterdir()] == [on.SKILL_NAME], (
        "the staged link Kinocut did not publish is cleaned away"
    )
    assert str(target) not in on.unlink_skill(home), "a later removal does not take the rival down"
    assert os.readlink(target) == str(source.resolve()), "the unreceipted rival survives the removal"


def test_a_skill_link_kinocut_makes_is_receipted_and_owned(home: Path) -> None:
    source = a_skill_source(home)
    target = home / on.SKILL_DIRECTORIES[0] / on.SKILL_NAME

    on.link_skill(home, source)

    assert os.readlink(target) == str(source.resolve()), "the link reads back as the packaged skill"
    assert owns_symlink(str(target)), "the link Kinocut made is receipted"
    assert [p.name for p in target.parent.iterdir() if p.name.startswith(".")] == [], "no staging lingers"
    assert str(target) in on.unlink_skill(home), "the removal takes Kinocut's own receipted link down"
    assert not target.is_symlink()


def test_kinocut_s_own_skill_link_is_replaced_by_the_next_link(home: Path) -> None:
    source = a_skill_source(home)
    target = home / on.SKILL_DIRECTORIES[0] / on.SKILL_NAME

    linked = on.link_skill(home, source)["linked"]
    replaced = on.link_skill(home, source)["linked"]

    assert replaced == linked, "installing again moves the same links, adds none"
    assert all(owns_symlink(path) for path in replaced), "every link Kinocut made is receipted by its own identity"
    assert [p.name for p in target.parent.iterdir() if p.name.startswith(".")] == [], "no staging lingers"
    assert sorted(on.unlink_skill(home)) == sorted(replaced), "the removal takes every receipted link down"
    assert on.unlink_skill(home) == []


@pytest.mark.skipif(
    os.name == "nt",
    reason="Windows realpath resolves no symlinked parent, so the extra ledger name forms collapse onto today's there",
)
def test_a_skill_link_made_through_a_symlinked_skills_directory_is_ours_by_the_real_spelling(home: Path) -> None:
    """A skills directory symlinked into shape gives one link two names: the receipt answers to both."""
    source = a_skill_source(home)
    real_skills = home / "skills-real"
    real_skills.mkdir(parents=True)
    skills = home / on.SKILL_DIRECTORIES[0]  # ~/.agents/skills, reached through a symlink under the home
    skills.parent.mkdir(parents=True)
    skills.symlink_to(real_skills)

    on.link_skill(home, source)

    assert os.readlink(real_skills / on.SKILL_NAME) == str(source.resolve()), "the link stands in the real directory"
    assert owns_symlink(str(real_skills / on.SKILL_NAME)), "the receipt is found under the real spelling too"
    assert on.is_our_link(real_skills / on.SKILL_NAME, None), (
        "judged Kinocut's by the receipt alone: a skills directory reached by another spelling is not a stranger's link"
    )


def test_a_staging_draw_that_lands_on_a_held_name_refuses_and_its_occupant_survives(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The draw of the staging name failing removes nothing: that name was never Kinocut's."""
    source = a_skill_source(home)
    directory = home / on.SKILL_DIRECTORIES[0]
    directory.mkdir(parents=True)
    target = directory / on.SKILL_NAME
    occupant = directory / ".kinocut-link.0123456789abcdef.staging"
    occupant.write_bytes(b"mine")  # whoever holds the drawn staging name held it before this call
    monkeypatch.setattr(_ledger.secrets, "token_hex", lambda size: "0123456789abcdef")

    with pytest.raises(MCPVideoError) as refused:
        on.link_skill(home, source)

    assert refused.value.code == "skill_link_taken", "the caller hears the typed refusal, not a bare FileExistsError"
    assert occupant.read_bytes() == b"mine", "the occupant of the staging name is not Kinocut's to delete"
    assert not os.path.lexists(target), "the skill's name is untouched"


def test_a_file_substituted_at_the_staged_name_survives_the_typed_refusal(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A regular file put over the private staging name is never removed and never published.

    The staged name is drawn, made, and only then inspected, so a substitution there before the
    read-back is caught before any identity is taken: the install refuses as typed and the
    stranger's file is left standing exactly where it was put.
    """
    source = a_skill_source(home)
    real_symlink = os.symlink
    fired: list[Path] = []

    def someone_takes_the_staged_name(link_target: str, link_path: Path | str) -> None:
        real_symlink(link_target, link_path)  # Kinocut's link is made at the private staging name, and
        staged = Path(link_path)
        if staged.name.startswith(".kinocut-link."):
            fired.append(staged)  # the substitution lands on the name Kinocut really drew
            staged.unlink()
            staged.write_bytes(b"someone else's file")  # a stranger's file now stands there

    monkeypatch.setattr(os, "symlink", someone_takes_the_staged_name)
    with pytest.raises(MCPVideoError) as refused:
        on.link_skill(home, source)

    assert fired, "the hook stood where Kinocut really draws its staging name"
    assert refused.value.code == "staged_link_mismatch", "the refusal is the typed staged-link mismatch"
    assert fired[0].read_bytes() == b"someone else's file", "the substituted file still stands"
    assert not owns_symlink(str(fired[0])), "the ledger never made the substituted file Kinocut's"


def test_a_replacement_taking_the_name_before_the_recording_is_refused_and_nothing_is_receipted(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A swap between the move onto the skill's name and the receipt refuses as typed.

    By the time the receipt runs, the link Kinocut moved there is gone and a stranger's link
    stands in its place, so the receipt refuses: nothing is written to the ledger, the install
    stops, and no cleanup of this call touches the name again — what stands there is somebody
    else's, and a later removal leaves it standing too.
    """
    source = a_skill_source(home)
    target = home / on.SKILL_DIRECTORIES[0] / on.SKILL_NAME
    replacement = home / "someone-elses-link"
    replacement.symlink_to("other")  # the replacement exists beside, under its own name, before any of this
    real_record = _ledger.record_symlink_identity
    fired: list[str] = []

    def a_replacement_slips_in_before_the_recording(path: str, current: os.stat_result) -> None:
        fired.append(path)  # the link Kinocut moved here is gone by the time the receipt runs
        os.unlink(path)
        os.replace(replacement, path)
        real_record(path, current)  # the receipt judges the name against the stat in hand

    monkeypatch.setattr(on, "record_symlink_identity", a_replacement_slips_in_before_the_recording)
    with pytest.raises(MCPVideoError) as refused:
        on.link_skill(home, source)

    assert fired, "the hook stood where Kinocut really records its receipt"
    assert refused.value.code == "staged_link_mismatch", "the refusal is the typed staged-link mismatch"
    assert os.readlink(target) == "other", "the replacement still stands at the skill's name"
    assert not owns_symlink(str(target)), "nothing was receipted for it"
    assert [p.name for p in target.parent.iterdir()] == [on.SKILL_NAME], "no staging lingers"
    assert str(target) not in on.unlink_skill(home), "a later removal does not take the replacement down"
    assert os.readlink(target) == "other", "the unreceipted replacement survives the removal"
