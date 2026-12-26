"""CLI handler for `kino theme`."""

from __future__ import annotations

import json
import sys
from typing import Any

from .. import film_chemistry_themes as fct
from ..validation_errors import rejected_value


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


def _payload(res: dict[str, Any], *, role: bool = False) -> dict[str, Any]:
    sp = fct.FILM_CHEMISTRY_SYSTEMS[res["system"]]
    keys = ("system", "polarity_preference", "resolved_polarity", "solid", "presence", "halation", "config_path")
    return {**{k: res[k] for k in keys}, "title": sp.title, **({"role_label": sp.role_label} if role else {})}


def _apply(args: Any, action: str, as_json: bool) -> None:
    raw = getattr(args, "value", None) or getattr(args, "system" if action == "set" else action, None)
    p, h = _opt(args)
    specs = {
        "set": (fct.normalize_theme_system, "system", "theme system", "silver-halide, ecn2-bath, or safelight-fixer"),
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
    saved = fct.save_theme_config(**kw)
    res = fct.resolve_active_theme(**{k: saved[k] for k in ("system", "polarity", "solid", "presence", "halation")})
    sp, st = fct.FILM_CHEMISTRY_SYSTEMS[saved["system"]], ("on" if saved["solid"] else "off")
    msgs = {
        "set": f"Set theme to {sp.code} {sp.title} ({saved['system']}) [{saved['polarity']}, solid={st}, presence={saved['presence']:.2f}, halation={saved['halation']:.2f}]",
        "mode": f"Set theme mode to {saved['polarity']} (resolved: {res['resolved_polarity']})",
        "solid": f"Set solid readability mode to {st}",
    }
    _emit(_payload(res), msgs[action], as_json)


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
        txt = f"Theme: {sp.code} {sp.title} ({r['system']})\nPolarity: {r['polarity_preference']} (resolved: {r['resolved_polarity']})\nSolid mode: {'on' if r['solid'] else 'off'}\nPresence: {r['presence']:.2f}  Halation: {r['halation']:.2f}\nChemistry: {sp.chemistry_note}\nConfig: {r['config_path']}"
        _emit(_payload(r, role=True), txt, as_json)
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
