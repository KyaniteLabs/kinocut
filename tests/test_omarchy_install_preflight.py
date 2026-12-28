"""The install preflight refuses a missing skill before any piece is written, and the dry run
stops at its refusals.

An install whose package carries no skill used to promise a full install in the dry run while the
real run wrote the hook, the launcher entry and the icon and only then refused. The dry run also
named the pieces it would write after a refusal the real run would hit first. And a rival that
takes a later piece's name while the install runs is refused by a message that names the piece it
left unwritten: the hook of that same install already stands, so ``nothing was changed`` was false.
Every test runs against a pretend home, the way ``test_omarchy_planned_writes`` does; nothing
reaches the real home directory.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from kinocut import omarchy_native as on
from kinocut.cli.handlers_omarchy import handle_omarchy_action
from kinocut.data_dirs import _resolve_override
from kinocut.errors import MCPVideoError
from kinocut.omarchy_ownership import follow_was_path

FOREIGN = "a piece of someone else's\n"


@pytest.fixture()
def omarchy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """A pretend Omarchy machine: state directory, version file, ``kino`` on PATH, nothing on the real disk."""
    home = tmp_path / "home"
    state = home / ".local" / "state" / "omarchy" / "current"
    (state / "theme").mkdir(parents=True)
    (state / "theme.name").write_text("tokyo-night\n", encoding="utf-8")
    (state / "theme" / "colors.toml").write_text(
        'mode = "dark"\naccent = "#7aa2f7"\nbackground = "#1a1b26"\n', encoding="utf-8"
    )
    root = tmp_path / "omarchy-root"
    root.mkdir()
    (root / "version").write_text("3.0.0\n", encoding="utf-8")
    data = home / "data"
    data.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    kino = bin_dir / "kino"
    kino.write_text("#!/bin/sh\n", encoding="utf-8")
    kino.chmod(0o755)
    (bin_dir / "omarchy").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (bin_dir / "omarchy").chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("KINOCUT_DATA_DIR", str(data))
    monkeypatch.setenv("KINOCUT_OMARCHY_DIR", str(state))
    monkeypatch.setenv("OMARCHY_PATH", str(root))
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    for key in ("KINOCUT_NOTIFY", "DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(key, raising=False)
    _resolve_override.cache_clear()
    found = {"kino": str(kino), "omarchy": str(bin_dir / "omarchy")}
    return SimpleNamespace(
        home=home, state=state, root=root, data=data, kino=kino, which=found.get, env=dict(os.environ)
    )


def _args(**kw: object) -> SimpleNamespace:
    base = dict.fromkeys(
        (
            "value",
            "system",
            "mode",
            "solid",
            "presence",
            "halation",
            "install",
            "remove",
            "sync",
            "dry_run",
            "no_hook",
            "no_launcher",
            "no_skill",
            "no_follow",
            "quiet",
        )
    )
    return SimpleNamespace(**{**base, "command": "theme", "action": "omarchy", "json": False, **kw})  # type: ignore[arg-type]


def _no_skill(monkeypatch: pytest.MonkeyPatch) -> None:
    """The one environment fact: this Kinocut package carries no skill to link."""
    monkeypatch.setattr(on, "skill_source", lambda: None)


def _pieces(home: Path) -> dict[str, bool]:
    """Whether any install piece stands: the hook, the launcher entry, its icon, the live theme file."""
    paths = on.launcher_paths(home)
    return {
        "hook": on.hook_path(home).exists(),
        "entry": paths["entry"].exists(),
        "icon": paths["icon"].exists(),
        "live": on.live_theme_path().exists(),
    }


# ---------------------------------------------------------------- a package that carries no skill


def test_a_dry_install_refuses_a_missing_skill_like_the_real_run(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_skill(monkeypatch)
    with pytest.raises(MCPVideoError) as dry:
        on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    assert dry.value.code == "skill_missing"
    assert dry.value.error_type == "processing_error"
    assert _pieces(omarchy.home) == dict.fromkeys(("hook", "entry", "icon", "live"), False), (
        "the dry run promises nothing it could not finish"
    )


def test_a_real_install_refuses_a_missing_skill_before_any_piece_is_written(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_skill(monkeypatch)
    with pytest.raises(MCPVideoError) as real:
        on.install(omarchy.home, omarchy.which, env=omarchy.env)
    assert real.value.code == "skill_missing" and real.value.error_type == "processing_error"
    assert _pieces(omarchy.home) == dict.fromkeys(("hook", "entry", "icon", "live"), False), (
        "the refusal lands before the hook, the launcher or its icon are written"
    )
    with pytest.raises(MCPVideoError) as from_link:
        on.link_skill(omarchy.home)
    assert (real.value.code, str(real.value), real.value.error_type) == (
        from_link.value.code,
        str(from_link.value),
        from_link.value.error_type,
    ), "the install refuses with the very words link_skill uses"


# ---------------------------------------------------------------- the dry run stops at its refusals


def test_a_dry_install_prints_only_the_refusals_it_would_hit(omarchy: SimpleNamespace, capsys) -> None:
    hook = on.hook_path(omarchy.home)
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(FOREIGN, encoding="utf-8")

    handle_omarchy_action(_args(install=True, dry_run=True), as_json=False)
    text = capsys.readouterr().out
    assert "Would refuse: theme hook" in text
    assert "Would write" not in text, "the real run would write nothing past the refusal"
    assert "Would switch" not in text

    handle_omarchy_action(_args(install=True, dry_run=True), as_json=True)
    payload = json.loads(capsys.readouterr().out)
    assert payload["dry_run"] is True and [c["piece"] for c in payload["conflicts"]] == ["theme hook"]
    assert payload["hook"] == str(hook), "the JSON still carries the plan beside the conflicts"

    with pytest.raises(MCPVideoError) as real:
        handle_omarchy_action(_args(install=True), as_json=False)
    assert real.value.code == "install_conflict"
    assert [c["piece"] for c in (real.value.details or [])] == [c["piece"] for c in payload["conflicts"]], (
        "the dry run said what the real run raises"
    )
    assert _pieces(omarchy.home) == {"hook": True, "entry": False, "icon": False, "live": False}, (
        "the real run wrote nothing and the foreign hook is left standing"
    )


def test_the_dry_runs_launcher_line_names_the_icon_too(omarchy: SimpleNamespace, capsys) -> None:
    entry = on.launcher_paths(omarchy.home)["entry"]
    handle_omarchy_action(_args(install=True, dry_run=True), as_json=False)
    text = capsys.readouterr().out
    assert f"Would write launcher entry -> {entry} and its icon" in text, "the dry run says what the run writes"


# ---------------------------------------------------------------- the live theme refusal tells the truth


def test_the_live_theme_refusal_says_the_file_was_not_written(omarchy: SimpleNamespace) -> None:
    live = on.live_theme_path()
    live.parent.mkdir(parents=True, exist_ok=True)
    live.write_text(FOREIGN, encoding="utf-8")
    with pytest.raises(MCPVideoError) as taken:
        on.write_live_theme()
    assert taken.value.code == "live_theme_name_taken"
    assert "nothing was changed" not in str(taken.value), "inside an install the other pieces may already stand"
    assert "not written" in str(taken.value), "the message claims exactly what is always true"
    assert live.read_text(encoding="utf-8") == FOREIGN

    contained = on.live_theme_write_refusal(
        [{"piece": "default data directory", "path": str(omarchy.data), "code": "path_escapes_home", "reason": "x"}]
    )
    assert "nothing was changed" not in str(contained) and "not written" in str(contained)


# ---------------------------------------------------------------- a refusal that names the piece it left unwritten


def _plant_rival(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(FOREIGN, encoding="utf-8")


@pytest.mark.parametrize(
    ("seam", "rival", "piece"),
    [
        pytest.param("install_hook", lambda home: on.launcher_paths(home)["icon"], "launcher icon", id="launcher icon"),
        pytest.param(
            "install_launcher", lambda home: follow_was_path(), "previous-theme record", id="previous-theme record"
        ),
    ],
)
def test_a_rival_that_appears_mid_install_never_claims_nothing_was_changed(
    omarchy: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    seam: str,
    rival: Callable[[Path], Path],
    piece: str,
) -> None:
    """A rival that takes a later piece's name during the install is refused by a message that is true.

    The hook of this very install already stands by then, so ``nothing was changed`` was false;
    the refusal names the piece it left unwritten and says nothing about the rest.
    """
    real = getattr(on, seam)

    def rival_appears(*args: object, **kwargs: object) -> object:
        written = real(*args, **kwargs)
        _plant_rival(rival(omarchy.home))
        return written

    monkeypatch.setattr(on, seam, rival_appears)
    with pytest.raises(MCPVideoError) as refused:
        on.install(omarchy.home, omarchy.which, env=omarchy.env)
    assert "nothing was changed" not in str(refused.value), "inside an install the earlier pieces may already stand"
    assert piece in str(refused.value) and "not written" in str(refused.value), (
        "the refusal names exactly the piece it left unwritten"
    )
    assert on.hook_path(omarchy.home).exists(), "the hook of this very install stands"
    assert rival(omarchy.home).read_text(encoding="utf-8") == FOREIGN, "the rival is left untouched"


# ---------------------------------------------------------------- a clean install still succeeds


def test_a_clean_dry_run_and_a_clean_real_run_still_succeed(omarchy: SimpleNamespace) -> None:
    """No rival, no refusal: the dry run writes nothing and the real run writes every piece."""
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    assert dry["conflicts"] == [] and dry["live"]["conflicts"] == []
    assert _pieces(omarchy.home) == dict.fromkeys(("hook", "entry", "icon", "live"), False), "the dry run wrote nothing"

    done = on.install(omarchy.home, omarchy.which, env=omarchy.env)
    assert _pieces(omarchy.home) == {"hook": True, "entry": True, "icon": True, "live": True}
    assert done["skill"]["linked"], "the packaged skill is linked"
    assert done["live"]["path"] == dry["live"]["path"] == str(on.live_theme_path())
