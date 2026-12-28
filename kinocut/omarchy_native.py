"""Kinocut's side of Omarchy: follow its theme live, sit in its launcher and agent skills, notice, report.

The paths are Omarchy's own (read from its source at commit 412fc7b). The active theme lives in
``~/.local/state/omarchy/current/theme`` with its name beside it in ``theme.name``, and after every
switch Omarchy runs each script in ``~/.config/omarchy/hooks/theme-set.d/`` with the new name as
``$1``. A ``.desktop`` file in ``~/.local/share/applications`` is enough to appear in the launcher.

Every function takes ``home`` and a ``which`` lookup, so all of it can be exercised against a pretend home.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import film_chemistry_themes as fct
from . import omarchy_theme
from .defaults import DEFAULT_OMARCHY_NOTICE_MIN_SECONDS
from .errors import MCPVideoError
from .omarchy_notices import latest_recording, notices_enabled, notifier, recordings_dir, send_notice
from .omarchy_ownership import (
    LIVE_THEME_PROOF,
    _conflict_error,
    _refuse_foreign,
    _take_conflicts,
    atomic_write,
    changed_while_removing,
    escape_reason,
    exists as _exists,
    follow_plan,
    follow_was_path,
    identity,
    is_our_icon,
    is_our_link,
    is_our_live_theme,
    is_our_record,
    is_ours,
    name_taken_while_working,
    read_text,
    record_follow_was,
    require_contained,
    require_planned_identity,
    restore_follow,
    unlink_identity,
)
from .publication._ledger import record_symlink_identity

LIVE_THEME_FILENAME = "omarchy-live-theme.js"
HOOK_NAME = "kinocut"
HOOK_MARKER = "# kinocut-omarchy-theme-follow"
DESKTOP_ID = "kinocut-studio"
DESKTOP_MARKER = "X-Kinocut-Installed"
DESKTOP_OWNED_LINE = DESKTOP_MARKER + "=true"  # the whole line desktop_entry writes: the only proof of ownership
ICON_MARKER = "data-kinocut-installed"
ICON_OWNED_PAIR = ICON_MARKER + '="true"'  # the exact attribute launcher_icon writes; it sits inside a tag
SKILL_NAME = "kinocut"
# Where Omarchy's own skill linker puts a skill so every agent harness reads it.
SKILL_DIRECTORIES = (
    ".agents/skills",
    ".claude/skills",
    ".codex/skills",
    ".pi/agent/skills",
    ".gemini/config/skills",
    ".hermes/skills",
)
OMARCHY_SYSTEM_ROOT = Path("/usr/share/omarchy")
NOTICE_MIN_SECONDS = DEFAULT_OMARCHY_NOTICE_MIN_SECONDS

Which = Callable[[str], str | None]


def _kino_path(which: Which) -> str:
    kino = which("kino")
    if kino is None:
        raise MCPVideoError(
            "kino is not on PATH, so there is nothing to hook up; install Kinocut first",
            error_type="validation_error",
            code="kino_not_on_path",
        )
    return kino


# ---------------------------------------------------------------- live theme file


def live_theme_path() -> Path:
    """Beside ``theme.json``, so it moves with ``KINOCUT_DATA_DIR`` like every other Kinocut state file."""
    return fct.theme_config_path().parent / LIVE_THEME_FILENAME


def live_theme_source() -> str:
    """What a page polls: the live theme file as a ``file:`` URL.

    Empty unless the theme follows Omarchy and the file exists, so a page only ever polls something real.
    """
    if fct.resolve_active_theme().get("requested_system") != omarchy_theme.OMARCHY_SYSTEM_ID:
        return ""
    path = live_theme_path()
    return path.as_uri() if path.is_file() else ""


def write_live_theme() -> dict[str, Any]:
    """Record the theme Kinocut resolves right now, for pages that are already open."""
    resolved = fct.resolve_active_theme()
    payload = {
        "v": 1,
        "system": resolved["system"],
        "polarity": resolved["resolved_polarity"],
        "theme": (resolved.get("omarchy") or {}).get("theme_name") or None,
        "changed": int(time.time()),
    }
    path = live_theme_path()
    if _exists(path) and not is_our_live_theme(path):
        raise MCPVideoError(
            f"A live theme file of someone else's already sits at {path}; nothing was changed",
            error_type="validation_error",
            code="live_theme_name_taken",
        )
    body = LIVE_THEME_PROOF + json.dumps(payload, separators=(",", ":")) + ");\n"
    atomic_write(path, body, 0o600)
    return {**payload, "path": str(path)}


def refresh_live_theme() -> dict[str, Any] | None:
    """Keep the live theme file current, but only where it matters: following Omarchy, or already written."""
    following = fct.resolve_active_theme().get("requested_system") == omarchy_theme.OMARCHY_SYSTEM_ID
    if not following and not live_theme_path().is_file():
        return None
    return write_live_theme()


def remove_live_theme() -> bool:
    """Take the live theme file back. A file Kinocut cannot prove is its own is left and reported."""
    path = live_theme_path()
    if not _exists(path):
        return False
    judged = identity(path)
    if not is_our_live_theme(path):
        raise MCPVideoError(
            "The live theme file by this name was not written by Kinocut; it was left untouched",
            error_type="validation_error",
            code="live_theme_not_ours",
        )
    if not unlink_identity(path, judged):
        raise changed_while_removing("live theme file", "live_theme_not_ours")
    return True


# ---------------------------------------------------------------- theme-set hook


def hook_path(home: Path | None = None) -> Path:
    return (home or Path.home()) / ".config" / "omarchy" / "hooks" / "theme-set.d" / HOOK_NAME


def hook_script(kino: str) -> str:
    quoted = shlex.quote(kino)
    return (
        "#!/bin/sh\n"
        f"{HOOK_MARKER}\n"
        "# Omarchy runs this after each theme switch, so Kinocut re-reads the new theme for its open pages.\n"
        f"exec {quoted} theme omarchy --sync --quiet\n"
    )


def install_hook(home: Path | None = None, which: Which | None = None) -> Path:
    """Put Kinocut's script where Omarchy runs it after every theme switch."""
    path = hook_path(home)
    planned = identity(path)
    require_contained(path, home or Path.home(), where="~/.config/omarchy/hooks/theme-set.d/kinocut")
    if _exists(path) and not is_ours(path, HOOK_MARKER):
        raise MCPVideoError(
            "A different theme-set hook already uses this name; nothing was changed",
            error_type="validation_error",
            code="hook_name_taken",
        )
    require_planned_identity(path, planned, piece="theme hook", code="hook_name_taken")
    atomic_write(path, hook_script(_kino_path(which or shutil.which)), 0o755)
    return path


def remove_hook(home: Path | None = None) -> bool:
    """Remove Kinocut's hook. A file of someone else's by the same name is left alone and reported."""
    path = hook_path(home)
    if not _exists(path):
        return False
    judged = identity(path)
    if not is_ours(path, HOOK_MARKER):
        raise MCPVideoError(
            "The theme-set hook by this name was not installed by Kinocut; it was left untouched",
            error_type="validation_error",
            code="hook_not_ours",
        )
    require_contained(path, home or Path.home(), where="~/.config/omarchy/hooks/theme-set.d/kinocut")
    if not unlink_identity(path, judged):
        raise changed_while_removing("theme hook", "hook_not_ours")
    return True


def hook_status(home: Path | None = None, which: Which | None = None) -> dict[str, Any]:
    path = hook_path(home)
    ours = is_ours(path, HOOK_MARKER)
    current = False
    if ours:
        kino = (which or shutil.which)("kino")
        current = kino is not None and f"exec {shlex.quote(kino)} " in (read_text(path) or "")
    return {"installed": ours, "current": current, "path": str(path)}


# ---------------------------------------------------------------- launcher entry


def desktop_entry(kino: str) -> str:
    # %f lets a file manager hand a clip to the bay; it rides on the flag (--media=%f), so a launch
    # with no file never passes a bare --media: the field code is removed and the bay opens on its own.
    return "\n".join(
        [
            "[Desktop Entry]",
            "Type=Application",
            "Version=1.0",
            "Name=Kinocut Studio",
            "GenericName=Video review bay",
            "Comment=Review a cut in Kinocut's Edit Bay",
            f"Exec={shlex.quote(kino)} review-ui --open --media=%f",
            f"Icon={DESKTOP_ID}",
            "Terminal=false",
            "Categories=AudioVideo;Video;AudioVideoEditing;",
            "Keywords=kinocut;kino;video;edit;review;mcp;",
            DESKTOP_OWNED_LINE,
            "",
        ]
    )


_ICON_SWATCH = {"cyan": "#4fd6e4", "amber": "#e9c960", "magenta": "#e85682"}


def launcher_icon() -> str:
    """The Edit Bay crest as a standalone icon, with its colours written out for launchers."""
    svg = fct.get_lab_crest_svg("ecn2-bath", 512)
    for name, value in (
        ('class="kc-lab-crest" ', ""),
        (' aria-hidden="true"', ""),
        ("currentColor", "#eef4f8"),
    ):
        svg = svg.replace(name, value)
    svg = re.sub(r"var\(--kc-([a-z]+),\s*(#[0-9a-fA-F]{6})\)", lambda m: _ICON_SWATCH.get(m.group(1), m.group(2)), svg)
    svg = re.sub(r"var\(--kc-([a-z]+)\)", lambda m: _ICON_SWATCH.get(m.group(1), "#eef4f8"), svg)
    return svg.replace(
        ">", f' {ICON_OWNED_PAIR}><title>Kinocut</title><rect width="28" height="28" rx="6" fill="#030508"/>', 1
    )


def launcher_paths(home: Path | None = None) -> dict[str, Path]:
    base = home or Path.home()
    return {
        "entry": base / ".local" / "share" / "applications" / f"{DESKTOP_ID}.desktop",
        "icon": base / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps" / f"{DESKTOP_ID}.svg",
    }


def install_launcher(home: Path | None = None, which: Which | None = None) -> dict[str, Path]:
    """Write the launcher entry and its icon for this user. Files of someone else's by these names win."""
    home = home or Path.home()
    paths = launcher_paths(home)
    entry = desktop_entry(_kino_path(which or shutil.which))
    planned = {key: identity(paths[key]) for key in ("entry", "icon")}
    require_contained(paths["entry"], home, where="~/.local/share/applications/kinocut-studio.desktop")
    require_contained(paths["icon"], home, where="~/.local/share/icons/hicolor/scalable/apps/kinocut-studio.svg")
    _refuse_foreign(
        paths["entry"], DESKTOP_OWNED_LINE, "desktop entry", "entry_name_taken", "~/.local/share/applications"
    )
    _refuse_foreign(
        paths["icon"],
        ICON_OWNED_PAIR,
        "launcher icon",
        "icon_name_taken",
        "~/.local/share/icons/hicolor/scalable/apps",
        inline=True,
    )
    require_planned_identity(paths["entry"], planned["entry"], piece="desktop entry", code="entry_name_taken")
    atomic_write(paths["entry"], entry, 0o644)
    require_planned_identity(paths["icon"], planned["icon"], piece="launcher icon", code="icon_name_taken")
    atomic_write(paths["icon"], launcher_icon(), 0o644)
    return paths


def launcher_status(home: Path | None = None) -> dict[str, Any]:
    paths = launcher_paths(home)
    return {
        "installed": is_ours(paths["entry"], DESKTOP_OWNED_LINE),
        "icon": paths["icon"].is_file(),
        "path": str(paths["entry"]),
    }


def remove_launcher(home: Path | None = None) -> int:
    """Take the launcher entry and its icon out. A piece of someone else's is refused, never removed."""
    home = home or Path.home()
    paths = launcher_paths(home)
    removed = 0
    for key, marker, piece, code, where, inline in (
        (
            "entry",
            DESKTOP_OWNED_LINE,
            "desktop entry",
            "entry_not_ours",
            "~/.local/share/applications/kinocut-studio.desktop",
            False,
        ),
        (
            "icon",
            ICON_OWNED_PAIR,
            "launcher icon",
            "icon_not_ours",
            "~/.local/share/icons/hicolor/scalable/apps/kinocut-studio.svg",
            True,
        ),
    ):
        path = paths[key]
        if not _exists(path):
            continue
        judged = identity(path)
        if not (is_our_icon(path, marker) if inline else is_ours(path, marker)):
            raise MCPVideoError(
                f"The {piece} at {where} was not installed by Kinocut; it was left untouched",
                error_type="validation_error",
                code=code,
            )
        require_contained(path, home, where=where)
        if not unlink_identity(path, judged):
            raise changed_while_removing(piece, code)
        removed += 1
    return removed


# ---------------------------------------------------------------- agent skill


def skill_source() -> Path | None:
    """The packaged skill (wheel), or the checkout's own copy when Kinocut runs from source."""
    package = Path(__file__).resolve().parent
    for candidate in (package / "skills" / SKILL_NAME, package.parent / "skills" / SKILL_NAME):
        if (candidate / "SKILL.md").is_file():
            return candidate
    return None


def skill_directories(home: Path | None = None) -> list[Path]:
    """The directories Omarchy's own skill linker fills, plus each Hermes profile's."""
    home = home or Path.home()
    directories = [home / name for name in SKILL_DIRECTORIES]
    profiles = home / ".hermes" / "profiles"
    directories += sorted(path / "skills" for path in profiles.glob("*/") if (path / "skills").is_dir())
    return directories


def link_skill(home: Path | None = None, source: Path | None = None) -> dict[str, Any]:
    """Link the packaged skill the way Omarchy links its own. A folder of the user's own by that name wins."""
    source = source or skill_source()
    if source is None:
        raise MCPVideoError(
            "This Kinocut install does not carry the kinocut skill", error_type="processing_error", code="skill_missing"
        )
    planned = {str(directory / SKILL_NAME): identity(directory / SKILL_NAME) for directory in skill_directories(home)}
    plan = _plan_skill(home, source)
    for directory in skill_directories(home):
        require_contained(
            directory,
            home or Path.home(),
            leaf_is_directory=True,
            where="an agent skill directory such as ~/.agents/skills",
        )
        target = directory / SKILL_NAME
        if str(target) in plan["kept"]:
            continue
        directory.mkdir(parents=True, exist_ok=True)
        if planned[str(target)] is None:
            try:
                os.symlink(source.resolve(), target)  # a call that fails if anything took the name after the plan
            except FileExistsError:
                raise name_taken_while_working(target, "skill link", "skill_link_taken") from None
        else:
            require_planned_identity(target, planned[str(target)], piece="skill link", code="skill_link_taken")
            target.unlink()
            os.symlink(source.resolve(), target)
        try:
            made = os.lstat(target)  # the identity of the very link Kinocut made, taken first
            target_now = os.readlink(target)  # the name read second: what stands there now must be that link
        except OSError:  # gone, or a link of someone else's took the name between the creation and this look
            raise name_taken_while_working(target, "skill link", "skill_link_taken") from None
        if target_now != os.fspath(source.resolve()):
            raise name_taken_while_working(target, "skill link", "skill_link_taken")
        record_symlink_identity(str(target), made)  # that stat, never a second look at the name
    return {"source": str(source), "linked": plan["linked"], "kept": plan["kept"]}


def skill_status(home: Path | None = None) -> dict[str, Any]:
    source = skill_source()
    links = [str(d / SKILL_NAME) for d in skill_directories(home) if is_our_link(d / SKILL_NAME, source)]
    return {
        "available": source is not None,
        "linked": links,
        "path": str((home or Path.home()) / ".agents" / "skills" / SKILL_NAME),
    }


def unlink_skill(home: Path | None = None) -> list[str]:
    removed = []
    for directory in skill_directories(home):
        target = directory / SKILL_NAME
        if is_our_link(target, skill_source()):
            judged = identity(target)
            require_contained(
                directory,
                home or Path.home(),
                leaf_is_directory=True,
                where="an agent skill directory such as ~/.agents/skills",
            )
            if not unlink_identity(target, judged):
                raise changed_while_removing("skill link", "skill_link_taken")
            removed.append(str(target))
    return removed


# ---------------------------------------------------------------- notices


def notice_when_slow(
    command: str, seconds: float, *, which: Which | None = None, env: dict[str, str] | None = None
) -> bool:
    """Tell the desktop a long command finished, so nobody watches a terminal to learn it."""
    if seconds < NOTICE_MIN_SECONDS or not notices_enabled(env):
        return False
    return send_notice(f"Kinocut: {command} finished", f"{seconds:.0f} s", which=which)


# ---------------------------------------------------------------- detection


def is_omarchy(env: dict[str, str] | None = None, which: Which | None = None) -> bool:
    env = os.environ if env is None else env
    if (custom := env.get("OMARCHY_PATH", "").strip()) and Path(custom).is_dir():
        return True
    return OMARCHY_SYSTEM_ROOT.is_dir() or (which or shutil.which)("omarchy") is not None


def omarchy_version(env: dict[str, str] | None = None) -> str | None:
    env = os.environ if env is None else env
    text = read_text(Path(env.get("OMARCHY_PATH", "").strip() or OMARCHY_SYSTEM_ROOT) / "version")
    return text.strip().splitlines()[0] if text and text.strip() else None


# ---------------------------------------------------------------- what Kinocut refuses to touch


def install_conflicts(home: Path | None, *, hook: bool, launcher: bool, skill: bool) -> list[dict[str, str]]:
    """Every conflict an install would hit. The real run refuses on any of them; the dry run reports them."""
    home = home or Path.home()
    conflicts: list[dict[str, str]] = []
    if hook:
        conflicts += _take_conflicts(hook_path(home), HOOK_MARKER, "theme hook", "hook_name_taken", home)
    if launcher:
        paths = launcher_paths(home)
        conflicts += _take_conflicts(paths["entry"], DESKTOP_OWNED_LINE, "launcher entry", "entry_name_taken", home)
        conflicts += _take_conflicts(
            paths["icon"], ICON_OWNED_PAIR, "launcher icon", "icon_name_taken", home, inline=True
        )
    if skill:
        conflicts += [
            {
                "piece": "skill directory",
                "path": str(directory),
                "code": "path_escapes_home",
                "reason": reason,
            }
            for directory in skill_directories(home)
            if (reason := escape_reason(directory, home, leaf_is_directory=True)) is not None
        ]
    live = live_theme_path()  # the state files carry Kinocut's proof too: a symlink or a foreign file wins
    if _exists(live) and not is_our_live_theme(live):
        conflicts.append(
            {
                "piece": "live theme file",
                "path": str(live),
                "code": "live_theme_name_taken",
                "reason": "a live theme file of someone else's sits there",
            }
        )
    return conflicts


def remove_conflicts(home: Path | None = None) -> list[dict[str, str]]:
    """What ``--remove`` would refuse to touch: pieces of someone else's, and parents that leave the home."""
    home = home or Path.home()
    paths = launcher_paths(home)
    found = _take_conflicts(hook_path(home), HOOK_MARKER, "theme hook", "hook_not_ours", home)
    found += _take_conflicts(paths["entry"], DESKTOP_OWNED_LINE, "launcher entry", "entry_not_ours", home)
    found += _take_conflicts(paths["icon"], ICON_OWNED_PAIR, "launcher icon", "icon_not_ours", home, inline=True)
    live = live_theme_path()
    if _exists(live) and not is_our_live_theme(live):
        found.append(
            {
                "piece": "live theme file",
                "path": str(live),
                "code": "live_theme_not_ours",
                "reason": "a live theme file of someone else's sits there",
            }
        )
    record = follow_was_path()
    if _exists(record) and not is_our_record(record):
        found.append(
            {
                "piece": "previous-theme record",
                "path": str(record),
                "code": "follow_was_not_ours",
                "reason": "a previous-theme record of someone else's sits there",
            }
        )
    source = skill_source()
    for directory in skill_directories(home):
        target = directory / SKILL_NAME
        if (
            is_our_link(target, source)
            and (reason := escape_reason(directory, home, leaf_is_directory=True)) is not None
        ):
            found.append({"piece": "skill link", "path": str(target), "code": "path_escapes_home", "reason": reason})
    return found


def _plan_skill(home: Path | None, source: Path | None) -> dict[str, list[str]]:
    """The one plan the dry run and the run share: what Kinocut would link, and what it would leave."""
    plan: dict[str, list[str]] = {"linked": [], "kept": []}
    for directory in skill_directories(home):
        target = directory / SKILL_NAME
        key = "kept" if _exists(target) and not is_our_link(target, source) else "linked"
        plan[key].append(str(target))
    return plan


# ---------------------------------------------------------------- install, remove, report


def install(
    home: Path | None = None,
    which: Which | None = None,
    *,
    hook: bool = True,
    launcher: bool = True,
    skill: bool = True,
    follow: bool = True,
    dry_run: bool = False,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Hook Omarchy's theme switch, add the launcher entry, link the skill, and follow the Omarchy theme."""
    if not is_omarchy(env, which):
        raise MCPVideoError(
            "Kinocut found no Omarchy on this machine, so there is nothing to hook into",
            error_type="validation_error",
            code="omarchy_not_found",
        )
    conflicts = install_conflicts(home, hook=hook, launcher=launcher, skill=skill)
    if dry_run:
        return {
            "dry_run": True,
            "conflicts": conflicts,
            "hook": str(hook_path(home)) if hook else None,
            "launcher": {k: str(v) for k, v in launcher_paths(home).items()} if launcher else None,
            "skill": {"source": None, **_plan_skill(home, skill_source())} if skill else None,
            "follow": {"was": None, "now": omarchy_theme.OMARCHY_SYSTEM_ID} if follow else None,
        }
    if conflicts:
        raise _conflict_error("install", conflicts)
    done: dict[str, Any] = {"dry_run": False, "hook": None, "launcher": None, "skill": None, "follow": None}
    if hook:
        done["hook"] = str(install_hook(home, which))
    if launcher:
        done["launcher"] = {k: str(v) for k, v in install_launcher(home, which).items()}
    if skill:
        done["skill"] = link_skill(home)
    if follow:
        was = fct.load_theme_config()["system"]
        if was != omarchy_theme.OMARCHY_SYSTEM_ID:
            record_follow_was(was)
        done["follow"] = {"was": was, "now": fct.save_theme_config(system=omarchy_theme.OMARCHY_SYSTEM_ID)["system"]}
    done["live"] = write_live_theme()
    return done


def remove(home: Path | None = None, *, dry_run: bool = False) -> dict[str, Any]:
    """Take Kinocut out of Omarchy: hook, launcher entry, icon, skill links, the live theme file and following."""
    follow = follow_plan()
    if dry_run:
        entry = launcher_paths(home)["entry"]
        return {
            "dry_run": True,
            "conflicts": remove_conflicts(home),
            "hook": is_ours(hook_path(home), HOOK_MARKER),
            "launcher": is_ours(entry, DESKTOP_OWNED_LINE),
            "skill": skill_status(home)["linked"],
            "live_theme": is_our_live_theme(live_theme_path()),
            "follow": follow,
        }
    if conflicts := remove_conflicts(home):
        raise _conflict_error("remove", conflicts)
    return {
        "dry_run": False,
        "hook": remove_hook(home),
        "launcher": remove_launcher(home),
        "skill": unlink_skill(home),
        "live_theme": remove_live_theme(),
        "follow": restore_follow(follow),
    }


def omarchy_status(
    home: Path | None = None, env: dict[str, str] | None = None, which: Which | None = None
) -> dict[str, Any]:
    """Everything ``kino theme omarchy`` and ``kino doctor`` say about this machine."""
    resolved = fct.resolve_active_theme()
    recording = latest_recording(env, home)
    return {
        "detected": is_omarchy(env, which),
        "version": omarchy_version(env),
        "theme": omarchy_theme.detect_omarchy_theme(include_path=True),
        "follow": {
            "requested": resolved.get("requested_system") == omarchy_theme.OMARCHY_SYSTEM_ID,
            "system": resolved["system"],
            "hook": hook_status(home, which),
        },
        "launcher": launcher_status(home),
        "skill": skill_status(home),
        "notifier": notifier(which),
        "recordings": {
            "dir": str(recordings_dir(env, home)),
            "latest": str(recording) if recording else None,
        },
        "live_theme_path": str(live_theme_path()),
    }


def skill_count(count: int) -> str:
    """``3 agent skill directories``, for the two places that report it."""
    return f"{count} agent skill {'directory' if count == 1 else 'directories'}"


def _check(name: str, ok: bool, version: str, hint: str | None = None, **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "category": "omarchy",
        "required": False,
        "ok": ok,
        "path": None,
        "version": version if ok else None,
        "install_hint": None if ok else hint,
        **extra,
    }


def _theme_row(theme: dict[str, Any] | None) -> dict[str, Any]:
    if theme is None:
        return _check(
            "omarchy-theme",
            False,
            "",
            "No Omarchy theme state found; Kinocut uses Edit Bay (dark) until Omarchy sets a theme",
        )
    spec = fct.FILM_CHEMISTRY_SYSTEMS[theme["system"]]
    return _check(
        "omarchy-theme", True, f"{theme['theme_name']} → {spec.code} {spec.short_label} ({theme['polarity']})"
    )


def _integration_rows(status: dict[str, Any]) -> list[dict[str, Any]]:
    follow, hook = status["follow"], status["follow"]["hook"]
    launcher, skill = status["launcher"], status["skill"]
    install_hint = "kino theme omarchy --install"
    hint = (
        install_hint if not hook["installed"] else "the hook names a kino that moved; run kino theme omarchy --install"
    )
    send_command = status["notifier"]
    return [
        _check("omarchy", True, status["version"] or "version unknown"),
        _theme_row(status["theme"]),
        _check("omarchy-follow", follow["requested"], "follows the Omarchy theme", "kino theme set omarchy"),
        _check(
            "omarchy-hook",
            hook["installed"] and hook["current"],
            "theme switches refresh open pages",
            hint,
            detail=dict(hook),
        ),
        _check("omarchy-launcher", launcher["installed"], "Kinocut Studio", install_hint),
        _check(
            "omarchy-skill", bool(skill["linked"]), f"linked into {skill_count(len(skill['linked']))}", install_hint
        ),
        _check(
            "omarchy-notify",
            send_command is not None,
            " ".join(send_command or []),
            "no desktop notifier found; notices are skipped",
        ),
    ]


def _vaapi_row() -> dict[str, Any] | None:
    """Only where FFmpeg advertises VA-API at all: elsewhere the row would say nothing."""
    from .encoder_contract import _available_encoders_for_binary, probe_vaapi_device
    from .engine_runtime_utils import _ffmpeg

    try:
        ffmpeg_bin: str | None = _ffmpeg()
    except MCPVideoError:
        ffmpeg_bin = None
    advertised = _available_encoders_for_binary(ffmpeg_bin) if ffmpeg_bin else None
    if not (advertised and {"h264_vaapi", "hevc_vaapi"} & advertised):
        return None
    vaapi = probe_vaapi_device(ffmpeg_bin)
    return _check(
        "vaapi",
        vaapi["usable"],
        f"h264_vaapi encodes on {vaapi['node']}" if vaapi["usable"] else "",
        "FFmpeg lists VA-API encoders, but no render node here can encode with one; "
        "Kinocut skips h264_vaapi/hevc_vaapi and uses its fallback encoder",
        detail=vaapi,
    )


def doctor_checks(
    home: Path | None = None, env: dict[str, str] | None = None, which: Which | None = None
) -> list[dict[str, Any]]:
    """Rows for ``kino doctor``. Nothing outside Omarchy sees a single one of them."""
    if not is_omarchy(env, which):
        return []
    rows = _integration_rows(omarchy_status(home, env, which))
    if (vaapi := _vaapi_row()) is not None:
        rows.append(vaapi)
    return rows


__all__ = [
    "DESKTOP_ID",
    "HOOK_NAME",
    "ICON_MARKER",
    "LIVE_THEME_FILENAME",
    "SKILL_DIRECTORIES",
    "SKILL_NAME",
    "desktop_entry",
    "doctor_checks",
    "hook_path",
    "hook_script",
    "hook_status",
    "install",
    "install_conflicts",
    "install_hook",
    "install_launcher",
    "is_omarchy",
    "latest_recording",
    "launcher_icon",
    "launcher_paths",
    "launcher_status",
    "link_skill",
    "live_theme_path",
    "live_theme_source",
    "notice_when_slow",
    "notices_enabled",
    "notifier",
    "omarchy_status",
    "omarchy_version",
    "recordings_dir",
    "refresh_live_theme",
    "remove",
    "remove_conflicts",
    "remove_hook",
    "remove_launcher",
    "remove_live_theme",
    "send_notice",
    "skill_count",
    "skill_directories",
    "skill_source",
    "skill_status",
    "unlink_skill",
    "write_live_theme",
]
