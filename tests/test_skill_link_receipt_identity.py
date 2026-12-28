"""A skill link Kinocut makes is receipted by the identity taken when it was made, never by a second look."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from kinocut import omarchy_native as on
from kinocut.data_dirs import _resolve_override
from kinocut.errors import MCPVideoError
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
    away = home / "kinocut-link-moved-away"
    real_symlink = os.symlink

    def rival_takes_the_name(source_path: str | Path, link_path: str | Path) -> None:
        real_symlink(source_path, link_path)  # Kinocut's link is made,
        if Path(link_path) == target:
            os.rename(link_path, away)  # ... renamed aside but still Kinocut's, and
            os.replace(rival, link_path)  # a rival that existed beside all along takes the name

    monkeypatch.setattr(os, "symlink", rival_takes_the_name)
    with pytest.raises(MCPVideoError) as refused:
        on.link_skill(home, source)

    assert refused.value.code == "skill_link_taken", "the refusal is the typed one"
    assert os.readlink(target) == str(foreign), "the rival stands there"
    assert not owns_symlink(str(target)), "the ledger never made the rival Kinocut's"
    assert str(target) not in on.unlink_skill(home), "a later removal does not take the rival down"
    assert os.readlink(target) == str(foreign), "the unreceipted rival survives the removal"
    assert os.readlink(away) == str(source.resolve()), "Kinocut's own link, renamed aside, stays"
