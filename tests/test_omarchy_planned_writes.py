"""Every piece the install writes is created exclusively or replaced by identity, and the dry runs
tell the truth.

The race is planted at ``tempfile.mkstemp``, which every Kinocut writer calls right before it links
or renames its piece into place: the plant drops a foreign file at the target name while that name
is free, inside the window between the plan and the final link. On a writer that replaces, the
foreign file is overwritten and gone; on a writer that creates exclusively, the write refuses and
the foreign file is left standing. Every test runs against a pretend home, the way
``test_omarchy_ownership`` does; nothing reaches the real home directory.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from kinocut import film_chemistry_themes as fct, omarchy_native as on
from kinocut.cli.handlers_omarchy import handle_omarchy_action
from kinocut.data_dirs import _resolve_override
from kinocut.errors import MCPVideoError
from kinocut.omarchy_ownership import follow_was_path, identity, record_follow_was, write_planned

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


def _plant_during(monkeypatch: pytest.MonkeyPatch, names: set[str]) -> None:
    """Plant a foreign file at the watched names inside the write window.

    ``tempfile.mkstemp`` is the call every Kinocut writer makes immediately before it links or
    renames its piece into place, so the plant lands after the plan and before the write. The name
    is free at that moment, so the plant makes a fresh file under its own identity; it is never
    moved over an existing object.
    """
    original = tempfile.mkstemp

    def planting(*, suffix=None, prefix=None, dir=None, text=False):
        fd, tmp = original(suffix=suffix, prefix=prefix, dir=dir, text=text)
        if prefix and dir and prefix.startswith(".") and prefix.endswith("."):
            target = Path(dir) / prefix[1:-1]
            if prefix[1:-1] in names and not target.exists():
                target.write_text(FOREIGN, encoding="utf-8")
        return fd, tmp

    monkeypatch.setattr(tempfile, "mkstemp", planting)


def _refused(call, code: str, path: Path) -> None:
    """The typed refusal, with the foreign piece still standing and still foreign."""
    with pytest.raises(MCPVideoError) as refused:
        call()
    assert refused.value.code == code
    assert path.read_text(encoding="utf-8") == FOREIGN, "the piece of someone else's is left untouched"


# ---------------------------------------------------------------- a plant inside the write window


def test_a_launcher_entry_planted_inside_the_write_is_left_standing(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = on.launcher_paths(omarchy.home)["entry"]
    _plant_during(monkeypatch, {"kinocut-studio.desktop"})
    _refused(lambda: on.install_launcher(omarchy.home, omarchy.which), "entry_name_taken", entry)
    assert not on.launcher_paths(omarchy.home)["icon"].exists(), "nothing else was written after the refusal"


def test_a_launcher_icon_planted_inside_the_write_is_left_standing(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = on.launcher_paths(omarchy.home)
    on.install_launcher(omarchy.home, omarchy.which)  # Kinocut's own entry and icon are in place
    icon = paths["icon"]
    icon.unlink()  # the icon's name is free again; the entry is still Kinocut's
    _plant_during(monkeypatch, {"kinocut-studio.svg"})
    _refused(lambda: on.install_launcher(omarchy.home, omarchy.which), "icon_name_taken", icon)


def test_a_previous_theme_record_planted_inside_the_install_is_left_standing(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    fct.save_theme_config(system="silver-halide")  # only a switch to omarchy records what it replaced
    record = follow_was_path()
    _plant_during(monkeypatch, {"omarchy-follow-was.json"})
    _refused(lambda: on.install(omarchy.home, omarchy.which, env=omarchy.env), "follow_was_not_ours", record)


def test_a_live_theme_script_planted_inside_the_sync_is_left_standing(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    live = on.live_theme_path()
    _plant_during(monkeypatch, {"omarchy-live-theme.js"})
    _refused(lambda: handle_omarchy_action(_args(sync=True), as_json=False), "live_theme_name_taken", live)


def test_the_record_writer_itself_refuses_a_record_it_cannot_prove_is_its_own(omarchy: SimpleNamespace) -> None:
    record = follow_was_path()
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(FOREIGN, encoding="utf-8")
    with pytest.raises(MCPVideoError) as refused:
        record_follow_was("silver-halide")
    assert refused.value.code == "follow_was_not_ours"
    assert record.read_text(encoding="utf-8") == FOREIGN


# ---------------------------------------------------------------- the icon's proof is the exact attribute


@pytest.mark.parametrize(
    "root_tag",
    (
        '<svg xmlns:x="urn:mine" x:data-kinocut-installed="true"></svg>',
        "<svg aria-label='example data-kinocut-installed=\"true\"'></svg>",
    ),
    ids=["namespaced", "inside-another-attribute"],
)
def test_a_foreign_root_tag_is_never_kinocuts_icon(omarchy: SimpleNamespace, root_tag: str, capsys) -> None:
    icon = on.launcher_paths(omarchy.home)["icon"]
    icon.parent.mkdir(parents=True, exist_ok=True)
    icon.write_text(root_tag, encoding="utf-8")
    assert on.is_our_icon(icon, on.ICON_OWNED_PAIR) is False
    handle_omarchy_action(_args(remove=True, dry_run=True), as_json=False)
    assert "Would refuse: launcher icon" in capsys.readouterr().out, "the dry run names the icon as someone else's"
    with pytest.raises(MCPVideoError) as whole:
        handle_omarchy_action(_args(remove=True), as_json=False)
    assert whole.value.code == "remove_conflict"
    assert icon.read_text(encoding="utf-8") == root_tag, "the icon of someone else's is left standing"


# ---------------------------------------------------------------- --sync is held inside the home too


def test_sync_is_held_inside_the_default_data_directory_like_the_install(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setattr("kinocut.data_dirs._override", lambda: None)  # pretend no KINOCUT_DATA_DIR
    outside = omarchy.home.parent / "relocated-data"
    outside.mkdir()
    default = omarchy.home / ".mcp-video"
    default.symlink_to(outside)

    handle_omarchy_action(_args(sync=True, dry_run=True), as_json=False)
    text = capsys.readouterr().out
    assert "Would refuse: default data directory" in text, "the dry run prints the containment refusal"
    assert "Would write live theme" not in text
    assert list(outside.iterdir()) == [], "a dry run writes nothing through the link"

    with pytest.raises(MCPVideoError) as refused:
        handle_omarchy_action(_args(sync=True), as_json=False)
    assert refused.value.code == "path_escapes_home"
    assert list(outside.iterdir()) == [], "nothing was written through the default directory's link"

    default.unlink()
    inside = omarchy.home / "in-home-data"
    inside.mkdir()
    default.symlink_to(inside)  # a default directory that stays inside the home is a normal arrangement
    handle_omarchy_action(_args(sync=True), as_json=False)
    assert (inside / "omarchy-live-theme.js").is_file()


def test_a_theme_set_refuses_an_escaping_default_data_directory_before_it_persists_anything(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kinocut.cli.handlers_theme import handle_theme_command

    monkeypatch.setattr("kinocut.data_dirs._override", lambda: None)
    outside = omarchy.home.parent / "relocated-data"
    outside.mkdir()
    (omarchy.home / ".mcp-video").symlink_to(outside)
    with pytest.raises(MCPVideoError) as refused:
        handle_theme_command(_args(action="set", value="ecn2-bath"), use_json=True)
    assert refused.value.code == "path_escapes_home"
    assert not fct.theme_config_path().exists(), "the refusal is true: no configuration was saved"
    assert list(outside.iterdir()) == []


# ---------------------------------------------------------------- the dry runs tell the truth


def test_a_dry_sync_prints_the_refusal_the_real_sync_raises(omarchy: SimpleNamespace, capsys) -> None:
    live = on.live_theme_path()
    live.parent.mkdir(parents=True, exist_ok=True)
    live.write_text(FOREIGN, encoding="utf-8")
    handle_omarchy_action(_args(sync=True, dry_run=True), as_json=False)
    text = capsys.readouterr().out
    assert "Would refuse: live theme file" in text and "Would write live theme" not in text
    handle_omarchy_action(_args(sync=True, dry_run=True), as_json=True)
    payload = json.loads(capsys.readouterr().out)
    assert [c["code"] for c in payload["conflicts"]] == ["live_theme_name_taken"]
    with pytest.raises(MCPVideoError) as real:
        handle_omarchy_action(_args(sync=True), as_json=False)
    assert real.value.code == payload["conflicts"][0]["code"], "the dry run said what the real run raises"
    assert live.read_text(encoding="utf-8") == FOREIGN


def test_a_dry_install_refuses_a_missing_kino_like_the_real_run(omarchy: SimpleNamespace) -> None:
    no_kino = lambda name: None  # noqa: E731
    with pytest.raises(MCPVideoError) as dry:
        on.install(omarchy.home, no_kino, dry_run=True, env=omarchy.env)
    assert dry.value.code == "kino_not_on_path"
    with pytest.raises(MCPVideoError) as real:
        on.install(omarchy.home, no_kino, env=omarchy.env)
    assert real.value.code == dry.value.code, "the dry run refuses what the real run refuses"
    # Without a hook or a launcher nothing needs kino, so the dry run answers as usual.
    assert (
        on.install(omarchy.home, no_kino, hook=False, launcher=False, dry_run=True, env=omarchy.env)["conflicts"] == []
    )


def test_a_dry_install_names_the_live_theme_write_it_would_make(omarchy: SimpleNamespace, capsys) -> None:
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    assert dry["live"]["path"] == str(on.live_theme_path()), "the live theme write is named like every piece"
    assert dry["live"]["conflicts"] == []
    assert not on.live_theme_path().exists(), "the dry run still writes nothing"
    handle_omarchy_action(_args(install=True, dry_run=True), as_json=False)
    assert "Would write live theme -> " in capsys.readouterr().out
    on.install(omarchy.home, omarchy.which, env=omarchy.env)
    assert on.live_theme_path().is_file(), "the real install writes it, as the dry run said"


# ---------------------------------------------------------------- a swap right before the write


def _plant_kinocut_s_own_piece(omarchy: SimpleNamespace, piece: str) -> tuple[Path, str, int]:
    """Kinocut's own piece, planted by the real writer, with the body and mode its write carries."""
    if piece == "desktop entry":
        on.install_launcher(omarchy.home, omarchy.which)
        path = on.launcher_paths(omarchy.home)["entry"]
        assert on.is_ours(path, on.DESKTOP_OWNED_LINE), "the planted entry is Kinocut's by its whole owned line"
    elif piece == "launcher icon":
        on.install_launcher(omarchy.home, omarchy.which)
        path = on.launcher_paths(omarchy.home)["icon"]
        assert on.is_our_icon(path, on.ICON_OWNED_PAIR), "the planted icon is Kinocut's by its exact owned pair"
    elif piece == "previous-theme record":
        record_follow_was("silver-halide")
        path = follow_was_path()
        assert on.is_our_record(path), "the planted record is Kinocut's by its proof key"
    else:  # the live theme file
        handle_omarchy_action(_args(sync=True), as_json=False)
        path = on.live_theme_path()
        assert on.is_our_live_theme(path), "the planted live theme is Kinocut's by its wrapped call"
    return path, path.read_text(encoding="utf-8"), path.stat().st_mode & 0o777


@pytest.mark.parametrize(
    ("piece", "code"),
    (
        ("desktop entry", "entry_name_taken"),
        ("launcher icon", "icon_name_taken"),
        ("previous-theme record", "follow_was_not_ours"),
        ("live theme file", "live_theme_name_taken"),
    ),
)
def test_a_piece_swapped_in_before_the_write_is_refused_by_the_stale_planned_identity(
    omarchy: SimpleNamespace, piece: str, code: str
) -> None:
    """A piece of someone else's moved onto Kinocut's own name is never replaced by the planned write.

    Kinocut's piece stands at the name and the identity is taken the way ``write_planned`` plans
    with it; then a foreign file moves in under a fresh identity. The stale planned identity no
    longer matches what stands there, so the write refuses with *code* and the foreign file stays.
    """
    path, body, mode = _plant_kinocut_s_own_piece(omarchy, piece)
    planned = identity(path)
    rival = path.with_name(f"{path.name}.rival")
    rival.write_text(FOREIGN, encoding="utf-8")
    os.replace(rival, path)  # the foreign file moves in while the name still holds Kinocut's piece
    standing = identity(path)
    assert standing is not None and standing != planned, "the swap changed what stands at the name"
    with pytest.raises(MCPVideoError) as refused:
        write_planned(path, body, mode, planned, piece=piece, code=code)
    assert refused.value.code == code
    assert path.read_text(encoding="utf-8") == FOREIGN, "the swapped-in file is intact, never replaced"
    assert identity(path) == standing, "still the very object the swap put there"
