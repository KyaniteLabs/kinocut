"""The install preflight refuses a missing skill before any piece is written, and the dry run
stops at its refusals.

An install whose package carries no skill used to promise a full install in the dry run while the
real run wrote the hook, the launcher entry and the icon and only then refused. The dry run also
named the pieces it would write after a refusal the real run would hit first. Every test runs
against a pretend home, the way ``test_omarchy_planned_writes`` does; nothing reaches the real home
directory.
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


# ---------------------------------------------------------------- one skill folder under two spellings


def _alias_agents_skills_under_claude(home: Path) -> None:
    """The common dotfiles layout: one skills folder, spelled twice."""
    alias = home / ".claude" / "skills"
    alias.parent.mkdir()
    alias.symlink_to(home / ".agents" / "skills", target_is_directory=True)


def test_the_dry_run_lists_a_symlinked_alias_under_one_spelling(omarchy: SimpleNamespace) -> None:
    _alias_agents_skills_under_claude(omarchy.home)
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    planned = [*(dry["skill"] or {}).get("linked", []), *(dry["skill"] or {}).get("kept", [])]
    first = str(omarchy.home / ".agents" / "skills" / on.SKILL_NAME)
    assert planned.count(first) == 1 and not any(".claude" in path for path in planned), (
        "the alias resolves to the same folder, so the plan names it once, under the first spelling"
    )


def test_a_fresh_install_and_a_reinstall_stand_when_the_alias_symlinks_the_first_folder(
    omarchy: SimpleNamespace,
) -> None:
    _alias_agents_skills_under_claude(omarchy.home)
    for _ in ("fresh install", "reinstall"):  # the reinstall refused Kinocut's own link as someone else's
        on.install(omarchy.home, omarchy.which, env=omarchy.env)
    link = omarchy.home / ".agents" / "skills" / on.SKILL_NAME
    assert link.is_symlink() and link.resolve() == on.skill_source().resolve()
    assert (omarchy.home / ".claude" / "skills" / on.SKILL_NAME).resolve() == on.skill_source().resolve(), (
        "the alias reads the very same link, spelled once in the plan"
    )
    assert on.hook_path(omarchy.home).exists() and on.launcher_paths(omarchy.home)["entry"].exists(), (
        "the install through the alias wrote the hook and the launcher"
    )


# ---------------------------------------------------------------- a dangling directory alias


def _dangling_skills_alias(home: Path) -> Path:
    """The broken dotfiles layout: a skills folder that is a link whose target is gone."""
    alias = home / ".claude" / "skills"
    alias.parent.mkdir(exist_ok=True)
    alias.symlink_to(home / "vanished" / "skills", target_is_directory=True)
    return alias


def test_a_dangling_skills_alias_is_reported_by_the_dry_run_and_refused_before_anything_is_written(
    omarchy: SimpleNamespace,
) -> None:
    alias = _dangling_skills_alias(omarchy.home)
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    assert [(c["piece"], c["code"], c["path"]) for c in dry["conflicts"]] == [
        ("skill directory", "unusable_directory", str(alias))
    ], "the dry run names the dangling alias instead of promising the install"
    assert _pieces(omarchy.home) == dict.fromkeys(("hook", "entry", "icon", "live"), False), "a dry run writes nothing"

    with pytest.raises(MCPVideoError) as real:
        on.install(omarchy.home, omarchy.which, env=omarchy.env)
    assert real.value.code == "install_conflict"
    assert [c["code"] for c in real.value.details or []] == ["unusable_directory"]
    assert _pieces(omarchy.home) == dict.fromkeys(("hook", "entry", "icon", "live"), False), (
        "the refusal lands before the hook, the launcher or its icon are written"
    )
    assert not any((d / on.SKILL_NAME).is_symlink() for d in on.skill_directories(omarchy.home)), (
        "no skill link was made either"
    )


def test_a_chain_member_that_is_not_a_directory_refuses_the_install_before_anything_is_written(
    omarchy: SimpleNamespace,
) -> None:
    (omarchy.home / ".config").write_text(FOREIGN, encoding="utf-8")  # the hook's directory chain dies here
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    assert [(c["piece"], c["code"]) for c in dry["conflicts"]] == [("theme hook", "unusable_directory")]
    with pytest.raises(MCPVideoError) as real:
        on.install(omarchy.home, omarchy.which, env=omarchy.env)
    assert real.value.code == "install_conflict"
    assert not on.hook_path(omarchy.home).exists() and not on.launcher_paths(omarchy.home)["entry"].exists(), (
        "nothing was written through the chain that cannot carry it"
    )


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
    """A rival that takes a later piece's name during the install is refused by a message that is true."""
    real = getattr(on, seam)

    def rival_appears(*args: object, **kwargs: object) -> object:
        written = real(*args, **kwargs)
        _plant_rival(rival(omarchy.home))
        return written

    monkeypatch.setattr(on, seam, rival_appears)
    with pytest.raises(MCPVideoError) as refused:
        on.install(omarchy.home, omarchy.which, env=omarchy.env)
    assert "nothing was changed" not in str(refused.value)
    assert piece in str(refused.value) and "not written" in str(refused.value)
    assert on.hook_path(omarchy.home).exists()
    assert rival(omarchy.home).read_text(encoding="utf-8") == FOREIGN


def test_a_clean_dry_run_and_a_clean_real_run_still_succeed(omarchy: SimpleNamespace) -> None:
    """No rival, no refusal: the dry run writes nothing and the real run writes every piece."""
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    assert dry["conflicts"] == [] and dry["live"]["conflicts"] == []
    assert _pieces(omarchy.home) == dict.fromkeys(("hook", "entry", "icon", "live"), False)

    done = on.install(omarchy.home, omarchy.which, env=omarchy.env)
    assert _pieces(omarchy.home) == {"hook": True, "entry": True, "icon": True, "live": True}
    assert done["skill"]["linked"]
    assert done["live"]["path"] == dry["live"]["path"] == str(on.live_theme_path())


def test_install_omarchy_script_handles_missing_install_flag_without_sigpipe(tmp_path: Path) -> None:
    import subprocess

    script = Path(__file__).resolve().parents[1] / "packaging" / "omarchy" / "install-omarchy.sh"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    kino = bin_dir / "kino"
    # Print >128 KiB without `--install` so `grep -q` would trigger SIGPIPE under `set -o pipefail`.
    kino.write_text("#!/bin/sh\nyes 'help line without install flag' | head -n 5000\n", encoding="utf-8")
    kino.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path / "home")}
    (tmp_path / "home").mkdir()
    result = subprocess.run(["bash", str(script), "--dry-run"], env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 1
    assert "does not know 'kino theme omarchy --install'" in result.stderr
    assert "uv tool install --force" in result.stderr


def test_install_omarchy_script_prefers_kino_shebang_python_and_runs_dry_run(tmp_path: Path) -> None:
    import subprocess
    import sys

    script = Path(__file__).resolve().parents[1] / "packaging" / "omarchy" / "install-omarchy.sh"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    kino = bin_dir / "kino"
    kino.write_text(f"#!{sys.executable}\nprint('--install')\n", encoding="utf-8")
    kino.chmod(0o755)
    fake_ext_id = "abcdefghijklmnopabcdefghijklmnop"
    env = {**os.environ, "PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path / "home")}
    (tmp_path / "home").mkdir()
    result = subprocess.run(
        ["bash", str(script), "--dry-run", "--skip-theme", "--extension-id", fake_ext_id],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert f"[dry-run] {sys.executable} -m kinocut.native_messaging --install" in result.stdout
