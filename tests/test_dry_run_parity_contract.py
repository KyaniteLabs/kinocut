"""Parametric dry-run vs real-run parity contract for Omarchy and theme commands.

Audits 4 through 9 repeatedly caught commands whose ``--dry-run`` promised a clean write
(or mutated disk) while the real run refused or crashed with an unrelated/raw error:
- ``--sync --dry-run`` writing files or ignoring escaping/unusable data directories
- ``theme set|mode|solid --dry-run`` saving ``theme.json`` or missing unusable directories
- ``--install --dry-run`` missing ``skill_missing``, dangling dirs, or previewing wrong live entry
- ``--remove --dry-run`` printing ``Would remove`` after ``Would refuse``

Instead of one-off tests per bug, this module checks the cross-product of commands and
hostile filesystem states against three universal invariants:
1. A dry run writes and mutates ZERO files anywhere under the home directory.
2. Whenever the real run refuses with an ``MCPVideoError``, the dry run either raises
   the same error code or names that exact code in its conflicts — and never prints
   ``Would write`` / ``Would set`` / ``Would remove``.
3. When the real run fails due to an unusable filesystem state, it fails with a typed
   ``MCPVideoError`` (never a raw ``FileExistsError`` or ``NotADirectoryError``).
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from kinocut import omarchy_native as on
from kinocut.cli.handlers_omarchy import handle_omarchy_action
from kinocut.cli.handlers_theme import handle_theme_command
from kinocut.data_dirs import _resolve_override
from kinocut.errors import MCPVideoError

FOREIGN = "foreign-user-content\n"


def _tree_snapshot(root: Path) -> dict[str, str]:
    """Hash every path (files, dirs, symlinks) under ``root`` to prove dry-run immutability."""
    snap: dict[str, str] = {}
    for entry in sorted(root.rglob("*")):
        rel = entry.relative_to(root).as_posix()
        if entry.is_symlink():
            snap[rel] = f"symlink:{os.readlink(entry)}"
        elif entry.is_dir():
            snap[rel] = "dir"
        elif entry.is_file():
            digest = hashlib.sha256(entry.read_bytes()).hexdigest()
            snap[rel] = f"file:{digest}"
    return snap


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


@pytest.fixture()
def env_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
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
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    kino = bin_dir / "kino"
    kino.write_text("#!/bin/sh\n", encoding="utf-8")
    kino.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("KINOCUT_DATA_DIR", raising=False)
    monkeypatch.setenv("KINOCUT_OMARCHY_DIR", str(state))
    monkeypatch.setenv("OMARCHY_PATH", str(root))
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    for key in ("KINOCUT_NOTIFY", "DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(key, raising=False)
    _resolve_override.cache_clear()
    return SimpleNamespace(home=home, tmp=tmp_path, which={"kino": str(kino)}.get)


def _setup_hostile_state(env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, state_name: str) -> None:
    if state_name == "default-data-dir-is-file":
        (env.home / ".mcp-video").write_text(FOREIGN, encoding="utf-8")
    elif state_name == "default-data-dir-is-dangling-link":
        (env.home / ".mcp-video").symlink_to(env.home / "missing-target-dir")
    elif state_name == "default-data-dir-escapes-home":
        outside = env.tmp / "outside-home"
        outside.mkdir()
        (env.home / ".mcp-video").symlink_to(outside)
    elif state_name == "override-data-dir-is-file":
        blocker = env.home / "override-blocker"
        blocker.write_text(FOREIGN, encoding="utf-8")
        monkeypatch.setenv("KINOCUT_DATA_DIR", str(blocker))
        _resolve_override.cache_clear()
    elif state_name == "override-parent-is-file":
        blocker = env.home / "override-parent"
        blocker.write_text(FOREIGN, encoding="utf-8")
        monkeypatch.setenv("KINOCUT_DATA_DIR", str(blocker / "nested"))
        _resolve_override.cache_clear()
    elif state_name == "live-theme-is-foreign":
        data_dir = env.home / ".mcp-video"
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / on.LIVE_THEME_FILENAME).write_text(FOREIGN, encoding="utf-8")
    else:
        raise ValueError(state_name)


@pytest.mark.parametrize(
    "hostile_state",
    [
        "default-data-dir-is-file",
        "default-data-dir-is-dangling-link",
        "default-data-dir-escapes-home",
        "override-data-dir-is-file",
        "override-parent-is-file",
        "live-theme-is-foreign",
    ],
)
@pytest.mark.parametrize(
    "command_kind",
    ["sync", "theme-set-omarchy", "theme-mode-light", "theme-solid-on"],
)
def test_dry_run_agrees_with_real_run_and_never_mutates_disk(
    env_home: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    hostile_state: str,
    command_kind: str,
) -> None:
    """Every hostile data-dir state must produce dry-run/real-run agreement with zero raw OS crashes."""
    # `theme-mode-light` and `theme-solid-on` write theme.json only (not live-theme.js)
    # when not following Omarchy, so a foreign live-theme.js does not block them.
    if hostile_state == "live-theme-is-foreign" and command_kind in ("theme-mode-light", "theme-solid-on"):
        return

    _setup_hostile_state(env_home, monkeypatch, hostile_state)
    before = _tree_snapshot(env_home.home)

    def invoke(*, dry_run: bool) -> None:
        if command_kind == "sync":
            handle_omarchy_action(_args(sync=True, dry_run=dry_run), as_json=False)
        elif command_kind == "theme-set-omarchy":
            handle_theme_command(_args(action="set", value="omarchy", dry_run=dry_run), use_json=False)
        elif command_kind == "theme-mode-light":
            handle_theme_command(_args(action="mode", value="light", dry_run=dry_run), use_json=False)
        elif command_kind == "theme-solid-on":
            handle_theme_command(_args(action="solid", value="on", dry_run=dry_run), use_json=False)

    # 1. Dry run must never mutate anything on disk.
    dry_error: MCPVideoError | None = None
    try:
        invoke(dry_run=True)
    except MCPVideoError as exc:
        dry_error = exc
    dry_out = capsys.readouterr().out
    assert _tree_snapshot(env_home.home) == before, f"dry run mutated filesystem under {hostile_state}/{command_kind}"

    # 2. Real run must raise a typed MCPVideoError (never raw FileExistsError / NotADirectoryError).
    with pytest.raises(MCPVideoError) as real_exc:
        invoke(dry_run=False)
    real_code = real_exc.value.code
    assert real_code != "live_theme_name_taken" or hostile_state == "live-theme-is-foreign", (
        f"unusable directory {hostile_state} misreported as race conflict {real_code}"
    )

    # 3. Dry run must have either raised the same refusal or printed `Would refuse:` and NEVER promised a write.
    if dry_error is not None:
        assert dry_error.code == real_code
    else:
        assert "Would refuse:" in dry_out, (
            f"dry run promised success ({dry_out!r}) where real run refused with {real_code!r}"
        )
        for misleading in ("Would write", "Would set", "Would remove"):
            assert misleading not in dry_out, f"dry run printed {misleading!r} alongside refusal ({dry_out!r})"
