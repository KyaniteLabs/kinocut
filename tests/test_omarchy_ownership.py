"""Ownership and containment: Kinocut never replaces or removes a piece it did not create.

Every test runs against a pretend home and a fake PATH, the way ``test_omarchy_native`` does: a piece
of someone else's is refused by name, the dry run reports exactly the conflicts the real run refuses,
``--remove`` puts the theme back or says plainly what it leaves, and a bay carried out of Kinocut's
own review folder carries no local absolute path.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kinocut import film_chemistry_themes as fct, omarchy_native as on, review_open
from kinocut.cli.handlers_omarchy import handle_omarchy_action
from kinocut.data_dirs import _resolve_override
from kinocut.errors import MCPVideoError
from kinocut.multipliers import write_review_surface

INSTALLER = Path(__file__).resolve().parents[1] / "packaging" / "omarchy" / "install-omarchy.sh"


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
        ("value", "system", "mode", "solid", "presence", "halation", "install", "remove", "sync", "dry_run")
    )
    return SimpleNamespace(**{**base, "command": "theme", "action": "omarchy", "json": False, **kw})  # type: ignore[arg-type]


# ---------------------------------------------------------------- install refuses pieces of someone else's


def test_install_refuses_a_foreign_desktop_entry_and_the_dry_run_names_it(omarchy: SimpleNamespace) -> None:
    paths = on.launcher_paths(omarchy.home)
    paths["entry"].parent.mkdir(parents=True)
    paths["entry"].write_text("[Desktop Entry]\nName=Not Kinocut's\n", encoding="utf-8")
    with pytest.raises(MCPVideoError) as taken:
        on.install_launcher(omarchy.home, omarchy.which)
    assert taken.value.code == "entry_name_taken"
    assert paths["entry"].read_text(encoding="utf-8") == "[Desktop Entry]\nName=Not Kinocut's\n"
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    assert [(c["code"], c["path"]) for c in dry["conflicts"]] == [("entry_name_taken", str(paths["entry"]))]
    assert dry["launcher"] == {k: str(v) for k, v in paths.items()}, "the dry run still prints what it would write"


def test_a_foreign_icon_is_refused_on_install_and_on_removal_even_without_an_owned_entry(
    omarchy: SimpleNamespace,
) -> None:
    paths = on.launcher_paths(omarchy.home)
    paths["icon"].parent.mkdir(parents=True)
    paths["icon"].write_text("<svg><foreign/></svg>", encoding="utf-8")
    with pytest.raises(MCPVideoError) as taken:
        on.install_launcher(omarchy.home, omarchy.which)
    assert taken.value.code == "icon_name_taken"
    assert paths["icon"].read_text(encoding="utf-8") == "<svg><foreign/></svg>"
    with pytest.raises(MCPVideoError) as gone:
        on.remove_launcher(omarchy.home)
    assert gone.value.code == "icon_not_ours" and paths["icon"].is_file()
    dry = on.remove(omarchy.home, dry_run=True)
    assert [(c["code"], c["path"]) for c in dry["conflicts"]] == [("icon_not_ours", str(paths["icon"]))]


def test_a_conflict_refuses_the_whole_removal_before_anything_is_touched(omarchy: SimpleNamespace) -> None:
    on.install_hook(omarchy.home, omarchy.which)
    icon = on.launcher_paths(omarchy.home)["icon"]
    icon.parent.mkdir(parents=True)
    icon.write_text("<svg><foreign/></svg>", encoding="utf-8")
    with pytest.raises(MCPVideoError) as whole:
        on.remove(omarchy.home)
    assert whole.value.code == "remove_conflict"
    assert on.hook_path(omarchy.home).is_file(), "Kinocut's own hook stays until the foreign icon is resolved"


def test_a_dangling_foreign_skill_link_is_kept_not_replaced(omarchy: SimpleNamespace) -> None:
    foreign = omarchy.home / "elsewhere" / "not-kinocut-skill"
    target = omarchy.home / ".agents" / "skills" / "kinocut"
    target.parent.mkdir(parents=True)
    os.symlink(foreign, target)  # dangles: the foreign skill is gone, the link someone made stayed
    linked = on.link_skill(omarchy.home)
    assert str(target) in linked["kept"] and str(target) not in linked["linked"]
    assert os.readlink(target) == str(foreign)
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    assert str(target) in dry["skill"]["kept"] and dry["conflicts"] == []
    taken = on.unlink_skill(omarchy.home)
    assert str(target) not in taken, "a link Kinocut did not make is never taken down"
    assert target.is_symlink() and os.readlink(target) == str(foreign)


# ---------------------------------------------------------------- markers count only as the writer writes them


def test_a_desktop_entry_with_another_marker_value_or_a_mention_is_foreign(omarchy: SimpleNamespace) -> None:
    paths = on.launcher_paths(omarchy.home)
    for text in (
        "[Desktop Entry]\nName=Not Kinocut's\nX-Kinocut-Installed=false\n",
        "[Desktop Entry]\n# Kinocut's own entries carry X-Kinocut-Installed\nName=Not Kinocut's\n",
    ):
        paths["entry"].parent.mkdir(parents=True, exist_ok=True)
        paths["entry"].write_text(text, encoding="utf-8")
        with pytest.raises(MCPVideoError) as taken:
            on.install_launcher(omarchy.home, omarchy.which)
        assert taken.value.code == "entry_name_taken" and paths["entry"].read_text(encoding="utf-8") == text
        with pytest.raises(MCPVideoError) as gone:
            on.remove_launcher(omarchy.home)
        assert gone.value.code == "entry_not_ours" and paths["entry"].read_text(encoding="utf-8") == text
        dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
        assert [(c["code"], c["path"]) for c in dry["conflicts"]] == [("entry_name_taken", str(paths["entry"]))]
        paths["entry"].unlink()


def test_a_skill_link_to_a_lookalike_path_is_not_kinocuts(omarchy: SimpleNamespace) -> None:
    foreign = omarchy.home / "work" / "kinocut" / "skills" / "kinocut"
    foreign.mkdir(parents=True)
    (foreign / "SKILL.md").write_text("someone else's kinocut-shaped skill\n", encoding="utf-8")
    target = omarchy.home / ".agents" / "skills" / "kinocut"
    target.parent.mkdir(parents=True)
    os.symlink(foreign, target)
    linked = on.link_skill(omarchy.home)
    assert str(target) in linked["kept"] and str(target) not in linked["linked"], "the install refuses and names it"
    assert os.readlink(target) == str(foreign), "a link Kinocut did not make is never replaced"
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    assert str(target) in dry["skill"]["kept"] and str(target) not in dry["skill"]["linked"]
    assert str(target) not in on.unlink_skill(omarchy.home) and target.is_symlink(), "the removal leaves it"


def test_a_symlink_standing_where_kinocut_writes_a_file_is_foreign(omarchy: SimpleNamespace) -> None:
    hook = on.hook_path(omarchy.home)
    hook.parent.mkdir(parents=True)
    theirs = omarchy.home / "their-hook"
    theirs.write_text(on.hook_script(str(omarchy.kino)), encoding="utf-8")  # Kinocut's own words behind a link
    hook.symlink_to(theirs)
    with pytest.raises(MCPVideoError) as taken:
        on.install_hook(omarchy.home, omarchy.which)
    assert taken.value.code == "hook_name_taken" and hook.is_symlink()
    with pytest.raises(MCPVideoError) as gone:
        on.remove_hook(omarchy.home)
    assert gone.value.code == "hook_not_ours" and hook.is_symlink()
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    assert any(c["code"] == "hook_name_taken" for c in dry["conflicts"])


def test_the_dry_run_and_the_run_agree_a_kept_link_is_reported_once_as_kept(omarchy: SimpleNamespace) -> None:
    own = omarchy.home / ".claude" / "skills" / "kinocut"
    own.mkdir(parents=True)
    (own / "SKILL.md").write_text("mine\n", encoding="utf-8")
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    assert dry["skill"]["kept"] == [str(own)] and str(own) not in dry["skill"]["linked"], (
        "a kept link is reported once, as kept"
    )
    done = on.install(omarchy.home, omarchy.which, env=omarchy.env)
    assert done["skill"]["kept"] == [str(own)] and str(own) not in done["skill"]["linked"]
    assert (own / "SKILL.md").read_text(encoding="utf-8") == "mine\n", "the real run leaves it"


def test_kinocuts_own_pieces_are_still_recognised(omarchy: SimpleNamespace) -> None:
    on.install_hook(omarchy.home, omarchy.which)
    on.install_hook(omarchy.home, omarchy.which)  # its own older hook is replaced, not refused
    assert on.hook_status(omarchy.home, omarchy.which)["installed"] is True
    on.install(omarchy.home, omarchy.which, env=omarchy.env)
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    assert dry["conflicts"] == [], "its own pieces carry its own markers and are never conflicts"
    gone = on.remove(omarchy.home)
    assert gone["hook"] is True and gone["launcher"] == 2 and len(gone["skill"]) == 6
    assert on.hook_status(omarchy.home, omarchy.which)["installed"] is False


# ---------------------------------------------------------------- containment


def test_a_symlinked_parent_that_leaves_home_is_refused_and_one_inside_home_is_followed(
    omarchy: SimpleNamespace, tmp_path: Path
) -> None:
    outside = tmp_path / "relocated-apps"
    outside.mkdir()
    apps = omarchy.home / ".local" / "share" / "applications"
    apps.parent.mkdir(parents=True)
    apps.symlink_to(outside)
    with pytest.raises(MCPVideoError) as escape:
        on.install_launcher(omarchy.home, omarchy.which)
    assert escape.value.code == "path_escapes_home"
    assert not (outside / "kinocut-studio.desktop").exists()
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    entry = str(on.launcher_paths(omarchy.home)["entry"])
    assert any(c["code"] == "path_escapes_home" and c["path"] == entry for c in dry["conflicts"])

    apps.unlink()
    inside = omarchy.home / ".local" / "share" / "my-apps"
    inside.mkdir()
    apps.symlink_to(inside)
    paths = on.install_launcher(omarchy.home, omarchy.which)
    assert (inside / "kinocut-studio.desktop").is_file(), "a parent that stays in the home is a normal arrangement"
    assert paths["entry"] == on.launcher_paths(omarchy.home)["entry"]


# ---------------------------------------------------------------- removal and the followed theme


def test_remove_restores_the_bay_that_preceded_omarchy(omarchy: SimpleNamespace) -> None:
    was = fct.save_theme_config(system="silver-halide")["system"]
    on.install(omarchy.home, omarchy.which, env=omarchy.env)
    assert fct.load_theme_config()["system"] == "omarchy"
    dry = on.remove(omarchy.home, dry_run=True)
    assert dry["follow"] == {"was": "omarchy", "restored": was, "left": None}
    assert fct.load_theme_config()["system"] == "omarchy", "a dry run changes nothing"
    gone = on.remove(omarchy.home)
    assert gone["follow"] == {"was": "omarchy", "restored": was, "left": None}
    assert fct.load_theme_config()["system"] == was
    again = on.remove(omarchy.home)["follow"]
    assert again["restored"] is None and again["left"] is None, "nothing left to restore, nothing left behind"


def test_remove_says_plainly_when_it_leaves_following_on(omarchy: SimpleNamespace) -> None:
    fct.save_theme_config(system="omarchy")  # following was switched on without Kinocut's --install
    gone = on.remove(omarchy.home)
    assert gone["follow"]["restored"] is None and gone["follow"]["left"] is not None
    assert "still follows Omarchy" in gone["follow"]["left"]
    assert fct.load_theme_config()["system"] == "omarchy"


def test_the_cli_says_what_removal_did_about_the_theme(omarchy: SimpleNamespace, capsys) -> None:
    fct.save_theme_config(system="silver-halide")
    handle_omarchy_action(_args(install=True), as_json=False)
    capsys.readouterr()
    handle_omarchy_action(_args(remove=True), as_json=False)
    out = capsys.readouterr().out
    assert "Theme: back to silver-halide" in out
    fct.save_theme_config(system="omarchy")
    handle_omarchy_action(_args(remove=True), as_json=False)
    assert "still follows Omarchy" in capsys.readouterr().out


# ---------------------------------------------------------------- the launcher's call


def test_the_launcher_entry_never_passes_a_bare_media_flag(omarchy: SimpleNamespace, monkeypatch, capsys) -> None:
    from kinocut.__main__ import main

    command = next(line for line in on.desktop_entry(str(omarchy.kino)).splitlines() if line.startswith("Exec="))
    command = command.removeprefix("Exec=").split()
    assert "--media=%f" in command, "the field code rides on the flag, so the flag always carries a value"
    assert "--media" not in command, "a bare --media dies when the launcher drops nothing"

    clip = omarchy.home / "Videos" / "cut.mp4"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"x")
    monkeypatch.setenv("OMARCHY_SCREENRECORD_DIR", str(clip.parent))
    # A launcher with nothing dropped: %f is removed from the command line and the rest runs.
    monkeypatch.setattr(sys, "argv", ["kino", *[token.replace("%f", "") for token in command[1:]]])
    main()
    bay = omarchy.data / "review"
    out = capsys.readouterr().out
    assert (bay / "review.html").is_file() and "media →" not in out, "the bay opens on its own, with no clip"
    assert not [p for p in bay.iterdir() if p.is_symlink()]

    # And with a file handed over, the clip lands in the bay as before.
    monkeypatch.setattr(sys, "argv", ["kino", *[token.replace("%f", str(clip)) for token in command[1:]]])
    main()
    out = capsys.readouterr().out
    assert "media →" in out and os.readlink(bay / "media.mp4") == str(clip)


# ---------------------------------------------------------------- the installer's detection


def _kino_script(directory: Path, body: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    kino = directory / "kino"
    kino.write_text(body, encoding="utf-8")
    kino.chmod(0o755)
    return kino


def test_the_installer_refuses_a_kino_that_does_not_know_the_install_flag(
    omarchy: SimpleNamespace, tmp_path: Path
) -> None:
    kino = _kino_script(
        tmp_path / "old-bin",
        '#!/bin/sh\nif [ "$3" = "--help" ]; then echo "usage: kino theme omarchy [--sync]"; exit 0; fi\necho "old kino $*"\n',
    )
    env = {"HOME": str(omarchy.home), "PATH": f"{kino.parent}:/usr/bin:/bin"}
    done = subprocess.run(["bash", str(INSTALLER)], env=env, capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 1, done.stdout
    assert "kino theme omarchy --install" in done.stderr and "2.5.1" in done.stderr, done.stderr
    assert "old kino theme omarchy --install" not in done.stdout, "the unknown flag is never passed"
    dry = subprocess.run(
        ["bash", str(INSTALLER), "--dry-run"], env=env, capture_output=True, text=True, timeout=60, check=False
    )
    assert dry.returncode == 1 and "2.5.1" in dry.stderr, dry.stderr


def test_the_installer_runs_once_kino_knows_the_flag(omarchy: SimpleNamespace, tmp_path: Path) -> None:
    kino = _kino_script(
        tmp_path / "new-bin",
        '#!/bin/sh\nif [ "$3" = "--help" ]; then echo "  --install              hook Kinocut into Omarchy"; exit 0; fi\necho "new kino $*"\n',
    )
    env = {"HOME": str(omarchy.home), "PATH": f"{kino.parent}:/usr/bin:/bin"}
    done = subprocess.run(["bash", str(INSTALLER)], env=env, capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    assert "new kino theme omarchy --install" in done.stdout


# ---------------------------------------------------------------- the portable page


def test_a_bay_outside_kinocuts_own_review_folder_carries_no_home_path(omarchy: SimpleNamespace) -> None:
    fct.save_theme_config(system="omarchy")
    on.write_live_theme()
    portable = Path(write_review_surface(str(omarchy.home / "share-bay"))["html_path"])
    text = portable.read_text(encoding="utf-8")
    homes = {str(omarchy.home), str(omarchy.home.resolve()), str(omarchy.data)}
    assert not [home for home in homes if home in text], "a page that may be handed on discloses no local path"
    assert "file://" not in text and on.LIVE_THEME_FILENAME not in text
    local = Path(write_review_surface(str(review_open.review_dir()))["html_path"])
    assert on.live_theme_path().as_uri() in local.read_text(encoding="utf-8"), "Kinocut's own bay still follows live"


# ---------------------------------------------------------------- the edit bay's page


def test_the_edit_bay_forgets_its_own_page_and_never_a_link_of_the_users(tmp_path: Path) -> None:
    from kinocut.output_ledger import owns, record_output
    from kinocut.review_open import forget_page

    # A page and font sheet Kinocut wrote earlier, proven by the output ledger, and a
    # person's own links to them under the bay's names.
    kinocut_bay = tmp_path / "kinocut-bay"
    kinocut_bay.mkdir()
    page = kinocut_bay / "review.html"
    page.write_text("<html>kinocut page</html>", encoding="utf-8")
    sheet = kinocut_bay / "kinocut-fonts.css"
    sheet.write_text("/* kinocut fonts */", encoding="utf-8")
    record_output(str(page))
    record_output(str(sheet))
    assert owns(str(page)) and owns(str(sheet))

    bay = tmp_path / "share-bay"
    bay.mkdir()
    link, sheet_link = bay / "review.html", bay / "kinocut-fonts.css"
    link.symlink_to(page)
    sheet_link.symlink_to(sheet)
    forget_page(bay)
    assert link.is_symlink() and link.resolve() == page.resolve(), "a link of the user's survives with its target"
    assert sheet_link.is_symlink() and sheet.exists(), "the stylesheet twin is left alone too"

    # A page Kinocut itself wrote in a bay is still Kinocut's to forget.
    forget_page(kinocut_bay)
    assert not page.exists() and not sheet.exists()
