"""CLI handler for `kino theme`."""

from __future__ import annotations

import json
import sys
from typing import Any

from .. import film_chemistry_themes as fct
from .. import omarchy_native, omarchy_theme
from ..validation_errors import rejected_value
from .handlers_omarchy import handle_omarchy_action


def _fail(msg: str) -> None:
    print(msg, file=sys.stderr)
    raise SystemExit(1)


def _opt(args: Any) -> tuple[float | None, float | None]:
    rp, rh = getattr(args, "presence", None), getattr(args, "halation", None)
    p = fct.normalize_presence(rp) if rp is not None else None
    h = fct.normalize_halation(rh) if rh is not None else None
    if rp is not None and p is None:
        _fail(
            f"Invalid --presence {rejected_value(rp)}. Expected value in {fct.MIN_PRESENCE:.2f}..{fct.MAX_PRESENCE:.2f}."
        )
    if rh is not None and h is None:
        _fail(
            f"Invalid --halation {rejected_value(rh)}. Expected value in {fct.MIN_HALATION:.2f}..{fct.MAX_HALATION:.2f}."
        )
    return p, h


def _emit(payload: Any, text: str, as_json: bool) -> None:
    print(json.dumps(payload, indent=2) if as_json else text)


def _norm_set_system(raw: object) -> str | None:
    if omarchy_theme.is_omarchy_request(raw):
        return omarchy_theme.OMARCHY_SYSTEM_ID
    return fct.normalize_theme_system(raw)


def _payload(res: dict[str, Any], *, role: bool = False) -> dict[str, Any]:
    sp = fct.FILM_CHEMISTRY_SYSTEMS[res["system"]]
    keys = ("system", "polarity_preference", "resolved_polarity", "solid", "presence", "halation", "config_path")
    extra: dict[str, Any] = {"role_label": sp.role_label} if role else {}
    if res.get("requested_system") == omarchy_theme.OMARCHY_SYSTEM_ID:
        extra["requested_system"] = omarchy_theme.OMARCHY_SYSTEM_ID
        extra["omarchy"] = res.get("omarchy")
    return {**{k: res[k] for k in keys}, "title": sp.title, **extra}


def _apply(args: Any, action: str, as_json: bool) -> None:
    raw = getattr(args, "value", None) or getattr(args, "system" if action == "set" else action, None)
    p, h = _opt(args)
    specs = {
        "set": (
            _norm_set_system,
            "system",
            "theme system",
            "silver-halide, ecn2-bath, safelight-fixer, or omarchy",
        ),
        "mode": (fct.normalize_polarity_pref, "polarity", "polarity mode", "light, dark, or auto"),
        "solid": (fct.normalize_solid_flag, "solid", "solid mode", "on or off"),
    }
    norm, key, label, exp = specs[action]
    if (val := norm(raw)) is None:
        _fail(f"Invalid {label} {rejected_value(raw)}. Expected: {exp}.")
    kw: dict[str, Any] = {key: val, "presence": p, "halation": h}
    if action == "set":
        m, s = getattr(args, "mode", None), getattr(args, "solid", None)
        kw["polarity"] = fct.normalize_polarity_pref(m) if m is not None else None
        kw["solid"] = fct.normalize_solid_flag(s) if s is not None else None
    conflicts = omarchy_native.live_theme_write_conflicts()
    if conflicts:  # checked before the configuration is saved, so the refusal stays true
        raise omarchy_native.live_theme_write_refusal(conflicts)
    dry = bool(getattr(args, "dry_run", False))
    if dry:  # the merge the save would perform, computed without writing anything
        saved = {**fct.load_theme_config(), **{k: v for k, v in kw.items() if v is not None}}
    else:
        saved = fct.save_theme_config(**kw)
        omarchy_native.refresh_live_theme()
    res = fct.resolve_active_theme(**{k: saved[k] for k in ("system", "polarity", "solid", "presence", "halation")})
    sp, st = fct.FILM_CHEMISTRY_SYSTEMS[res["system"]], ("on" if saved["solid"] else "off")
    sys_disp = f"omarchy -> {res['system']}" if saved["system"] == omarchy_theme.OMARCHY_SYSTEM_ID else saved["system"]
    verb = "Would set" if dry else "Set"
    msgs = {
        "set": f"{verb} theme to {sp.code} {sp.title} ({sys_disp}) [{saved['polarity']}, solid={st}, presence={saved['presence']:.2f}, halation={saved['halation']:.2f}]",
        "mode": f"{verb} theme mode to {saved['polarity']} (resolved: {res['resolved_polarity']})",
        "solid": f"{verb} solid readability mode to {st}",
    }
    payload = _payload(res)
    if dry:
        payload["dry_run"] = True
    _emit(payload, msgs[action], as_json)


def handle_theme_command(args: Any, *, use_json: bool) -> bool:
    if getattr(args, "command", None) != "theme":
        return False
    action, as_json = (
        (getattr(args, "action", None) or "status").lower(),
        bool(use_json or getattr(args, "json", False)),
    )
    if action == "list":
        fs = (
            "id",
            "code",
            "title",
            "role_label",
            "chemistry_note",
            "chemistry_formula",
            "default_polarity",
            "radius_panel_px",
            "radius_control_px",
        )
        rows = [
            {**{f: getattr(s, f) for f in fs}, "fonts": s.font_stack_summary} for s in fct.FILM_CHEMISTRY_SYSTEM_LIST
        ]
        _emit(
            rows,
            "\n".join(
                f"{r['code']}  {r['id']:<16}  {r['title']:<16}  default:{r['default_polarity']:<5}  r={r['radius_panel_px']}px  {r['fonts']}"
                for r in rows
            ),
            as_json,
        )
    elif action == "status":
        r = fct.resolve_active_theme()
        sp = r["spec"]
        om_line = (
            f"\nFollow: omarchy ({r['omarchy']['theme_name']} -> {r['system']}/{r['resolved_polarity']})"
            if r.get("requested_system") == omarchy_theme.OMARCHY_SYSTEM_ID and r.get("omarchy")
            else (
                "\nFollow: omarchy (not detected; fallback active)"
                if r.get("requested_system") == omarchy_theme.OMARCHY_SYSTEM_ID
                else ""
            )
        )
        txt = f"Theme: {sp.code} {sp.title} ({r['system']}){om_line}\nPolarity: {r['polarity_preference']} (resolved: {r['resolved_polarity']})\nSolid mode: {'on' if r['solid'] else 'off'}\nPresence: {r['presence']:.2f}  Halation: {r['halation']:.2f}\nChemistry: {sp.chemistry_note}\nConfig: {r['config_path']}"
        _emit(_payload(r, role=True), txt, as_json)
    elif action == "omarchy":
        handle_omarchy_action(args, as_json)
    elif action in {"set", "mode", "solid"}:
        _apply(args, action, as_json)
    elif action == "css":
        p, h = _opt(args)
        r = fct.resolve_active_theme(
            system=getattr(args, "system", None) or getattr(args, "value", None),
            polarity=getattr(args, "mode", None),
            solid=getattr(args, "solid", None),
            presence=p,
            halation=h,
        )
        print(
            fct.build_film_chemistry_root_css(
                r["system"], r["resolved_polarity"], presence=r["presence"], halation=r["halation"]
            )
        )
    else:
        _fail(f"Unknown theme action {rejected_value(action)}.")
    return True
