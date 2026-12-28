"""CLI handler for `kino theme omarchy`: report, follow live, install into Omarchy, remove."""

from __future__ import annotations

import json
import sys
from typing import Any

from .. import film_chemistry_themes as fct
from .. import omarchy_native, omarchy_theme
from ..omarchy_native import skill_count

INSTALL_HINT = "kino theme omarchy --install"


def _fail(msg: str) -> None:
    print(msg, file=sys.stderr)
    raise SystemExit(1)


def _emit(payload: Any, text: str, as_json: bool) -> None:
    print(json.dumps(payload, indent=2) if as_json else text)


def _flag(args: Any, name: str) -> bool:
    return bool(getattr(args, name, False))


def _integration_lines(status: dict[str, Any]) -> list[str]:
    follow, hook = status["follow"], status["follow"]["hook"]
    launcher, skill, recordings = status["launcher"], status["skill"], status["recordings"]
    if hook["installed"] and not hook["current"]:
        hook_line = "Theme hook: installed, but it names a kino that has moved; run " + INSTALL_HINT
    else:
        hook_line = "Theme hook: installed" if hook["installed"] else "Theme hook: not installed"
    return [
        f"Omarchy: {status['version'] or 'version unknown'}",
        (
            f"Follow: on (omarchy -> {follow['system']})"
            if follow["requested"]
            else f"Follow: off ({follow['system']}); {INSTALL_HINT} turns it on"
        ),
        hook_line,
        "Launcher: Kinocut Studio installed" if launcher["installed"] else "Launcher: not installed",
        f"Skill: linked into {skill_count(len(skill['linked']))}" if skill["linked"] else "Skill: not linked",
        f"Notices: {' '.join(status['notifier'])}"
        if status["notifier"]
        else "Notices: no desktop notifier found (skipped)",
        f"Recordings: {recordings['dir']} ({'latest: ' + recordings['latest'] if recordings['latest'] else 'none yet'})",
    ]


def _report(as_json: bool) -> None:
    detected = omarchy_theme.detect_omarchy_theme(include_path=True)
    status = omarchy_native.omarchy_status()
    if detected is None:
        fb_sys, fb_pol = fct.DEFAULT_FILM_CHEMISTRY_SYSTEM, "dark"
        payload: dict[str, Any] = {"detected": False, "fallback_system": fb_sys, "fallback_polarity": fb_pol}
        text = f"Omarchy theme not detected; fallback is {fb_sys} ({fb_pol})."
    else:
        payload = {**detected, "detected": True}
        text = (
            f"Omarchy theme: {detected['theme_name']}\n"
            f"Mapped: {detected['system']} ({detected['polarity']})\n"
            f"Reason: {detected['reason']}\n"
            f"Source: {detected['source_dir']}"
        )
    if status["detected"]:
        payload["integration"] = status
        text += "\n" + "\n".join(_integration_lines(status))
    _emit(payload, text, as_json)


def _sync(args: Any, as_json: bool) -> None:
    dry = _flag(args, "dry_run")
    live = omarchy_native.write_live_theme(dry_run=dry)
    if _flag(args, "quiet"):
        return
    conflicts = live.get("conflicts") or []
    if dry and conflicts:  # the dry run prints exactly the refusal the real sync raises
        _emit(live, "\n".join(f"Would refuse: {c['piece']} at {c['path']} ({c['reason']})" for c in conflicts), as_json)
        return
    verb = "Would write live theme" if dry else "Live theme"
    _emit(
        live,
        f"{verb}: {live['system']} ({live['polarity']}) from {live['theme'] or 'no Omarchy theme'} -> {live['path']}",
        as_json,
    )


def _install(args: Any, as_json: bool) -> None:
    done = omarchy_native.install(
        hook=not _flag(args, "no_hook"),
        launcher=not _flag(args, "no_launcher"),
        skill=not _flag(args, "no_skill"),
        follow=not _flag(args, "no_follow"),
        dry_run=_flag(args, "dry_run"),
    )
    if _flag(args, "quiet"):
        return
    verb = "Would write" if done["dry_run"] else "Wrote"
    skill = done.get("skill") or {}
    lines = []
    for conflict in done.get("conflicts") or []:
        lines.append(f"Would refuse: {conflict['piece']} at {conflict['path']} ({conflict['reason']})")
    if done["dry_run"] and lines:  # the dry run stops at its refusals: the real run would write nothing
        _emit(done, "\n".join(lines), as_json)
        return
    if done.get("hook"):
        lines.append(f"{verb} theme hook -> {done['hook']}")
    if done.get("launcher"):
        lines.append(f"{verb} launcher entry -> {done['launcher']['entry']} and its icon")
    if skill:
        lines.append(f"{verb} skill link -> {skill_count(len(skill['linked']))}")
        if skill.get("kept"):
            lines.append(f"Kept a skill folder of your own at: {', '.join(skill['kept'])}")
    if done.get("follow"):
        was = done["follow"].get("was") if isinstance(done["follow"], dict) else None
        lines.append(
            "Would switch the theme to follow Omarchy" if done["dry_run"] else f"Theme: follows Omarchy (was {was})"
        )
    if done.get("live"):  # every install ends with the live theme write; the dry run names it too
        lines.append(f"{verb} live theme -> {done['live']['path']}")
    _emit(done, "\n".join(lines) or "Nothing to do.", as_json)


def _remove(args: Any, as_json: bool) -> None:
    gone = omarchy_native.remove(dry_run=_flag(args, "dry_run"))
    if _flag(args, "quiet"):
        return
    lines = [f"Would refuse: {c['piece']} at {c['path']} ({c['reason']})" for c in gone.get("conflicts") or []]
    if gone["dry_run"] and lines:  # the dry run stops at its refusals: the real run would remove nothing
        _emit(gone, "\n".join(lines), as_json)
        return
    names = {
        "hook": "theme hook",
        "launcher": "launcher entry and icon",
        "skill": "skill links",
        "live_theme": "live theme file",
    }
    if gone["dry_run"]:  # the dry run reports each piece on its own, the icon included
        names = {
            "hook": "theme hook",
            "launcher": "launcher entry",
            "icon": "launcher icon",
            "skill": "skill links",
            "live_theme": "live theme file",
        }
    present = [label for key, label in names.items() if gone.get(key)]
    if gone["dry_run"]:
        lines.append("Would remove: " + (", ".join(present) if present else "nothing"))
    else:
        lines.append("Removed: " + (", ".join(present) if present else "nothing of Kinocut's was installed"))
    follow = gone.get("follow") or {}
    if follow.get("restored"):
        lines.append(f"Theme: back to {follow['restored']}")
    elif follow.get("left"):
        lines.append(f"Theme: {follow['left']}")
    _emit(gone, "\n".join(lines), as_json)


def handle_omarchy_action(args: Any, as_json: bool) -> None:
    if _flag(args, "install") and _flag(args, "remove"):
        _fail("--install and --remove cannot go together.")
    if _flag(args, "install"):
        _install(args, as_json)
    elif _flag(args, "remove"):
        _remove(args, as_json)
    elif _flag(args, "sync"):
        _sync(args, as_json)
    else:
        _report(as_json)
