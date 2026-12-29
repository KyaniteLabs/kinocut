"""Kinocut's side of Omarchy: every piece is exercised against a pretend home and a fake PATH.

Nothing here reaches the real home directory or a real Omarchy: each test gets its own home, its own
Omarchy state directory, and a ``which`` that answers from a dictionary.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kinocut import encoder_contract, film_chemistry_themes as fct, omarchy_native as on, review_open
from kinocut.cli.handlers_omarchy import handle_omarchy_action
from kinocut.data_dirs import _resolve_override
from kinocut.errors import InputFileError, MCPVideoError

LIVE_CALL = "window.__kinocutLiveTheme&&window.__kinocutLiveTheme("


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
    (root / "version").write_text("3.0.0\nsecond line\n", encoding="utf-8")
    data = home / "data"
    data.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    kino = bin_dir / "kino"
    kino.write_text("#!/bin/sh\n", encoding="utf-8")
    kino.chmod(0o755)
    for name in ("omarchy", "notify-send"):  # on PATH too, for the code that looks tools up itself
        (bin_dir / name).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("KINOCUT_DATA_DIR", str(data))
    monkeypatch.setenv("KINOCUT_OMARCHY_DIR", str(state))
    monkeypatch.setenv("OMARCHY_PATH", str(root))
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    for key in ("OMARCHY_SCREENRECORD_DIR", "XDG_VIDEOS_DIR", "KINOCUT_NOTIFY", "DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(key, raising=False)
    _resolve_override.cache_clear()
    found = {"kino": str(kino), "omarchy": "/usr/bin/omarchy", "notify-send": "/usr/bin/notify-send"}
    return SimpleNamespace(
        home=home, state=state, root=root, data=data, kino=kino, found=found, which=found.get, env=dict(os.environ)
    )


def _set_theme(om: SimpleNamespace, name: str, light: bool = False) -> None:
    (om.state / "theme.name").write_text(f"{name}\n", encoding="utf-8")
    (om.state / "theme" / "colors.toml").write_text(
        f'mode = "{"light" if light else "dark"}"\naccent = "#7aa2f7"\nbackground = "#1a1b26"\n', encoding="utf-8"
    )


def _live_payload(data: Path) -> dict:
    text = (data / "omarchy-live-theme.js").read_text(encoding="utf-8")
    return json.loads(text[len(LIVE_CALL) : -3])


def _ours(home: Path) -> set[str]:
    """Every file or link Kinocut's install can add, that exists right now."""
    candidates = [on.hook_path(home), *on.launcher_paths(home).values()]
    candidates += [directory / "kinocut" for directory in on.skill_directories(home)]
    return {str(path) for path in candidates if path.is_symlink() or path.exists()}


# ---------------------------------------------------------------- live theme file


def test_live_theme_file_records_what_kinocut_resolves_now(omarchy: SimpleNamespace) -> None:
    assert on.refresh_live_theme() is None, "nothing is written while a fixed bay is set and no file exists"
    assert not on.live_theme_path().exists()
    live = on.write_live_theme()
    assert (live["system"], live["polarity"], live["theme"], live["v"]) == ("ecn2-bath", "dark", None, 1)
    assert Path(live["path"]) == omarchy.data / "omarchy-live-theme.js"
    assert stat.S_IMODE(Path(live["path"]).stat().st_mode) == 0o600
    text = Path(live["path"]).read_text(encoding="utf-8")
    assert text.startswith(LIVE_CALL) and text.endswith(");\n")
    assert _live_payload(omarchy.data)["system"] == "ecn2-bath" and isinstance(
        _live_payload(omarchy.data)["changed"], int
    )

    _set_theme(omarchy, "kanagawa")
    assert on.refresh_live_theme()["system"] == "ecn2-bath", "the file exists, so it is kept current"
    fct.save_theme_config(system="omarchy")
    assert on.refresh_live_theme()["system"] == "safelight-fixer", "following reads the warm theme name"
    _set_theme(omarchy, "tokyo-night", light=True)
    live = on.refresh_live_theme()
    assert (live["system"], live["polarity"], live["theme"]) == ("silver-halide", "light", "tokyo-night")
    assert on.remove_live_theme() is True and on.remove_live_theme() is False


def test_live_theme_source_is_a_file_url_only_while_following(omarchy: SimpleNamespace) -> None:
    assert on.live_theme_source() == "", "a fixed bay never polls anything"
    fct.save_theme_config(system="omarchy")
    assert on.live_theme_source() == "", "following, but nothing written yet: still nothing to poll"
    on.write_live_theme()
    assert on.live_theme_source() == (omarchy.data / "omarchy-live-theme.js").as_uri()


def test_page_script_gets_the_live_source_only_through_the_page_build() -> None:
    bare = fct.build_bath_inspector_js()
    wired = fct.build_bath_inspector_js("file:///tmp/x/omarchy-live-theme.js")
    assert "__LIVE_THEME_SRC__" not in bare and "__LIVE_THEME_SRC__" not in wired
    assert 'const liveSrc="";if(liveSrc&&' in bare, "the shared script polls nothing on its own"
    assert 'const liveSrc="file:///tmp/x/omarchy-live-theme.js";if(liveSrc&&' in wired
    assert "setInterval(pullLive,1500)" in bare and "window.__kinocutLiveTheme=(p)=>" in bare
    assert "String(location.protocol)==='file:'" in bare, "only a page opened from disk may load the file"


# ---------------------------------------------------------------- theme-set hook


def test_hook_runs_kino_sync_quietly_the_way_omarchy_runs_it(omarchy: SimpleNamespace, tmp_path: Path) -> None:
    record = tmp_path / "hook-args.txt"
    omarchy.kino.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >> "{record}"\n', encoding="utf-8")
    path = on.install_hook(omarchy.home, omarchy.which)
    assert path == omarchy.home / ".config" / "omarchy" / "hooks" / "theme-set.d" / "kinocut"
    assert stat.S_IMODE(path.stat().st_mode) == 0o755
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "#!/bin/sh" and lines[1] == on.HOOK_MARKER
    assert lines[-1] == f"exec {omarchy.kino} theme omarchy --sync --quiet"
    bash = subprocess.run(["bash", str(path), "kanagawa"], capture_output=True, text=True, timeout=30, check=False)
    assert bash.returncode == 0, bash.stderr
    assert record.read_text(encoding="utf-8").splitlines() == ["theme", "omarchy", "--sync", "--quiet"]
    assert on.hook_status(omarchy.home, omarchy.which) == {"installed": True, "current": True, "path": str(path)}


def test_hook_that_names_a_moved_kino_is_reported_not_trusted(omarchy: SimpleNamespace) -> None:
    path = on.install_hook(omarchy.home, omarchy.which)
    path.write_text(on.hook_script("/elsewhere/bin/kino"), encoding="utf-8")
    status = on.hook_status(omarchy.home, omarchy.which)
    assert (status["installed"], status["current"]) == (True, False)


def test_foreign_hook_by_our_name_is_never_touched(omarchy: SimpleNamespace) -> None:
    path = on.hook_path(omarchy.home)
    path.parent.mkdir(parents=True)
    path.write_text("#!/bin/sh\necho someone else's hook\n", encoding="utf-8")
    with pytest.raises(MCPVideoError) as taken:
        on.install_hook(omarchy.home, omarchy.which)
    assert taken.value.code == "hook_name_taken"
    with pytest.raises(MCPVideoError) as ours:
        on.remove_hook(omarchy.home)
    assert ours.value.code == "hook_not_ours"
    assert path.read_text(encoding="utf-8") == "#!/bin/sh\necho someone else's hook\n"


def test_install_needs_kino_on_path(omarchy: SimpleNamespace) -> None:
    with pytest.raises(MCPVideoError) as exc:
        on.install_hook(omarchy.home, lambda name: None)
    assert exc.value.code == "kino_not_on_path"
    assert not on.hook_path(omarchy.home).exists()


# ---------------------------------------------------------------- launcher entry


def test_launcher_entry_and_icon(omarchy: SimpleNamespace) -> None:
    paths = on.install_launcher(omarchy.home, omarchy.which)
    entry = paths["entry"].read_text(encoding="utf-8")
    assert paths["entry"].name == "kinocut-studio.desktop" and paths["icon"].name == "kinocut-studio.svg"
    for line in (
        "Type=Application",
        "Name=Kinocut Studio",
        f"Exec={omarchy.kino} review-ui --open --media=%f",
        "Icon=kinocut-studio",
        "Terminal=false",
        "Categories=AudioVideo;Video;AudioVideoEditing;",
        "X-Kinocut-Installed=true",
    ):
        assert line in entry
    icon = paths["icon"].read_text(encoding="utf-8")
    assert icon.startswith("<svg") and "<title>Kinocut</title>" in icon
    assert 'fill="#030508"' in icon and "#4fd6e4" in icon and "#e9c960" in icon, "its colours are written out"
    assert "var(--" not in icon and "currentColor" not in icon, "a launcher cannot resolve page variables"
    assert on.launcher_status(omarchy.home) == {"installed": True, "icon": True, "path": str(paths["entry"])}
    assert on.remove_launcher(omarchy.home) == 2 and on.remove_launcher(omarchy.home) == 0


def test_foreign_desktop_file_by_our_name_is_left_alone(omarchy: SimpleNamespace) -> None:
    paths = on.launcher_paths(omarchy.home)
    paths["entry"].parent.mkdir(parents=True)
    paths["entry"].write_text("[Desktop Entry]\nName=Not Kinocut's\n", encoding="utf-8")
    assert on.launcher_status(omarchy.home)["installed"] is False
    with pytest.raises(MCPVideoError) as gone:
        on.remove_launcher(omarchy.home)
    assert gone.value.code == "entry_not_ours"
    assert paths["entry"].read_text(encoding="utf-8") == "[Desktop Entry]\nName=Not Kinocut's\n"


# ---------------------------------------------------------------- agent skill


def test_skill_links_every_harness_but_never_a_folder_of_the_users_own(omarchy: SimpleNamespace) -> None:
    own = omarchy.home / ".claude" / "skills" / "kinocut"
    own.mkdir(parents=True)
    (own / "SKILL.md").write_text("mine\n", encoding="utf-8")
    (omarchy.home / ".hermes" / "profiles" / "work" / "skills").mkdir(parents=True)
    linked = on.link_skill(omarchy.home)
    source = Path(linked["source"])
    assert source.name == "kinocut" and (source / "SKILL.md").is_file(), "links point at a real skill"
    assert linked["kept"] == [str(own)] and str(own) not in linked["linked"]
    assert {Path(p).relative_to(omarchy.home).as_posix() for p in linked["linked"]} == {
        ".agents/skills/kinocut",
        ".codex/skills/kinocut",
        ".pi/agent/skills/kinocut",
        ".gemini/config/skills/kinocut",
        ".hermes/skills/kinocut",
        ".hermes/profiles/work/skills/kinocut",
    }
    assert all(Path(p).is_symlink() and (Path(p) / "SKILL.md").is_file() for p in linked["linked"])
    status = on.skill_status(omarchy.home)
    assert sorted(status["linked"]) == sorted(linked["linked"]) and status["available"] is True
    assert on.link_skill(omarchy.home)["linked"] == linked["linked"], "installing twice moves the same links, adds none"
    removed = on.unlink_skill(omarchy.home)
    assert sorted(removed) == sorted(linked["linked"]) and on.unlink_skill(omarchy.home) == []
    assert (own / "SKILL.md").read_text(encoding="utf-8") == "mine\n"


def test_stale_skill_link_to_a_removed_install_still_counts_as_ours(omarchy: SimpleNamespace, tmp_path: Path) -> None:
    install = tmp_path / "site-packages"
    source = install / "kinocut" / "skills" / "kinocut"
    source.mkdir(parents=True)
    (source / "SKILL.md").write_text("an install since removed\n", encoding="utf-8")
    target = omarchy.home / ".agents" / "skills" / "kinocut"
    on.link_skill(omarchy.home, source)  # Kinocut made the link while that install was alive
    shutil.rmtree(install)  # then the install went away, and the links it made were left dangling
    assert str(target) in on.skill_status(omarchy.home)["linked"]
    assert str(target) in on.unlink_skill(omarchy.home) and not target.is_symlink()


# ---------------------------------------------------------------- install, remove


def test_install_puts_every_piece_in_and_remove_takes_every_piece_out(omarchy: SimpleNamespace) -> None:
    was = fct.save_theme_config(system="silver-halide")["system"]
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)
    assert dry["dry_run"] is True and _ours(omarchy.home) == set(), "a dry run writes nothing"
    assert dry["hook"] == str(on.hook_path(omarchy.home)) and len(dry["skill"]["linked"]) == 6

    done = on.install(omarchy.home, omarchy.which, env=omarchy.env)
    assert done["dry_run"] is False and done["follow"] == {"was": was, "now": "omarchy"}
    assert on.hook_status(omarchy.home, omarchy.which)["current"]
    assert on.launcher_status(omarchy.home)["installed"] and len(done["skill"]["linked"]) == 6
    assert done["live"]["system"] == "ecn2-bath" and fct.load_theme_config()["system"] == "omarchy"

    gone = on.remove(omarchy.home)
    assert (gone["hook"], gone["launcher"], len(gone["skill"]), gone["live_theme"]) == (True, 2, 6, True)
    assert gone["follow"] == {"was": "omarchy", "restored": was, "left": None}, "the bay before following is put back"
    assert fct.load_theme_config()["system"] == was and _ours(omarchy.home) == set(), (
        "every piece Kinocut added is gone"
    )
    again = on.remove(omarchy.home)
    assert (again["hook"], again["launcher"], again["skill"], again["live_theme"]) == (False, 0, [], False)


def test_a_dry_install_previews_the_live_entry_the_real_run_writes(omarchy: SimpleNamespace) -> None:
    fct.save_theme_config(system="silver-halide")  # a planned follow switch the preview has to resolve against
    dry = on.install(omarchy.home, omarchy.which, dry_run=True, env=omarchy.env)["live"]
    real = on.install(omarchy.home, omarchy.which, env=omarchy.env)["live"]
    compared = ("v", "system", "polarity", "theme", "path")
    assert {key: dry[key] for key in compared} == {key: real[key] for key in compared}, (
        "the dry run prints what the real run writes, with the follow switch already resolved"
    )
    assert dry["conflicts"] == [] and (dry["system"], dry["polarity"], dry["theme"]) == (
        "ecn2-bath",
        "dark",
        "tokyo-night",
    ), "the planned follow, not the bay standing now"
    assert isinstance(dry["changed"], int) and isinstance(real["changed"], int), "only the timestamp may move"


def test_install_pieces_can_be_left_out(omarchy: SimpleNamespace) -> None:
    done = on.install(
        omarchy.home, omarchy.which, hook=False, launcher=False, skill=False, follow=False, env=omarchy.env
    )
    assert (done["hook"], done["launcher"], done["skill"], done["follow"]) == (None, None, None, None)
    assert _ours(omarchy.home) == set() and fct.load_theme_config()["system"] != "omarchy"
    assert (omarchy.data / "omarchy-live-theme.js").is_file(), "the live file is still written for open pages"


def test_install_refuses_off_omarchy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(on, "OMARCHY_SYSTEM_ROOT", tmp_path / "no-omarchy")
    monkeypatch.delenv("OMARCHY_PATH", raising=False)
    assert on.is_omarchy(dict(os.environ), lambda name: None) is False
    with pytest.raises(MCPVideoError) as exc:
        on.install(tmp_path / "home", lambda name: None, env=dict(os.environ))
    assert exc.value.code == "omarchy_not_found" and not (tmp_path / "home").exists()


def test_omarchy_is_recognised_by_its_command_its_path_or_its_system_root(omarchy: SimpleNamespace) -> None:
    env = {k: v for k, v in os.environ.items() if k != "OMARCHY_PATH"}
    monkey = pytest.MonkeyPatch()
    monkey.setattr(on, "OMARCHY_SYSTEM_ROOT", omarchy.home / "no-such-root")
    try:
        assert on.is_omarchy(env, omarchy.which) is True, "omarchy on PATH is enough"
        assert on.is_omarchy(env, lambda name: None) is False
        assert on.is_omarchy({**env, "OMARCHY_PATH": str(omarchy.root)}, lambda name: None) is True
        monkey.setattr(on, "OMARCHY_SYSTEM_ROOT", omarchy.root)
        assert on.is_omarchy(env, lambda name: None) is True, "the system-wide install directory counts too"
        with_path = {**env, "OMARCHY_PATH": str(omarchy.root)}
        assert on.omarchy_version(with_path) == "3.0.0"
        (omarchy.root / "version").unlink()
        assert on.omarchy_version(with_path) is None
    finally:
        monkey.undo()


# ---------------------------------------------------------------- notices, recordings


def test_notice_goes_through_omarchy_first_then_libnotify(omarchy: SimpleNamespace, tmp_path: Path) -> None:
    assert on.notifier(omarchy.which) == ["omarchy", "notification", "send", "--app-name", "kinocut"]
    assert on.notifier(lambda name: "/usr/bin/notify-send" if name == "notify-send" else None) == [
        "notify-send",
        "--app-name",
        "Kinocut",
    ]
    assert on.notifier(lambda name: None) is None

    seen = tmp_path / "notice.txt"
    fake = tmp_path / "bin" / "omarchy"
    fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >> "{seen}"\n', encoding="utf-8")
    fake.chmod(0o755)
    which = lambda name: str(fake) if name == "omarchy" else None  # noqa: E731 - one lookup for the three calls below
    assert on.send_notice("Kinocut: render finished", "42 s", which=which) is True
    assert seen.read_text(encoding="utf-8").splitlines() == [
        "notification",
        "send",
        "--app-name",
        "kinocut",
        "Kinocut: render finished",
        "42 s",
    ]
    fake.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    assert on.send_notice("t", "b", which=which) is False, "a desktop that refuses is not an error"
    assert on.send_notice("t", "b", which=lambda name: None) is False


def test_only_a_slow_command_posts_a_notice_and_a_switch_turns_notices_off(
    omarchy: SimpleNamespace, monkeypatch
) -> None:
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(on, "send_notice", lambda title, body, which=None: calls.append((title, body)) or True)
    assert on.notice_when_slow("render", 9.9, env={}) is False, "under the threshold stays quiet"
    assert on.notice_when_slow("render", 10.0, env={"KINOCUT_NOTIFY": "0"}) is False, "KINOCUT_NOTIFY=0 stays quiet"
    assert on.notice_when_slow("render", 10.0, env={}) is True
    assert calls == [("Kinocut: render finished", "10 s")]


def test_recordings_follow_omarchys_directory_rules(omarchy: SimpleNamespace) -> None:
    home = omarchy.home
    assert on.recordings_dir({}, home) == home / "Videos"
    assert on.recordings_dir({"XDG_VIDEOS_DIR": "~/Movies"}, home) == Path("~/Movies").expanduser()
    assert on.recordings_dir({"OMARCHY_SCREENRECORD_DIR": "/srv/rec", "XDG_VIDEOS_DIR": "/x"}, home) == Path("/srv/rec")
    assert on.latest_recording({}, home) is None, "no folder, no recording"
    folder = home / "Videos"
    folder.mkdir()
    (folder / "other.mp4").write_bytes(b"x")
    assert on.latest_recording({}, home) is None, "only Omarchy's own files count"
    older = folder / "screenrecording-2026-12-26_10-00-00.mp4"
    newer = folder / "screenrecording-2026-12-27_09-00-00.mp4"
    older.write_bytes(b"x")
    newer.write_bytes(b"x")
    os.utime(older, (1_000, 1_000))
    os.utime(newer, (2_000, 2_000))
    assert on.latest_recording({}, home) == newer


# ---------------------------------------------------------------- doctor rows


def test_doctor_rows_appear_only_on_omarchy_and_name_every_piece(omarchy: SimpleNamespace, monkeypatch) -> None:
    # Whether this machine's FFmpeg advertises VA-API is the machine's business (Linux builds do);
    # the row it produces has its own test below.
    monkeypatch.setattr(on, "_vaapi_row", lambda: None)
    monkeypatch.setattr(on, "is_omarchy", lambda env=None, which=None: False)
    assert on.doctor_checks(omarchy.home, omarchy.env, omarchy.which) == []
    monkeypatch.setattr(on, "is_omarchy", lambda env=None, which=None: True)
    rows = on.doctor_checks(omarchy.home, omarchy.env, omarchy.which)
    by_name = {row["name"]: row for row in rows}
    assert list(by_name) == [
        "omarchy",
        "omarchy-theme",
        "omarchy-follow",
        "omarchy-hook",
        "omarchy-launcher",
        "omarchy-skill",
        "omarchy-notify",
    ]
    assert all(row["category"] == "omarchy" and row["required"] is False for row in rows), "never fails the doctor"
    assert by_name["omarchy"]["version"] == "3.0.0"
    assert by_name["omarchy-theme"]["version"] == "tokyo-night → 02 Edit Bay (dark)"
    assert by_name["omarchy-follow"]["install_hint"] == "kino theme set omarchy"
    assert by_name["omarchy-hook"]["install_hint"] == "kino theme omarchy --install"
    assert by_name["omarchy-launcher"]["ok"] is False and by_name["omarchy-skill"]["ok"] is False
    assert by_name["omarchy-notify"]["version"] == "omarchy notification send --app-name kinocut"

    on.install(omarchy.home, omarchy.which, env=omarchy.env)
    _set_theme(omarchy, "kanagawa")
    by_name = {row["name"]: row for row in on.doctor_checks(omarchy.home, omarchy.env, omarchy.which)}
    assert [name for name, row in by_name.items() if not row["ok"]] == [], "everything installed reads OK"
    assert by_name["omarchy-theme"]["version"] == "kanagawa → 03 Safelight (dark)"
    assert by_name["omarchy-skill"]["version"] == "linked into 6 agent skill directories"

    (omarchy.home / ".config/omarchy/hooks/theme-set.d/kinocut").write_text(
        on.hook_script("/moved/kino"), encoding="utf-8"
    )
    hook = {row["name"]: row for row in on.doctor_checks(omarchy.home, omarchy.env, omarchy.which)}["omarchy-hook"]
    assert hook["ok"] is False and "kino that moved" in hook["install_hint"]


def test_doctor_names_the_vaapi_probe_last_and_only_on_omarchy(omarchy: SimpleNamespace, monkeypatch) -> None:
    row = {"name": "vaapi", "ok": True, "version": "h264_vaapi encodes on /dev/dri/renderD128"}
    monkeypatch.setattr(on, "_vaapi_row", lambda: row)
    monkeypatch.setattr(on, "is_omarchy", lambda env=None, which=None: False)
    assert on.doctor_checks(omarchy.home, omarchy.env, omarchy.which) == []
    monkeypatch.setattr(on, "is_omarchy", lambda env=None, which=None: True)
    names = [check["name"] for check in on.doctor_checks(omarchy.home, omarchy.env, omarchy.which)]
    assert names[-1] == "vaapi" and names.count("vaapi") == 1


def test_vaapi_probe_encodes_one_frame_per_node_and_stops_at_the_first_that_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ffmpeg = str(tmp_path / "ffmpeg")
    monkeypatch.setattr(encoder_contract, "vaapi_render_nodes", lambda: ["/dev/dri/renderD128", "/dev/dri/renderD129"])
    run: list[list[str]] = []
    codes = iter([1, 0])

    def fake_run(cmd, **kwargs):
        run.append(cmd)
        return SimpleNamespace(returncode=next(codes), stdout="", stderr="")

    monkeypatch.setattr(encoder_contract, "run_bounded", fake_run)
    encoder_contract.clear_encoder_probe_cache()
    result = encoder_contract.probe_vaapi_device(ffmpeg)
    assert result == {
        "usable": True,
        "node": "/dev/dri/renderD129",
        "nodes": ["/dev/dri/renderD128", "/dev/dri/renderD129"],
        "reason": None,
    }
    assert len(run) == 2, "one encode per node, stopping at the first that works"
    cmd = run[1]
    assert cmd[cmd.index("-init_hw_device") + 1] == "vaapi=kinocut_probe:/dev/dri/renderD129"
    assert cmd[cmd.index("-filter_hw_device") + 1] == "kinocut_probe"
    assert cmd[cmd.index("-vf") + 1] == "format=nv12,hwupload" and cmd[cmd.index("-c:v") + 1] == "h264_vaapi"
    assert cmd[cmd.index("-frames:v") + 1] == "1"
    assert encoder_contract.probe_vaapi_device(ffmpeg) is result, "asked twice, encoded once"
    encoder_contract.clear_encoder_probe_cache()
    assert encoder_contract._VAAPI_DEVICE_CACHE == {}

    monkeypatch.setattr(encoder_contract, "vaapi_render_nodes", lambda: ["/dev/dri/renderD128"])
    monkeypatch.setattr(encoder_contract, "run_bounded", lambda cmd, **kw: SimpleNamespace(returncode=1))
    unusable = encoder_contract.probe_vaapi_device(ffmpeg)
    assert (unusable["usable"], unusable["reason"]) == (False, "no render node here can encode with VA-API")
    monkeypatch.setattr(encoder_contract, "vaapi_render_nodes", lambda: [])
    assert encoder_contract.probe_vaapi_device(ffmpeg) == {
        "usable": False,
        "node": None,
        "nodes": [],
        "reason": "no render node on this machine",
    }


def test_doctor_vaapi_row_says_what_the_device_really_does(
    omarchy: SimpleNamespace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ffmpeg = str(tmp_path / "ffmpeg")
    monkeypatch.setattr(on, "is_omarchy", lambda env=None, which=None: True)
    monkeypatch.setattr("kinocut.engine_runtime_utils._ffmpeg", lambda: ffmpeg)
    monkeypatch.setattr(encoder_contract, "_available_encoders_for_binary", lambda binary: {"h264_vaapi", "libx264"})
    monkeypatch.setattr(encoder_contract, "vaapi_render_nodes", lambda: ["/dev/dri/renderD128"])

    def row_for(returncode: int) -> dict:
        monkeypatch.setattr(encoder_contract, "run_bounded", lambda cmd, **kw: SimpleNamespace(returncode=returncode))
        encoder_contract.clear_encoder_probe_cache()
        return {row["name"]: row for row in on.doctor_checks(omarchy.home, omarchy.env, omarchy.which)}["vaapi"]

    good = row_for(0)
    assert good["ok"] is True and good["version"] == "h264_vaapi encodes on /dev/dri/renderD128"
    bad = row_for(1)
    assert bad["ok"] is False and bad["version"] is None
    assert bad["install_hint"].endswith("Kinocut skips h264_vaapi/hevc_vaapi and uses its fallback encoder")
    assert bad["detail"]["nodes"] == ["/dev/dri/renderD128"]


def test_run_diagnostics_carries_the_rows_only_on_omarchy(omarchy: SimpleNamespace, monkeypatch) -> None:
    from kinocut import doctor

    monkeypatch.setattr(on, "is_omarchy", lambda env=None, which=None: False)
    assert [row for row in doctor.run_diagnostics()["checks"] if row["category"] == "omarchy"] == []
    monkeypatch.setattr(on, "is_omarchy", lambda env=None, which=None: True)
    rows = [row["name"] for row in doctor.run_diagnostics()["checks"] if row["category"] == "omarchy"]
    assert rows[:3] == ["omarchy", "omarchy-theme", "omarchy-follow"]


# ---------------------------------------------------------------- CLI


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


def test_cli_reports_the_theme_and_every_integration_piece(omarchy: SimpleNamespace, capsys) -> None:
    handle_omarchy_action(_args(), as_json=False)
    text = capsys.readouterr().out
    assert text.splitlines()[:4] == [
        "Omarchy theme: tokyo-night",
        "Mapped: ecn2-bath (dark)",
        "Reason: cool_dark_default",
        f"Source: {omarchy.state}",
    ]
    for line in (
        "Omarchy: 3.0.0",
        "Follow: off (ecn2-bath); kino theme omarchy --install turns it on",
        "Theme hook: not installed",
        "Launcher: not installed",
        "Skill: not linked",
        "Notices: omarchy notification send --app-name kinocut",
        f"Recordings: {omarchy.home / 'Videos'} (none yet)",
    ):
        assert line in text
    handle_omarchy_action(_args(json=True), as_json=True)
    payload = json.loads(capsys.readouterr().out)
    assert payload["detected"] is True and payload["theme_name"] == "tokyo-night"
    assert payload["integration"]["follow"]["hook"]["installed"] is False


def test_cli_report_without_omarchy_theme_state_keeps_the_old_answer(omarchy: SimpleNamespace, capsys) -> None:
    shutil.rmtree(omarchy.state)
    handle_omarchy_action(_args(), as_json=False)
    assert capsys.readouterr().out.splitlines()[0] == "Omarchy theme not detected; fallback is ecn2-bath (dark)."
    handle_omarchy_action(_args(json=True), as_json=True)
    payload = json.loads(capsys.readouterr().out)
    assert payload["detected"] is False and payload["fallback_system"] == "ecn2-bath"


def test_cli_install_and_remove_in_text_and_json(omarchy: SimpleNamespace, capsys) -> None:
    handle_omarchy_action(_args(install=True, dry_run=True), as_json=False)
    text = capsys.readouterr().out
    assert text.splitlines()[0] == f"Would write theme hook -> {on.hook_path(omarchy.home)}"
    assert "Would write skill link -> 6 agent skill directories" in text
    assert "Would switch the theme to follow Omarchy" in text and _ours(omarchy.home) == set()

    handle_omarchy_action(_args(install=True), as_json=False)
    text = capsys.readouterr().out
    assert "Wrote launcher entry -> " in text and " and its icon" in text
    assert "Theme: follows Omarchy (was ecn2-bath)" in text

    handle_omarchy_action(_args(install=True, json=True), as_json=True)
    payload = json.loads(capsys.readouterr().out)
    assert payload["dry_run"] is False and payload["follow"] == {"was": "omarchy", "now": "omarchy"}

    handle_omarchy_action(_args(remove=True), as_json=False)
    assert capsys.readouterr().out.strip() == (
        "Removed: theme hook, launcher entry and icon, skill links, live theme file\nTheme: back to ecn2-bath"
    )
    handle_omarchy_action(_args(remove=True), as_json=False)
    assert capsys.readouterr().out.strip() == "Removed: nothing of Kinocut's was installed"
    handle_omarchy_action(_args(remove=True, json=True), as_json=True)
    assert json.loads(capsys.readouterr().out) == {
        "dry_run": False,
        "hook": False,
        "launcher": 0,
        "skill": [],
        "live_theme": False,
        "follow": {"was": "ecn2-bath", "restored": None, "left": None},
    }


def test_cli_quiet_and_sync(omarchy: SimpleNamespace, capsys) -> None:
    handle_omarchy_action(_args(install=True, quiet=True), as_json=False)
    assert capsys.readouterr().out == "" and on.hook_status(omarchy.home, omarchy.which)["installed"]
    handle_omarchy_action(_args(sync=True), as_json=False)
    text = capsys.readouterr().out
    assert text.startswith("Live theme: ecn2-bath (dark) from tokyo-night -> ") and text.endswith(
        "omarchy-live-theme.js\n"
    )
    _set_theme(omarchy, "kanagawa")
    handle_omarchy_action(_args(sync=True, quiet=True), as_json=False)
    assert capsys.readouterr().out == ""
    assert _live_payload(omarchy.data)["system"] == "safelight-fixer"


def test_cli_install_and_remove_cannot_go_together(omarchy: SimpleNamespace) -> None:
    with pytest.raises(SystemExit) as exc:
        handle_omarchy_action(_args(install=True, remove=True), as_json=False)
    assert exc.value.code == 1


def test_cli_install_off_omarchy_is_refused(omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(on, "OMARCHY_SYSTEM_ROOT", omarchy.home / "no-omarchy")
    monkeypatch.delenv("OMARCHY_PATH")
    monkeypatch.setattr(on.shutil, "which", lambda name: None)
    with pytest.raises(MCPVideoError) as exc:
        handle_omarchy_action(_args(install=True), as_json=False)
    assert exc.value.code == "omarchy_not_found" and _ours(omarchy.home) == set()


def test_cli_theme_set_refreshes_the_live_file_for_open_pages(omarchy: SimpleNamespace, capsys) -> None:
    from kinocut.cli.handlers_theme import handle_theme_command

    assert handle_theme_command(_args(action="set", value="omarchy"), use_json=True)
    capsys.readouterr()
    assert _live_payload(omarchy.data)["system"] == "ecn2-bath"
    _set_theme(omarchy, "kanagawa")
    assert handle_theme_command(_args(action="set", value="omarchy"), use_json=True)
    capsys.readouterr()
    assert _live_payload(omarchy.data)["system"] == "safelight-fixer"


# ---------------------------------------------------------------- opening the bay on a clip


def test_link_media_links_the_clip_beside_the_page_and_replaces_its_own_links(tmp_path: Path) -> None:
    clip = tmp_path / "cut.mp4"
    clip.write_bytes(b"x")
    page_dir = tmp_path / "bay"
    page_dir.mkdir()
    keep = page_dir / "media.mp4"
    keep.write_bytes(b"user data")
    with pytest.raises(MCPVideoError) as exc:
        review_open.link_media(page_dir, str(clip))
    assert exc.value.code == "media_name_taken" and keep.read_bytes() == b"user data"
    keep.unlink()
    linked = review_open.link_media(page_dir, str(clip))
    assert (linked["name"], Path(linked["link"])) == ("media.mp4", page_dir / "media.mp4")
    assert (page_dir / "media.mp4").is_symlink()
    (tmp_path / "other.MOV").write_bytes(b"x")
    assert review_open.link_media(page_dir, str(tmp_path / "other.MOV"))["name"] == "media.mov"
    assert [p.name for p in page_dir.iterdir()] == ["media.mov"], "the earlier link is gone"
    review_open.clear_media(page_dir)
    assert list(page_dir.iterdir()) == []
    with pytest.raises(InputFileError):
        review_open.link_media(page_dir, str(tmp_path / "missing.mp4"))


def test_link_media_never_touches_links_it_did_not_make(tmp_path: Path) -> None:
    clip = tmp_path / "cut.mp4"
    clip.write_bytes(b"x")
    theirs = tmp_path / "someone-else.mp4"
    theirs.write_bytes(b"not kinocut's")
    page_dir = tmp_path / "bay"
    page_dir.mkdir()
    assert review_open.link_media(page_dir, str(clip))["name"] == "media.mp4"
    os.unlink(page_dir / "media.mp4")  # then the user retargets Kinocut's name at another file
    retargeted = page_dir / "media.mp4"
    retargeted.symlink_to(theirs)
    foreign = page_dir / "media.mov"
    foreign.symlink_to(theirs)  # a link of the user's own, in Kinocut's shape
    dangling = page_dir / "media"
    dangling.symlink_to(tmp_path / "deleted-elsewhere.mov")
    review_open.clear_media(page_dir)
    assert os.readlink(retargeted) == str(theirs), "a retargeted link is not Kinocut's any more"
    assert os.readlink(foreign) == str(theirs), "a link Kinocut never made stays"
    assert os.readlink(dangling) == str(tmp_path / "deleted-elsewhere.mov"), "a dangling link stays"
    with pytest.raises(MCPVideoError) as exc:
        review_open.link_media(page_dir, str(clip))
    assert exc.value.code == "media_name_taken" and os.readlink(retargeted) == str(theirs)


def test_open_page_hands_the_page_to_the_browser_only_with_a_desktop(tmp_path: Path, monkeypatch) -> None:
    page = tmp_path / "review.html"
    page.write_text("<html></html>", encoding="utf-8")
    calls: list[str] = []
    monkeypatch.setattr(review_open.webbrowser, "open", lambda url, new=0: calls.append(url) or True)
    monkeypatch.setattr(review_open.sys, "platform", "linux")
    for key in ("DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(key, raising=False)
    over_ssh = review_open.open_page(str(page), "media.mp4")
    assert over_ssh == {"html_path": str(page), "url": None, "opened": False} and calls == []
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    assert review_open.open_page(str(page), "media.mp4")["url"] == page.as_uri() + "?media=media.mp4"
    assert calls == [page.as_uri() + "?media=media.mp4"]
    assert review_open.open_page(str(page))["url"] == page.as_uri()

    # Windows names no display either: a session there is taken at its word until the browser refuses.
    monkeypatch.delenv("WAYLAND_DISPLAY")
    monkeypatch.setattr(review_open.sys, "platform", "win32")
    assert review_open.open_page(str(page))["opened"] is True

    def no_desktop(url: str, new: int = 0) -> bool:
        raise OSError("no desktop")

    monkeypatch.setattr(review_open.webbrowser, "open", no_desktop)
    assert review_open.open_page(str(page)) == {"html_path": str(page), "url": None, "opened": False}


def test_review_ui_cli_opens_the_bay_on_a_clip_and_on_the_latest_recording(
    omarchy: SimpleNamespace, monkeypatch, capsys
) -> None:
    from kinocut.__main__ import main
    from kinocut.cli.parser import build_fast_parser

    parsed = build_fast_parser("review-ui").parse_args(["review-ui", "--media", "clip.mp4"])
    assert (parsed.output_dir, parsed.media, parsed.open, parsed.latest_recording) == (None, "clip.mp4", False, False)
    clip = omarchy.home / "Videos" / "screenrecording-2026-12-27_09-00-00.mp4"
    clip.parent.mkdir()
    clip.write_bytes(b"x")
    monkeypatch.setenv("OMARCHY_SCREENRECORD_DIR", str(clip.parent))
    monkeypatch.setattr(
        review_open, "open_page", lambda html, media=None: {"opened": False, "url": None, "html_path": html}
    )
    monkeypatch.setattr(sys, "argv", ["kino", "review-ui", "--latest-recording"])
    main()
    bay = omarchy.data / "review"
    out = capsys.readouterr().out
    assert out.startswith(f"review ui → {bay / 'review.html'} · media → {clip}")
    assert (bay / "media.mp4").is_symlink()

    monkeypatch.setattr(sys, "argv", ["kino", "review-ui", "--media", str(clip), "--latest-recording"])
    with pytest.raises(SystemExit):
        main()
    shown = capsys.readouterr()
    assert "--media and --latest-recording cannot go together" in shown.out + shown.err

    monkeypatch.setattr(sys, "argv", ["kino", "review-ui", str(omarchy.home / "empty-bay")])
    main()
    assert "media →" not in capsys.readouterr().out and (omarchy.home / "empty-bay" / "review.html").is_file()

    # The launcher's call: the bay Kinocut keeps is rewritten on every launch, with the new clip.
    other = omarchy.home / "Videos" / "other clip.mp4"
    other.write_bytes(b"x")
    monkeypatch.setattr(sys, "argv", ["kino", "review-ui", "--open", "--media", str(other)])
    main()
    out = capsys.readouterr().out
    assert f"review ui → {bay / 'review.html'} · media → {other}" in out
    assert [p.name for p in bay.iterdir() if p.is_symlink()] == ["media.mp4"] and os.readlink(bay / "media.mp4") == str(
        other
    )
    monkeypatch.setattr(sys, "argv", ["kino", "review-ui", str(omarchy.home / "empty-bay")])
    with pytest.raises(SystemExit):
        main(), None
    capsys.readouterr()


def test_slow_cli_commands_post_a_notice_and_lookups_do_not(monkeypatch) -> None:
    from kinocut.__main__ import _notice_when_slow

    calls: list[tuple[str, float]] = []
    monkeypatch.setattr(on, "notice_when_slow", lambda command, seconds: calls.append((command, seconds)) and False)
    for quiet in ("theme", "doctor", "info", "review-ui", "edit-session", None):
        _notice_when_slow(SimpleNamespace(command=quiet, mcp=False), 60.0)
    _notice_when_slow(SimpleNamespace(command="render", mcp=True), 60.0)
    assert calls == []
    _notice_when_slow(SimpleNamespace(command="render", mcp=False), 12.5)
    assert calls == [("render", 12.5)]


def test_a_broken_notifier_never_fails_the_command_it_reports_on(monkeypatch) -> None:
    from kinocut.__main__ import _notice_when_slow

    def boom(command: str, seconds: float) -> bool:
        raise OSError("no desktop here")

    monkeypatch.setattr(on, "notice_when_slow", boom)
    _notice_when_slow(SimpleNamespace(command="render", mcp=False), 30.0)


@pytest.mark.skipif(shutil.which("bash") is None, reason="the installer is a Bash script")
def test_installer_hands_omarchy_integration_to_kino(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    kino = bin_dir / "kino"
    kino.write_text(
        '#!/bin/sh\nif [ "$3" = "--help" ]; then echo "  --install                hook Kinocut into Omarchy"; exit 0; fi\n'
        'echo "fake kino $*"\n',
        encoding="utf-8",
    )
    kino.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    installer = Path(__file__).resolve().parents[1] / "packaging" / "omarchy" / "install-omarchy.sh"
    env = {"HOME": str(home), "PATH": f"{bin_dir}:/usr/bin:/bin"}
    plain = subprocess.run(["bash", str(installer)], env=env, capture_output=True, text=True, timeout=60, check=False)
    assert plain.returncode == 0, plain.stderr
    assert "fake kino theme omarchy --install" in plain.stdout
    dry = subprocess.run(
        ["bash", str(installer), "--dry-run"], env=env, capture_output=True, text=True, timeout=60, check=False
    )
    assert dry.returncode == 0, dry.stderr
    assert "[dry-run] kino theme omarchy --install --dry-run" in dry.stdout and "fake kino" not in dry.stdout
    skipped = subprocess.run(
        ["bash", str(installer), "--skip-theme"], env=env, capture_output=True, text=True, timeout=60, check=False
    )
    assert skipped.returncode == 0 and "fake kino" not in skipped.stdout
