"""Ownership and containment: Kinocut never replaces or removes a piece it did not create.

Every test runs against a pretend home and a fake PATH, the way ``test_omarchy_native`` does: a piece
of someone else's is refused by name, the dry run reports exactly the conflicts the real run refuses,
``--remove`` puts the theme back or says plainly what it leaves, and a bay carried out of Kinocut's
own review folder carries no local absolute path.
"""

from __future__ import annotations

import json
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
from kinocut.omarchy_ownership import follow_was_on_record, follow_was_path, record_follow_was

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
    assert "Nothing was removed" in str(whole.value) and "removeed" not in str(whole.value)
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


def test_an_icon_marker_only_in_a_comment_or_a_nested_tag_is_not_kinocuts(omarchy: SimpleNamespace) -> None:
    paths = on.launcher_paths(omarchy.home)
    for text in (
        '<svg><!-- data-kinocut-installed="true" --><text>mine</text></svg>',
        '<svg><rect data-kinocut-installed="true"/></svg>',
    ):
        paths["icon"].parent.mkdir(parents=True, exist_ok=True)
        paths["icon"].write_text(text, encoding="utf-8")
        with pytest.raises(MCPVideoError) as gone:
            on.remove_launcher(omarchy.home)
        assert gone.value.code == "icon_not_ours" and paths["icon"].read_text(encoding="utf-8") == text
        with pytest.raises(MCPVideoError) as taken:
            on.install_launcher(omarchy.home, omarchy.which)
        assert taken.value.code == "icon_name_taken" and paths["icon"].read_text(encoding="utf-8") == text
        dry = on.remove(omarchy.home, dry_run=True)
        assert [(c["code"], c["path"]) for c in dry["conflicts"]] == [("icon_not_ours", str(paths["icon"]))]
        paths["icon"].unlink()


def test_an_icon_whose_root_tag_carries_our_pair_only_as_another_name_s_tail_is_foreign(
    omarchy: SimpleNamespace,
) -> None:
    paths = on.launcher_paths(omarchy.home)
    text = '<svg other-data-kinocut-installed="true"></svg>'
    paths["icon"].parent.mkdir(parents=True)
    paths["icon"].write_text(text, encoding="utf-8")
    with pytest.raises(MCPVideoError) as gone:
        on.remove_launcher(omarchy.home)
    assert gone.value.code == "icon_not_ours" and paths["icon"].read_text(encoding="utf-8") == text
    with pytest.raises(MCPVideoError) as taken:
        on.install_launcher(omarchy.home, omarchy.which)
    assert taken.value.code == "icon_name_taken" and paths["icon"].read_text(encoding="utf-8") == text
    dry = on.remove(omarchy.home, dry_run=True)
    assert [(c["code"], c["path"]) for c in dry["conflicts"]] == [("icon_not_ours", str(paths["icon"]))]
    paths["icon"].write_text(on.launcher_icon(), encoding="utf-8")  # the exact attribute is still Kinocut's
    assert on.is_our_icon(paths["icon"], on.ICON_OWNED_PAIR) is True
    assert on.remove_launcher(omarchy.home) == 1 and not paths["icon"].exists()


# ---------------------------------------------------------------- the state files carry Kinocut's proof too


def test_remove_leaves_a_live_theme_file_it_cannot_prove_is_its_own(omarchy: SimpleNamespace) -> None:
    live = on.live_theme_path()
    live.parent.mkdir(parents=True, exist_ok=True)
    live.write_text("// the page's own poller, not Kinocut's\n", encoding="utf-8")
    with pytest.raises(MCPVideoError) as gone:
        on.remove_live_theme()
    assert gone.value.code == "live_theme_not_ours" and live.is_file()
    dry = on.remove(omarchy.home, dry_run=True)
    assert dry["live_theme"] is False
    assert any(c["code"] == "live_theme_not_ours" and c["path"] == str(live) for c in dry["conflicts"])
    with pytest.raises(MCPVideoError) as whole:
        on.remove(omarchy.home)
    assert whole.value.code == "remove_conflict" and live.is_file()
    with pytest.raises(MCPVideoError) as written:
        on.write_live_theme()
    assert written.value.code == "live_theme_name_taken" and live.is_file(), "the writer refuses it too"
    live.unlink()  # the user clears their own file
    on.write_live_theme()  # once the name is free, Kinocut's writer makes the file Kinocut's again
    assert on.remove_live_theme() is True and not live.exists()


def test_a_symlink_at_the_live_theme_path_is_someone_elses_on_install_and_on_removal(
    omarchy: SimpleNamespace,
) -> None:
    theirs = omarchy.data / "their-poller.js"
    theirs.write_text("user content\n", encoding="utf-8")
    live = on.live_theme_path()
    live.symlink_to(theirs)
    with pytest.raises(MCPVideoError) as taken:
        on.install(omarchy.home, omarchy.which, env=omarchy.env)
    assert taken.value.code == "install_conflict"
    assert live.is_symlink(), "nothing was written over the user's link"
    dry = on.remove(omarchy.home, dry_run=True)
    assert dry["live_theme"] is False
    assert any(c["code"] == "live_theme_not_ours" and c["path"] == str(live) for c in dry["conflicts"])
    with pytest.raises(MCPVideoError) as whole:
        on.remove(omarchy.home)
    assert whole.value.code == "remove_conflict"
    assert live.is_symlink() and theirs.is_file(), "the user's link and its target survive"


def test_remove_leaves_a_previous_theme_record_it_cannot_prove_is_its_own(omarchy: SimpleNamespace) -> None:
    record = follow_was_path()
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text('{"system": "silver-halide", "recorded": 1, "note": "kept by hand"}\n', encoding="utf-8")
    fct.save_theme_config(system="omarchy")
    dry = on.remove(omarchy.home, dry_run=True)
    assert dry["follow"]["restored"] is None and "still follows Omarchy" in dry["follow"]["left"], (
        "a record Kinocut cannot prove is its own is not acted on"
    )
    assert any(c["code"] == "follow_was_not_ours" and c["path"] == str(record) for c in dry["conflicts"])
    with pytest.raises(MCPVideoError) as whole:
        on.remove(omarchy.home)
    assert whole.value.code == "remove_conflict"
    assert record.is_file() and fct.load_theme_config()["system"] == "omarchy"
    record.unlink()
    record_follow_was("silver-halide")  # Kinocut's own record carries its key
    assert follow_was_on_record() == "silver-halide"
    gone = on.remove(omarchy.home)
    assert gone["follow"]["restored"] == "silver-halide" and not record.exists()


def test_a_record_in_the_exact_shape_the_earlier_writer_wrote_is_still_kinocuts(omarchy: SimpleNamespace) -> None:
    record = follow_was_path()
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(
        '{"system": "silver-halide", "recorded": 1}\n', encoding="utf-8"
    )  # written before the key existed
    fct.save_theme_config(system="omarchy")
    gone = on.remove(omarchy.home)
    assert gone["follow"]["restored"] == "silver-halide", "the bay the earlier build recorded is put back"
    assert fct.load_theme_config()["system"] == "silver-halide" and not record.exists()


def test_install_preflights_a_previous_theme_record_it_cannot_prove_is_its_own(omarchy: SimpleNamespace) -> None:
    record = follow_was_path()
    for payload in ('{"system": "ecn2-bath", "recorded": 1, "note": "kept by hand"}\n', ""):
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(payload, encoding="utf-8")
        dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
        assert [(c["code"], c["path"]) for c in dry["conflicts"]] == [("follow_was_not_ours", str(record))]
        with pytest.raises(MCPVideoError) as refused:
            on.install(omarchy.home, omarchy.which, env=omarchy.env)
        assert refused.value.code == "install_conflict"
        assert record.read_text(encoding="utf-8") == payload, "the record of someone else's is left as it stood"
        record.unlink()
    record.write_text("kept by hand\n", encoding="utf-8")
    record.chmod(0o000)  # unreadable: Kinocut cannot prove it is its own, so it is a conflict too
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    assert [c["code"] for c in dry["conflicts"]] == ["follow_was_not_ours"]
    with pytest.raises(MCPVideoError) as refused:
        on.install(omarchy.home, omarchy.which, env=omarchy.env)
    assert refused.value.code == "install_conflict" and record.is_file()
    record.chmod(0o600)
    record.unlink()
    record_follow_was("silver-halide")  # Kinocut's own record is preflighted clean and stays rewritable
    assert on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)["conflicts"] == []
    on.install(omarchy.home, omarchy.which, env=omarchy.env)
    assert record.is_file(), "install still records what following replaced"


def test_the_cli_prints_what_a_removal_would_refuse(omarchy: SimpleNamespace, capsys) -> None:
    paths = on.launcher_paths(omarchy.home)
    paths["icon"].parent.mkdir(parents=True)
    paths["icon"].write_text("<svg><foreign/></svg>", encoding="utf-8")
    handle_omarchy_action(_args(remove=True, dry_run=True), as_json=False)
    text = capsys.readouterr().out
    assert text.splitlines()[0] == (
        f"Would refuse: launcher icon at {paths['icon']} (a launcher icon of someone else's sits there)"
    )
    assert "Would remove" not in text and "Theme:" not in text, "the dry run stops at its refusals"
    handle_omarchy_action(_args(remove=True, dry_run=True), as_json=True)
    payload = json.loads(capsys.readouterr().out)
    assert [c["code"] for c in payload["conflicts"]] == ["icon_not_ours"]


def test_a_dry_removal_with_a_conflict_promises_only_the_refusal(omarchy: SimpleNamespace, capsys) -> None:
    on.install_hook(omarchy.home, omarchy.which)
    fct.save_theme_config(system="omarchy")  # following, with a recorded bay the removal would put back
    record_follow_was("silver-halide")
    live = on.live_theme_path()
    live.parent.mkdir(parents=True, exist_ok=True)
    live.write_text('{"theme": "theirs"}\n', encoding="utf-8")
    handle_omarchy_action(_args(remove=True, dry_run=True), as_json=False)
    text = capsys.readouterr().out
    assert "Would refuse: live theme file" in text
    assert "Would remove" not in text and "Theme:" not in text, "the real run would refuse, so nothing is promised"
    handle_omarchy_action(_args(remove=True, dry_run=True), as_json=True)
    payload = json.loads(capsys.readouterr().out)
    assert payload["hook"] is True and payload["follow"]["restored"] == "silver-halide", (
        "the JSON keeps carrying the plan beside the conflicts"
    )
    with pytest.raises(MCPVideoError) as whole:
        handle_omarchy_action(_args(remove=True), as_json=False)
    assert whole.value.code == "remove_conflict"
    assert on.hook_path(omarchy.home).is_file() and live.read_text(encoding="utf-8") == '{"theme": "theirs"}\n', (
        "the real run refused and removed nothing"
    )


def test_an_icon_only_removal_is_named_in_the_dry_run_and_carried_out(omarchy: SimpleNamespace, capsys) -> None:
    icon = on.launcher_paths(omarchy.home)["icon"]
    icon.parent.mkdir(parents=True)
    icon.write_text(on.launcher_icon(), encoding="utf-8")
    dry = on.remove(omarchy.home, dry_run=True)
    assert dry["icon"] is True and dry["launcher"] is False, "the icon is reported on its own"
    handle_omarchy_action(_args(remove=True, dry_run=True), as_json=False)
    assert "Would remove: launcher icon" in capsys.readouterr().out
    gone = on.remove(omarchy.home)
    assert gone["launcher"] == 1 and not icon.exists(), "the run takes the icon down"


# ---------------------------------------------------------------- a name that changes between the plan and the write


def test_a_skill_link_that_appears_between_the_plan_and_the_write_is_left_alone(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    foreign = omarchy.home / "mine" / "skill-stub"
    foreign.mkdir(parents=True)
    target = omarchy.home / ".agents" / "skills" / "kinocut"
    original = on._plan_skill

    def plan_and_plant(home: Path | None, source: Path | None) -> dict[str, list[str]]:
        plan = original(home, source)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(foreign, target)  # the user's link appears right after Kinocut planned
        return plan

    monkeypatch.setattr(on, "_plan_skill", plan_and_plant)
    with pytest.raises(MCPVideoError) as raced:
        on.link_skill(omarchy.home)
    assert raced.value.code == "skill_link_taken"
    assert os.readlink(target) == str(foreign), "the link that appeared after the plan was never replaced"
    assert not (omarchy.home / ".claude" / "skills" / "kinocut").is_symlink(), "Kinocut stopped at the refusal"


def test_a_planned_link_retargeted_before_the_write_is_not_replaced(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    on.link_skill(omarchy.home)  # Kinocut's own links are in place
    target = omarchy.home / ".agents" / "skills" / "kinocut"
    theirs = omarchy.home / "mine"
    theirs.mkdir()
    original = on._plan_skill

    def plan_and_retarget(home: Path | None, source: Path | None) -> dict[str, list[str]]:
        plan = original(home, source)
        # The user's link is made beside the name and moved in: it existed while Kinocut's did,
        # so its identity is another's on every filesystem. Made at the name after an unlink, it
        # can be handed the freed inode number again (Linux does), and would then pass for
        # Kinocut's own by device and inode.
        staging = target.with_name("theirs-link")
        staging.symlink_to(theirs)
        os.replace(staging, target)  # the user repoints Kinocut's own link after the plan
        return plan

    monkeypatch.setattr(on, "_plan_skill", plan_and_retarget)
    with pytest.raises(MCPVideoError) as raced:
        on.link_skill(omarchy.home)
    assert raced.value.code == "skill_link_taken" and os.readlink(target) == str(theirs)


def test_a_desktop_entry_that_appears_between_the_plan_and_the_write_is_left_alone(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = on.launcher_paths(omarchy.home)
    original = on._refuse_foreign

    def check_and_plant(path: Path, marker: str, piece: str, code: str, where: str, *, inline: bool = False) -> None:
        original(path, marker, piece, code, where, inline=inline)
        if path == paths["entry"]:
            paths["entry"].parent.mkdir(parents=True, exist_ok=True)
            paths["entry"].write_text("[Desktop Entry]\nName=Theirs\n", encoding="utf-8")

    monkeypatch.setattr(on, "_refuse_foreign", check_and_plant)
    with pytest.raises(MCPVideoError) as raced:
        on.install_launcher(omarchy.home, omarchy.which)
    assert raced.value.code == "entry_name_taken"
    assert paths["entry"].read_text(encoding="utf-8") == "[Desktop Entry]\nName=Theirs\n"


def test_a_hook_that_appears_between_the_plan_and_the_write_is_not_replaced(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = on.hook_path(omarchy.home)
    planted = on.hook_script(str(omarchy.kino))  # Kinocut's own words, standing where it is about to write
    original = on.require_contained

    def contain_and_plant(path: Path, home: Path, **kw: object) -> None:
        original(path, home, **kw)
        if path == on.hook_path(omarchy.home):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(planted, encoding="utf-8")

    monkeypatch.setattr(on, "require_contained", contain_and_plant)
    with pytest.raises(MCPVideoError) as taken:
        on.install_hook(omarchy.home, omarchy.which)
    assert taken.value.code == "hook_name_taken" and path.read_text(encoding="utf-8") == planted


def test_a_hook_planted_after_the_plan_is_created_exclusively_never_replaced(omarchy: SimpleNamespace) -> None:
    path = on.hook_path(omarchy.home)
    path.parent.mkdir(parents=True)
    theirs = "#!/bin/sh\nsomeone else's hook\n"

    def lookup(name: str) -> str:
        path.write_text(theirs, encoding="utf-8")  # planted between the plan and the write
        return str(omarchy.kino)

    with pytest.raises(MCPVideoError) as raced:
        on.install_hook(omarchy.home, lookup)
    assert raced.value.code == "hook_name_taken" and path.read_text(encoding="utf-8") == theirs

    path.unlink()
    on.install_hook(omarchy.home, omarchy.which)  # a name that was truly free is created as usual
    on.install_hook(omarchy.home, omarchy.which)  # and Kinocut's own hook is still replaced as its own
    assert on.hook_status(omarchy.home, omarchy.which)["installed"] is True


# ---------------------------------------------------------------- a name that changes between the check and the removal


def test_a_hook_swapped_between_the_check_and_the_removal_is_left_alone(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = on.install_hook(omarchy.home, omarchy.which)
    theirs = "#!/bin/sh\nsomeone else's hook now\n"
    original = on.require_contained

    def check_and_swap(path: Path, home: Path, **kw: object) -> None:
        original(path, home, **kw)
        if path == on.hook_path(omarchy.home):
            staging = path.with_name("theirs-hook")  # made beside the name and moved in, as above
            staging.write_text(theirs, encoding="utf-8")
            os.replace(staging, path)

    monkeypatch.setattr(on, "require_contained", check_and_swap)
    with pytest.raises(MCPVideoError) as gone:
        on.remove_hook(omarchy.home)
    assert gone.value.code == "hook_not_ours" and path.read_text(encoding="utf-8") == theirs


def test_an_entry_swapped_between_the_check_and_the_removal_is_left_alone(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    on.install_launcher(omarchy.home, omarchy.which)
    paths = on.launcher_paths(omarchy.home)
    theirs = "[Desktop Entry]\nName=Theirs\n"
    original = on.require_contained

    def check_and_swap(path: Path, home: Path, **kw: object) -> None:
        original(path, home, **kw)
        if path == paths["entry"]:
            staging = path.with_name("theirs-entry")  # made beside the name and moved in, as above
            staging.write_text(theirs, encoding="utf-8")
            os.replace(staging, path)

    monkeypatch.setattr(on, "require_contained", check_and_swap)
    with pytest.raises(MCPVideoError) as gone:
        on.remove_launcher(omarchy.home)
    assert gone.value.code == "entry_not_ours"
    assert paths["entry"].read_text(encoding="utf-8") == theirs
    assert paths["icon"].is_file(), "the icon is not touched when the entry stops being Kinocut's"


def test_a_skill_link_retargeted_between_the_check_and_the_removal_is_left_alone(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    on.link_skill(omarchy.home)
    target = omarchy.home / ".agents" / "skills" / "kinocut"
    theirs = omarchy.home / "mine"
    theirs.mkdir()
    original = on.require_contained

    def check_and_swap(directory: Path, home: Path, **kw: object) -> None:
        original(directory, home, **kw)
        if directory == target.parent:
            staging = target.with_name("theirs-link")  # made beside the name and moved in, as above
            staging.symlink_to(theirs)
            os.replace(staging, target)

    monkeypatch.setattr(on, "require_contained", check_and_swap)
    with pytest.raises(MCPVideoError) as gone:
        on.unlink_skill(omarchy.home)
    assert gone.value.code == "skill_link_taken"
    assert os.readlink(target) == str(theirs)
    assert (omarchy.home / ".claude" / "skills" / "kinocut").is_symlink(), "the later links are not touched either"


def test_a_skill_link_substituted_after_the_judgement_is_left_alone(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    on.link_skill(omarchy.home)
    target = omarchy.home / ".agents" / "skills" / "kinocut"
    theirs = omarchy.home / "mine"
    theirs.mkdir()
    real = on.is_our_link

    def judge_and_swap(path: Path, source: Path | None) -> bool:
        ours = real(path, source)
        if ours and path == target:
            staging = target.with_name("staged-link")  # the original is renamed away first...
            target.rename(staging)
            staging.rename(omarchy.home / "kept-original")  # ...and kept under its own name
            rival = target.with_name("rival-link")
            rival.symlink_to(theirs)
            os.replace(rival, target)  # and the rival is moved in: another object on every filesystem
        return ours

    monkeypatch.setattr(on, "is_our_link", judge_and_swap)
    with pytest.raises(MCPVideoError) as raced:
        on.unlink_skill(omarchy.home)
    assert raced.value.code == "skill_link_taken"
    assert os.readlink(target) == str(theirs), "the link moved in after the judgement was never taken down"


def test_a_live_theme_file_swapped_between_the_check_and_the_removal_is_left_alone(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    on.write_live_theme()
    live = on.live_theme_path()
    theirs = omarchy.data / "their-poller.js"
    theirs.write_text("user content\n", encoding="utf-8")
    original = on.is_our_live_theme

    def judge_and_swap(path: Path) -> bool:
        ours = original(path)
        if ours and path == live:
            live.unlink()
            live.symlink_to(theirs)  # another kind of file takes the name
        return ours

    monkeypatch.setattr(on, "is_our_live_theme", judge_and_swap)
    with pytest.raises(MCPVideoError) as gone:
        on.remove_live_theme()
    assert gone.value.code == "live_theme_not_ours"
    assert live.is_symlink() and theirs.is_file()


# ---------------------------------------------------------------- the live theme writer refuses a name of someone else's


def test_sync_refuses_to_replace_a_live_theme_file_of_someone_elses(omarchy: SimpleNamespace) -> None:
    live = on.live_theme_path()
    live.parent.mkdir(parents=True, exist_ok=True)
    live.write_text("// the page's own poller\n", encoding="utf-8")
    with pytest.raises(MCPVideoError) as taken:
        handle_omarchy_action(_args(sync=True), as_json=False)
    assert taken.value.code == "live_theme_name_taken"
    assert live.read_text(encoding="utf-8") == "// the page's own poller\n"

    theirs = omarchy.data / "their-poller.js"
    theirs.write_text("user content\n", encoding="utf-8")
    live.unlink()
    live.symlink_to(theirs)
    with pytest.raises(MCPVideoError) as linked:
        handle_omarchy_action(_args(sync=True), as_json=False)
    assert linked.value.code == "live_theme_name_taken"
    assert live.is_symlink() and theirs.is_file(), "the user's link and its target survive"

    live.unlink()  # Kinocut's own file is still rewritten as today
    on.write_live_theme()
    on.refresh_live_theme()
    assert live.is_file()


def test_a_sync_dry_run_writes_nothing_and_says_what_it_would_write(omarchy: SimpleNamespace, capsys) -> None:
    handle_omarchy_action(_args(sync=True, dry_run=True), as_json=False)
    out = capsys.readouterr().out
    assert not on.live_theme_path().exists(), "a dry run creates no live theme file"
    assert "Would write live theme:" in out
    handle_omarchy_action(_args(sync=True), as_json=False)
    capsys.readouterr()
    assert on.live_theme_path().is_file(), "the real sync still writes it"


def test_a_theme_set_refuses_a_live_theme_file_of_someone_elses(omarchy: SimpleNamespace) -> None:
    from kinocut.cli.handlers_theme import handle_theme_command

    live = on.live_theme_path()
    live.parent.mkdir(parents=True, exist_ok=True)
    live.write_text("theirs\n", encoding="utf-8")
    with pytest.raises(MCPVideoError) as taken:
        handle_theme_command(_args(action="set", value="ecn2-bath"), use_json=True)
    assert taken.value.code == "live_theme_name_taken" and live.read_text(encoding="utf-8") == "theirs\n"


def test_a_theme_set_refuses_before_it_persists_anything(omarchy: SimpleNamespace) -> None:
    from kinocut.cli.handlers_theme import handle_theme_command

    fct.save_theme_config(system="omarchy")
    live = on.live_theme_path()
    live.parent.mkdir(parents=True, exist_ok=True)
    live.write_text("theirs\n", encoding="utf-8")
    with pytest.raises(MCPVideoError) as taken:
        handle_theme_command(_args(action="set", value="ecn2-bath"), use_json=True)
    assert taken.value.code == "live_theme_name_taken"
    assert fct.load_theme_config()["system"] == "omarchy", "the refusal is true: the configuration was not saved"
    assert live.read_text(encoding="utf-8") == "theirs\n"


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


def test_a_default_data_directory_that_leaves_home_is_preflighted_on_install_and_on_removal(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("kinocut.data_dirs._override", lambda: None)  # pretend no KINOCUT_DATA_DIR: the default holds
    outside = omarchy.home.parent / "relocated-data"
    outside.mkdir()
    default = omarchy.home / ".mcp-video"
    default.symlink_to(outside)
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    assert [(c["code"], c["path"]) for c in dry["conflicts"]] == [("path_escapes_home", str(default))]
    with pytest.raises(MCPVideoError) as refused:
        on.install(omarchy.home, omarchy.which, env=omarchy.env)
    assert refused.value.code == "install_conflict"
    assert list(outside.iterdir()) == [], "nothing was written through the default directory's link"
    gone = on.remove(omarchy.home, dry_run=True)
    assert any(c["code"] == "path_escapes_home" and c["path"] == str(default) for c in gone["conflicts"])
    with pytest.raises(MCPVideoError) as kept:
        on.remove(omarchy.home)
    assert kept.value.code == "remove_conflict" and list(outside.iterdir()) == []
    default.unlink()
    inside = omarchy.home / "in-home-data"
    inside.mkdir()
    default.symlink_to(inside)  # a default directory that stays inside the home is a normal arrangement
    assert on.install_conflicts(omarchy.home, hook=False, launcher=False, skill=False) == []


def test_a_data_directory_named_by_the_environment_is_the_users_own_choice(
    omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KINOCUT_DATA_DIR", str(omarchy.home.parent / "chosen-elsewhere"))
    from kinocut.data_dirs import _resolve_override

    _resolve_override.cache_clear()
    assert on.install_conflicts(omarchy.home, hook=False, launcher=False, skill=False) == [], (
        "a directory named by KINOCUT_DATA_DIR is followed wherever it leads"
    )
    _resolve_override.cache_clear()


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


def test_a_page_is_never_handed_a_live_script_it_cannot_prove_is_kinocuts(omarchy: SimpleNamespace) -> None:
    fct.save_theme_config(system="omarchy")
    live = on.live_theme_path()
    live.parent.mkdir(parents=True, exist_ok=True)
    live.write_text("// a poller of someone else's\n", encoding="utf-8")
    assert on.live_theme_source() == "", "an unowned file is never handed to a page as a script"
    theirs = omarchy.data / "their-poller.js"
    theirs.write_text("user content\n", encoding="utf-8")
    live.unlink()
    live.symlink_to(theirs)
    assert on.live_theme_source() == "", "a link standing at the path is not Kinocut's either"
    live.unlink()
    on.write_live_theme()
    assert on.live_theme_source() == live.as_uri(), "Kinocut's own file is still handed over"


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
