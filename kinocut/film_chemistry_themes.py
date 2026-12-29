"""Kinocut Darkroom Film-Chemistry theme engine, optical volume, contrast & CSS builders."""

from __future__ import annotations

import base64
import contextlib
import html
import json
import math
import os
import tempfile
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from . import film_chemistry_palettes as _pal
from . import omarchy_theme as _omarchy
from .data_dirs import crush_home, make_directory
from .film_chemistry_palettes import (
    DEFAULT_FILM_CHEMISTRY_SYSTEM,
    DEFAULT_HALATION,
    DEFAULT_POLARITY_PREF,
    DEFAULT_PRESENCE,
    DEPTH_LEVELS,
    DEPTH_SPECS,
    GRAIN_SVG_URI,
    MAX_HALATION,
    MAX_PRESENCE,
    MIN_HALATION,
    MIN_PRESENCE,
    THEME_SYSTEM_IDS,
    VALID_POLARITIES,
    VALID_POLARITY_PREFS,
    DepthSpec,
    PlateCone,
    PlateSpec,
    ThemePolarity,
    ThemePolarityPref,
    ThemeSystemId,
)

_SYSTEM_ALIASES: dict[str, ThemeSystemId] = {
    a: sid
    for sid, ns in (
        ("silver-halide", "silver-halide silver halide d76 calcite spar 01"),
        ("ecn2-bath", "ecn2-bath ecn2 ecn-2 remjet edit-bay basalt bay 02"),
        ("safelight-fixer", "safelight-fixer safelight fixer hypo finishing 03"),
    )
    for a in ns.split()
}


@dataclass(frozen=True)
class FilmChemistryTokens:
    bg_void: str
    bg_shell: str
    bg_deep: str
    surface_1: str
    surface_2: str
    surface_3: str
    slab_1: tuple[str, str]
    slab_2: tuple[str, str]
    slab_3: tuple[str, str]
    film_hex: str
    film_alpha: float
    film_oklch: str
    film_blur_px: int
    film_blur_pending_px: int
    text: str
    muted: str
    dim: str
    accent: str
    action: str
    action_hi: str
    action_ink: str
    ok_bg: str
    ok_fg: str
    warn_bg: str
    warn_fg: str
    err_bg: str
    err_fg: str
    line: str
    line_strong: str
    rabbet_shadow: str
    collar_bottom_accent: str
    weave_bg: str
    emission_hue: int
    sheen_hue: int
    sheen_strength: float
    swatches: tuple[str, str, str]
    cyan: str
    amber: str
    magenta: str
    mint: str


@dataclass(frozen=True)
class FilmChemistrySystem:
    id: ThemeSystemId
    code: str
    short_label: str
    title: str
    role_label: str
    chemistry_note: str
    chemistry_formula: str
    default_polarity: ThemePolarity
    radius_panel_px: int
    radius_control_px: int
    light_angle_deg: int
    font_display: str
    font_body: str
    font_mono: str
    font_stack_summary: str
    crest_svg_path: str
    modes: dict[ThemePolarity, FilmChemistryTokens]


def _svg_uri(body: str, w: int, h: int, *, vb: str | None = None) -> str:
    dims = f"viewBox='{vb}'" if vb else f"width='{w}' height='{h}'"
    return f"url(\"data:image/svg+xml,%3Csvg xmlns='{_pal.SVG_NS_ENC}' {dims} fill='none'%3E{body}%3C/svg%3E\")"


def _rgb(c: str) -> tuple[int, int, int]:
    h = c.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _rgb3(rgb: tuple[int, int, int]) -> str:
    return f"{rgb[0]} {rgb[1]} {rgb[2]}"


def _hex(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def _comp(fg: tuple[int, int, int], a: float, bg: tuple[int, int, int]) -> tuple[int, int, int]:
    return (round(fg[0] * a + bg[0] * (1 - a)), round(fg[1] * a + bg[1] * (1 - a)), round(fg[2] * a + bg[2] * (1 - a)))


def _luma(rgb: tuple[int, int, int]) -> float:
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def relative_luminance(color: str) -> float:
    cs = [c / 255.0 for c in _rgb(color)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in cs]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def avg_luma_255(color: str) -> float:
    return _luma(_rgb(color))


def composite_hex(fg_hex: str, alpha: float, bg_hex: str) -> str:
    return _hex(_comp(_rgb(fg_hex), alpha, _rgb(bg_hex)))


def contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    hi, lo = sorted((relative_luminance(fg_hex), relative_luminance(bg_hex)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _weave_uri(sid: ThemeSystemId, stroke: str, op: float) -> str:
    c, op2 = stroke.lstrip("#"), round(op * 0.6, 3)
    if sid == "silver-halide":
        return _svg_uri(
            f"%3Cg stroke='%23{c}' stroke-width='.6'%3E%3Crect x='2' y='4' width='4' height='5' rx='1' stroke-opacity='{op}'/%3E%3Crect x='2' y='15' width='4' height='5' rx='1' stroke-opacity='{op}'/%3E%3Cpath d='M0 12H24' stroke-opacity='{op2}' stroke-width='.5' stroke-dasharray='2 2'/%3E%3C/g%3E",
            24,
            24,
        )
    if sid == "ecn2-bath":
        return _svg_uri(
            f"%3Cg stroke='%23{c}'%3E%3Cpath d='M0 12Q12 6 24 12T48 12' stroke-opacity='{op}' stroke-width='.6'/%3E%3Cpath d='M0 20Q12 15 24 20T48 20' stroke-opacity='{op2}' stroke-width='.5'/%3E%3C/g%3E",
            48,
            24,
        )
    return _svg_uri(
        f"%3Cpath d='M0 15.5H32M8 12V15.5M16 10V15.5M24 12V15.5' stroke='%23{c}' stroke-opacity='{op}' stroke-width='.6'/%3E",
        32,
        16,
    )


def _corner_uri(sid: ThemeSystemId, col_hex: str, op: float, pin_hex: str = "") -> str:
    col, pin = col_hex.lstrip("#"), pin_hex.lstrip("#")
    paths = {
        "silver-halide": (
            "M1 14V1h13M4.5 1v3.5M1 4.5h3.5M31 14V1H18M27.5 1v3.5M31 4.5h-3.5M1 18v13h13M4.5 31v-3.5M1 27.5h3.5M31 18v13H18M27.5 31v-3.5M31 27.5h-3.5",
            "",
        ),
        "ecn2-bath": (
            "M1 13Q1 1 13 1M4.2 12.5Q4.2 4.2 12.5 4.2M31 13Q31 1 19 1M27.8 12.5Q27.8 4.2 19.5 4.2M1 19Q1 31 13 31M4.2 19.5Q4.2 27.8 12.5 27.8M31 19Q31 31 19 31M27.8 19.5Q27.8 27.8 19.5 27.8",
            "",
        ),
        "safelight-fixer": (
            "M1 13V7l6-6h6M31 13V7l-6-6h-6M1 19v6l6 6h6M31 19v6l-6 6h-6",
            "".join(
                f"%3Ccircle cx='{x}' cy='{y}' r='1.5' fill='%23{pin}'/%3E"
                for x, y in ((5, 5), (27, 5), (5, 27), (27, 27))
            ),
        ),
    }
    d, dots = paths[sid]
    return _svg_uri(f"%3Cpath d='{d}' stroke='%23{col}' stroke-opacity='{op}' stroke-width='1.1'/%3E{dots}", 32, 32)


def _thumb_uri(sid: ThemeSystemId, bg_hex: str, st_hex: str, acc_hex: str = "") -> str:
    bg, st, acc = bg_hex.lstrip("#"), st_hex.lstrip("#"), acc_hex.lstrip("#")
    body = (
        f"%3Ccircle cx='11' cy='11' r='7' fill='%23{bg}' stroke='%23{st}' stroke-width='1.5'/%3E"
        f"%3Ccircle cx='11' cy='11' r='2.4' fill='%23{acc}'/%3E"
    )
    return _svg_uri(body, 22, 22, vb="0 0 22 22")


def _build_tokens(sid: ThemeSystemId, pol: ThemePolarity, r: dict[str, Any]) -> FilmChemistryTokens:
    bg, surf, ink, ctrl, sem, sw, sig = (r[k].split() for k in ("bg", "surf", "ink", "ctrl", "sem", "sw", "sig"))
    dk, ec = pol == "dark", sid == "ecn2-bath"
    hi_h, lo_h, hi_a, lo_a = (ink[0], "#000000", 0.025, 0.24) if dk else ("#ffffff", bg[2], 0.38, 0.22)
    slabs = [(composite_hex(hi_h, hi_a, s), composite_hex(lo_h, lo_a, s)) for s in surf]
    acc_t = _rgb3(_rgb(ctrl[0]))
    hi_r = _rgb3(_comp(_rgb(ctrl[0]), 0.35, (255, 255, 255))) if dk else "255 252 248"
    bot = f"rgb({acc_t}/{0.44 if dk else 0.3})" if ec else ("rgb(0 0 0/.5)" if dk else f"rgb({acc_t}/.15)")
    sh = f"rgb({_rgb3(_comp(_rgb(bg[2]), 0.5, (0, 0, 0)))}/{0.52 if dk else 0.11})"
    rabbet = f"inset 0 1px 0 rgb({hi_r}/{0.18 if dk else 0.78}),inset 0 -{3 if ec else 1}px 0 {bot},0 0 0 1px rgb({acc_t}/.14),0 {14 if dk else 10}px {32 if dk else 26}px {sh}"
    collar = ctrl[1] if (ec and dk) else (ctrl[0] if ec else f"rgb({acc_t}/{0.42 if dk else 0.36})")
    ln, lns = f"rgb({acc_t}/{0.18 if dk else 0.2})", f"rgb({acc_t}/{0.3 if dk else 0.34})"
    args = (
        *bg,
        *surf,
        *slabs,
        *r["film"],
        _pal.FILM_BLUR_PX,
        _pal.FILM_BLUR_PENDING_PX,
        *ink,
        *ctrl,
        *sem,
        ln,
        lns,
        rabbet,
        collar,
        _weave_uri(sid, ctrl[0], r["w"]),
        *r["h"],
        tuple(sw),
        *sig,
    )
    return FilmChemistryTokens(*args)


def _build_plate(sid: ThemeSystemId, pol: ThemePolarity, angle: int, r: dict[str, Any]) -> PlateSpec:
    base, tints = tuple(r["base"]), tuple(tuple(t) for t in r["tints"])
    cones = tuple(PlateCone(c[0], c[1], tuple(c[2]), c[3], c[4]) for c in r["cones"])
    dk, ec, (pat, cor, th) = pol == "dark", sid == "ecn2-bath", (r["pat"], r["corner"], r["thumb"])
    hi_r = _comp(_rgb(pat[0]), 0.45, (255, 255, 255)) if dk else (255, 253, 250)
    acc_r, mid_r = _rgb(cor[2] or pat[0]), _rgb(r["mid"])
    m_top = f"rgb({_rgb3(hi_r)}/{0.54 if dk else 0.96})"
    m_bot = (
        f"rgb({_rgb3(acc_r)}/{0.38 if dk else 0.30})"
        if ec
        else (f"rgb({_rgb3(mid_r)}/0.16)" if dk else f"rgb({_rgb3(acc_r)}/0.14)")
    )
    b_sh = "0 18px 46px rgb(0 0 0/0.34)" if dk else "0 12px 32px rgb(15 23 42/0.08)"
    sunk = f"inset 0 2px {7 if dk else 6}px rgb(0 0 0/{0.46 if dk else 0.12}),inset 0 -1px 0 rgb({_rgb3(hi_r)}/{0.16 if dk else 0.70})"
    pipe = f"linear-gradient({angle}deg,rgb({_rgb3(hi_r)}/{0.42 if dk else 0.82}) 0%,rgb({_rgb3(mid_r)}/{0.28 if dk else 0.34}) 48%,rgb({_rgb3(acc_r)}/{0.50 if dk else 0.40}) 100%)"
    return PlateSpec(
        base,
        tints[0],
        tints[1],
        cones,
        "none",
        _corner_uri(sid, *cor),
        _thumb_uri(sid, *th),
        pipe,
        "transparent",
        b_sh,
        m_top,
        m_bot,
        sunk,
        r["collar"],
        _rgb(pat[0]),
        0.0,
        r["kind"],
    )


_META_LIST: list[dict[str, Any]] = json.loads(_pal.SYSTEM_META_JSON)
_TOK_MAP: dict[str, dict[str, Any]] = json.loads(_pal.PALETTE_DATA_JSON)
_PL_MAP: dict[str, dict[str, Any]] = json.loads(_pal.PLATE_DATA_JSON)
_MKEYS = (
    "id",
    "code",
    "short",
    "title",
    "role",
    "note",
    "formula",
    "default_pol",
    "r_panel",
    "r_ctrl",
    "angle",
    "font_d",
)
FILM_CHEMISTRY_SYSTEMS: dict[ThemeSystemId, FilmChemistrySystem] = {
    m["id"]: FilmChemistrySystem(
        *(m[k] for k in _MKEYS),
        _pal.FONT_BODY,
        _pal.FONT_MONO,
        m["fonts"],
        m["crest"],
        {p: _build_tokens(m["id"], p, _TOK_MAP[f"{m['id']}:{p}"]) for p in VALID_POLARITIES},
    )
    for m in _META_LIST
}
FILM_CHEMISTRY_SYSTEM_LIST: tuple[FilmChemistrySystem, ...] = tuple(FILM_CHEMISTRY_SYSTEMS[s] for s in THEME_SYSTEM_IDS)
_PLATE_SPECS: dict[tuple[ThemeSystemId, ThemePolarity], PlateSpec] = {
    (m["id"], p): _build_plate(m["id"], p, m["angle"], _PL_MAP[f"{m['id']}:{p}"])
    for m in _META_LIST
    for p in VALID_POLARITIES
}


def _norm_bounded(raw: object, lo: float, hi: float) -> float | None:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    return round(v, 4) if math.isfinite(v) and lo <= v <= hi else None


def normalize_presence(raw: object) -> float | None:
    return _norm_bounded(raw, MIN_PRESENCE, MAX_PRESENCE)


def normalize_halation(raw: object) -> float | None:
    return _norm_bounded(raw, MIN_HALATION, MAX_HALATION)


def normalize_theme_system(raw: object) -> ThemeSystemId | None:
    return _SYSTEM_ALIASES.get(raw.strip().lower()) if isinstance(raw, str) else None


def normalize_polarity_pref(raw: object) -> ThemePolarityPref | None:
    val = raw.strip().lower() if isinstance(raw, str) else ""
    return val if val in VALID_POLARITY_PREFS else None  # type: ignore[return-value]


def normalize_solid_flag(raw: object) -> bool | None:
    if isinstance(raw, bool):
        return raw
    val = raw.strip().lower() if isinstance(raw, str) else ""
    return True if val in {"1", "true", "on", "yes"} else (False if val in {"0", "false", "off", "no"} else None)


def depth_alpha_for(depth: int, presence: float = DEFAULT_PRESENCE) -> float:
    d = DEPTH_SPECS[depth]
    return round(max(0.0, min(1.0, d.base_min + d.span * max(MIN_PRESENCE, min(MAX_PRESENCE, presence)))), 4)


def resolve_polarity(system: ThemeSystemId, pref: ThemePolarityPref, *, os_dark: bool | None = None) -> ThemePolarity:
    if pref in VALID_POLARITIES:
        return pref  # type: ignore[return-value]
    return ("dark" if os_dark else "light") if os_dark is not None else FILM_CHEMISTRY_SYSTEMS[system].default_polarity


def theme_config_path(data_dir: Path | None = None) -> Path:
    return (data_dir if data_dir is not None else crush_home()) / "theme.json"


def load_theme_config(config_path: Path | None = None) -> dict[str, Any]:
    path = config_path if config_path is not None else theme_config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        raw = {}
    d = raw if isinstance(raw, dict) else {}
    p, h = normalize_presence(d.get("presence")), normalize_halation(d.get("halation"))
    return {
        "system": normalize_theme_system(d.get("system"))
        or (
            _omarchy.OMARCHY_SYSTEM_ID
            if _omarchy.is_omarchy_request(d.get("system"))
            else DEFAULT_FILM_CHEMISTRY_SYSTEM
        ),
        "polarity": normalize_polarity_pref(d.get("polarity")) or DEFAULT_POLARITY_PREF,
        "solid": bool(normalize_solid_flag(d.get("solid"))) if d.get("solid") is not None else False,
        "presence": DEFAULT_PRESENCE if p is None else p,
        "halation": DEFAULT_HALATION if h is None else h,
        "path": str(path),
    }


def save_theme_config(
    *,
    system: ThemeSystemId | str | None = None,
    polarity: ThemePolarityPref | None = None,
    solid: bool | None = None,
    presence: float | None = None,
    halation: float | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    path = config_path if config_path is not None else theme_config_path()
    cur = load_theme_config(path)
    vals = {"system": system, "polarity": polarity, "solid": solid, "presence": presence, "halation": halation}
    nxt = {k: cur[k] if v is None else v for k, v in vals.items()}
    make_directory(path, "theme configuration")  # a directory that cannot carry the file is refused as that
    fd, tmp = tempfile.mkstemp(prefix=".theme.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            if hasattr(os, "fchmod"):
                os.fchmod(fh.fileno(), 0o600)  # the mode rides the file Kinocut wrote, never the name it lands at
            json.dump(nxt, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return {**nxt, "path": str(path)}


def _pick_setting(arg: object, env_key: str, persisted: Any, normalizer: Any) -> Any:
    val = normalizer(arg)
    return val if val is not None else (ev if (ev := normalizer(os.environ.get(env_key))) is not None else persisted)


def resolve_active_theme(
    *,
    system: object = None,
    polarity: object = None,
    solid: object = None,
    presence: object = None,
    halation: object = None,
    config_path: Path | None = None,
    config: dict[str, Any] | None = None,  # a configuration already loaded: what a dry run resolves against
) -> dict[str, Any]:
    cfg = load_theme_config(config_path) if config is None else config
    rs, req_sys, om = _omarchy.resolve_system_request(
        system, os.environ.get("KINOCUT_THEME"), cfg["system"], normalize_theme_system, DEFAULT_FILM_CHEMISTRY_SYSTEM
    )
    r_sys = normalize_theme_system(rs) or DEFAULT_FILM_CHEMISTRY_SYSTEM
    r_pref = _pick_setting(polarity, "KINOCUT_THEME_MODE", cfg["polarity"], normalize_polarity_pref)
    r_pol: ThemePolarity = (
        (om["polarity"] if om else "dark")
        if req_sys == _omarchy.OMARCHY_SYSTEM_ID and r_pref == "auto"
        else resolve_polarity(r_sys, r_pref)
    )
    spec = FILM_CHEMISTRY_SYSTEMS[r_sys]
    return {
        "system": r_sys,
        "requested_system": req_sys,
        "omarchy": om,
        "polarity_preference": r_pref,
        "resolved_polarity": r_pol,
        "solid": bool(_pick_setting(solid, "KINOCUT_THEME_SOLID", cfg["solid"], normalize_solid_flag)),
        "presence": float(_pick_setting(presence, "KINOCUT_THEME_PRESENCE", cfg["presence"], normalize_presence)),
        "halation": float(_pick_setting(halation, "KINOCUT_THEME_HALATION", cfg["halation"], normalize_halation)),
        "spec": spec,
        "tokens": spec.modes[r_pol],
        "config_path": cfg["path"],
    }


def get_plate_spec(system_id: ThemeSystemId, polarity: ThemePolarity) -> PlateSpec:
    return _PLATE_SPECS[(system_id, polarity)]


@cache
def _plate_bounds_items(system_id: ThemeSystemId, polarity: ThemePolarity) -> tuple[tuple[str, Any], ...]:
    spec = _PLATE_SPECS[(system_id, polarity)]
    samples = [spec.base_rgb, _comp(spec.svg_tint_rgb, spec.svg_max_alpha, spec.base_rgb)]
    acc = spec.base_rgb
    for c in spec.cones:
        over = _comp(c.rgb, c.alpha, spec.base_rgb)
        samples.extend((over, _comp(spec.svg_tint_rgb, spec.svg_max_alpha, over)))
        acc = _comp(c.rgb, c.alpha, acc)
    samples.extend((acc, _comp(spec.svg_tint_rgb, spec.svg_max_alpha, acc)))
    dk, mx = min(samples, key=_luma), max(samples, key=_luma)
    avg = _comp(acc, 0.30, spec.base_rgb)
    return (
        ("plate_base_hex", _hex(spec.base_rgb)),
        ("plate_dark_rgb", dk),
        ("plate_max_rgb", mx),
        ("plate_dark_hex", _hex(dk)),
        ("plate_max_hex", _hex(mx)),
        ("plate_avg_luma_255", round(_luma(avg), 2)),
        ("plate_max_luma_255", round(_luma(mx), 2)),
        ("plate_dark_luma_255", round(_luma(dk), 2)),
    )


def compute_plate_bounds(system_id: ThemeSystemId, polarity: ThemePolarity) -> dict[str, Any]:
    return dict(_plate_bounds_items(system_id, polarity))


def _invariant_decls(p: float = DEFAULT_PRESENCE, h: float = DEFAULT_HALATION) -> str:
    depths = "".join(f"--kc-d{d.level}-min:{d.base_min};--kc-d{d.level}-span:{d.span};" for d in DEPTH_SPECS)
    radii = (
        f"--kc-r-xs:{_pal.R_XS_PX}px;--kc-radius-sm:{_pal.R_SM_PX}px;"
        f"--kc-radius:{_pal.R_CARD_PX}px;--kc-r-card:{_pal.R_CARD_PX}px;--kc-r-shell:{_pal.R_SHELL_PX}px;"
    )
    return (
        f"--kc-presence:{p};--kc-halation:{h};--kc-grain:{GRAIN_SVG_URI};"
        f"--kc-font-display:{_pal.FONT_DISPLAY};--kc-font-body:{_pal.FONT_BODY};--kc-font-mono:{_pal.FONT_MONO};"
        f"{radii}--kc-film-blur:{_pal.FILM_BLUR_PX}px;--kc-film-blur-pending:{_pal.FILM_BLUR_PENDING_PX}px;"
        f"--kc-ease-out:{_pal.EASE_OUT};--kc-ease-spring:{_pal.EASE_SPRING};{depths}"
    )


def _system_decls(s: FilmChemistrySystem) -> str:
    return f"--kc-light-angle:{s.light_angle_deg}deg;--kc-collar-px:{_PLATE_SPECS[(s.id, 'dark')].collar_px}px;"


def get_plate_token_declarations(
    system_id: ThemeSystemId, polarity: ThemePolarity, *, presence: float | None = None, halation: float | None = None
) -> str:
    sp = _PLATE_SPECS[(system_id, polarity)]
    cones = ",".join(
        f"linear-gradient({c.position},transparent 12%,rgb({_rgb3(c.rgb)}/{c.alpha}) {c.stop_pct}%,transparent 88%)"
        if c.shape == "linear"
        else f"radial-gradient({c.shape} at {c.position},rgb({_rgb3(c.rgb)}/{c.alpha}),transparent {c.stop_pct}%)"
        for c in sp.cones
    )
    opt = (f"--kc-presence:{presence};" if presence is not None else "") + (
        f"--kc-halation:{halation};" if halation is not None else ""
    )
    return f"{opt}--kc-plate-base:{_hex(sp.base_rgb)};--kc-plate-cones:{cones};--kc-plate-pattern:{sp.pattern_svg_uri};--kc-bezel-bg:{sp.bezel_bg};--kc-bezel-shadow:{sp.bezel_shadow};--kc-meniscus-top:{sp.meniscus_top};--kc-meniscus-bottom:{sp.meniscus_bottom};--kc-sunken-shadow:{sp.sunken_shadow};--kc-piping:{sp.piping};--kc-corner-svg:{sp.corner_svg};--kc-range-thumb-svg:{sp.range_thumb_svg};--kc-depth-tint-rgb:{_rgb3(sp.tint_rgb)};--kc-depth-tint-rgb-2:{_rgb3(sp.tint_rgb_2)};"


def _polarity_decls(sp: FilmChemistrySystem, t: FilmChemistryTokens, pol: ThemePolarity) -> str:
    glass_btn = "255 255 255" if pol == "dark" else "15 23 42"
    bleed_op = "0.56" if pol == "dark" else "0.34"
    etch = "rgb(200 220 230/0.028)" if pol == "dark" else "rgb(15 28 38/0.045)"
    sigs = (
        f"--kc-cyan:{t.cyan};--kc-cyan-rgb:{_rgb3(_rgb(t.cyan))};"
        f"--kc-amber:{t.amber};--kc-amber-rgb:{_rgb3(_rgb(t.amber))};"
        f"--kc-magenta:{t.magenta};--kc-magenta-rgb:{_rgb3(_rgb(t.magenta))};"
        f"--kc-mint:{t.mint};--kc-mint-rgb:{_rgb3(_rgb(t.mint))};"
        f"--kc-line-hot:rgb({_rgb3(_rgb(t.cyan))}/0.35);--kc-etch-line:{etch};"
    )
    return (
        f"color-scheme:{pol};--kc-bleed-opacity:{bleed_op};--kc-bg-void:{t.bg_void};--kc-bg-shell:{t.bg_shell};--kc-bg-deep:{t.bg_deep};"
        f"--kc-surface-1:{t.surface_1};--kc-surface-2:{t.surface_2};--kc-surface-3:{t.surface_3};"
        f"--kc-slab-1:linear-gradient(180deg,{t.slab_1[0]},{t.slab_1[1]});--kc-slab-2:linear-gradient(180deg,{t.slab_2[0]},{t.slab_2[1]});--kc-slab-3:linear-gradient(180deg,{t.slab_3[0]},{t.slab_3[1]});"
        f"--kc-film-rgb:{_rgb3(_rgb(t.film_hex))};--kc-film-alpha:{t.film_alpha};--kc-film-oklch:{t.film_oklch};"
        f"--kc-text:{t.text};--kc-muted:{t.muted};--kc-dim:{t.dim};--kc-accent:{t.accent};--kc-accent-rgb:{_rgb3(_rgb(t.accent))};--kc-glass-btn-rgb:{glass_btn};--kc-action:{t.action};--kc-action-hi:{t.action_hi};--kc-action-ink:{t.action_ink};"
        f"--kc-ok-bg:{t.ok_bg};--kc-ok-fg:{t.ok_fg};--kc-warn-bg:{t.warn_bg};--kc-warn-fg:{t.warn_fg};--kc-err-bg:{t.err_bg};--kc-err-fg:{t.err_fg};"
        f"--kc-line:{t.line};--kc-line-strong:{t.line_strong};--kc-rabbet:{t.rabbet_shadow};--kc-collar-accent:{t.collar_bottom_accent};--kc-weave:{t.weave_bg};{sigs}"
        f"--kc-emission-hue:{t.emission_hue}deg;--kc-sheen-hue:{t.sheen_hue}deg;--kc-sheen-strength:{t.sheen_strength};{get_plate_token_declarations(sp.id, pol)}"
    )


@cache
def build_film_chemistry_root_css(
    system: ThemeSystemId, polarity: ThemePolarity, *, presence: float | None = None, halation: float | None = None
) -> str:
    sp = FILM_CHEMISTRY_SYSTEMS[system]
    p, h = (DEFAULT_PRESENCE if presence is None else presence), (DEFAULT_HALATION if halation is None else halation)
    return f':root,[data-kc-theme="{system}"][data-kc-mode="{polarity}"]{{{_invariant_decls(p, h)}{_system_decls(sp)}{_polarity_decls(sp, sp.modes[polarity], polarity)}}}'


@cache
def get_darkroom_joinery_css() -> str:
    return _pal.OPTICAL_CSS


@cache
def build_all_states_css() -> str:
    blocks = [f":root{{{_invariant_decls()}}}"]
    for sp in FILM_CHEMISTRY_SYSTEM_LIST:
        blocks.append(f'[data-kc-theme="{sp.id}"]{{{_system_decls(sp)}}}')
        blocks.extend(
            f'[data-kc-theme="{sp.id}"][data-kc-mode="{pol}"]{{{_polarity_decls(sp, sp.modes[pol], pol)}}}'
            for pol in VALID_POLARITIES
        )
    return "\n".join([*blocks, _pal.OPTICAL_CSS])


@cache
def build_popup_theme_css() -> str:
    """Single-source generated theme CSS block embedded in extensions/chrome/popup.css."""
    return build_all_states_css()


def _compact_vars(sp: FilmChemistrySystem, t: FilmChemistryTokens) -> str:
    return f"--kc-card:{t.surface_1};--kc-fg:{t.text};--kc-dim:{t.dim};--kc-accent:{t.accent};--kc-cyan:{t.cyan};--kc-amber:{t.amber};--kc-mint:{t.mint};--kc-line:{t.line_strong};--kc-film-rgb:{_rgb3(_rgb(t.film_hex))};--kc-film-a:{t.film_alpha};--kc-rabbet:{t.rabbet_shadow};--kc-radius:{sp.radius_panel_px}px;--kc-rsm:{sp.radius_control_px}px"


def build_compact_card_style(
    system: ThemeSystemId | None = None, polarity_pref: ThemePolarityPref | None = None
) -> str:
    res = resolve_active_theme(system=system, polarity=polarity_pref)
    sp, pol, pref = res["spec"], res["resolved_polarity"], res["polarity_preference"]
    base, alt = (sp.modes["dark"], sp.modes["light"]) if pol == "dark" else (sp.modes["light"], sp.modes["dark"])
    auto = (
        f"@media (prefers-color-scheme:{'light' if pol == 'dark' else 'dark'}){{:root{{{_compact_vars(sp, alt)}}}}}\n"
        if pref == "auto"
        else ""
    )
    return (
        f":root{{{_compact_vars(sp, base)};color-scheme:{pol}}}\n{auto}"
        f"body{{margin:0;padding:12px;font-family:var(--kc-fb,{sp.font_body});color:var(--foreground,var(--kc-fg));background:transparent}}\n"
        ".card{position:relative;isolation:isolate;background:var(--card,var(--kc-card));border:1px solid var(--border,var(--kc-line));border-radius:var(--kc-radius);box-shadow:var(--kc-rabbet);padding:14px;max-width:960px}\n"
        ".card::before{content:'';position:absolute;inset:0;border-radius:inherit;pointer-events:none;background:rgb(var(--kc-film-rgb)/var(--kc-film-a));z-index:0}\n"
        ".card>*{position:relative;z-index:1}h1{font-size:16px;margin:0 0 10px;letter-spacing:-0.01em}\n"
        "dl{display:grid;grid-template-columns:max-content 1fr;gap:2px 12px;font-size:13px;margin:0 0 10px}dt{color:var(--muted-foreground,var(--kc-dim))}dd{margin:0}\n"
        "video{display:block;width:100%;height:auto;background:#000;border-radius:var(--kc-rsm);margin:0 0 8px}img{display:block;width:100%;height:auto;border:1px solid var(--border,var(--kc-line));border-radius:var(--kc-rsm);margin:0 0 8px}\n"
        ".actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:6px}.send-status{font-size:12px;color:var(--muted-foreground,var(--kc-dim));margin-top:6px;min-height:1em}\n"
        "button{font:inherit;font-size:13px;padding:6px 12px;border-radius:var(--kc-rsm);cursor:pointer;color:var(--accent,var(--kc-accent));background:transparent;border:1px solid var(--accent,var(--kc-accent))}button:disabled{opacity:.6;cursor:default}dd,h1{overflow-wrap:anywhere}\n"
        "@media (prefers-reduced-transparency:reduce){.card::before{display:none}.card{box-shadow:none}}@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}\n"
        "@media (forced-colors:active){.card::before{display:none}.card{background:Canvas;color:CanvasText;border-color:CanvasText;box-shadow:none}button{background:ButtonFace;color:ButtonText;border-color:ButtonText}}\n"
        "@media (max-width:480px){\nbody{padding:8px}.card{padding:12px}dl{grid-template-columns:1fr;gap:0}dt{font-size:12px;margin-top:6px}.actions{flex-direction:column}button{width:100%;min-height:44px;font-size:15px}\n}"
    )


@cache
def get_lab_crest_svg(system_id: str, size: int = 24) -> str:
    sid = normalize_theme_system(system_id)
    if sid is None:
        raise ValueError(f"Unknown film chemistry system {system_id!r}")
    px = max(12, int(size))
    return f'<svg class="kc-lab-crest" viewBox="0 0 28 28" width="{px}" height="{px}" fill="none" aria-hidden="true">{_pal.CREST_INNER[sid]}</svg>'


@cache
def get_kinocut_wordmark_svg(height: int = 15) -> str:
    h = max(8, int(height))
    w = round(h * 4283 / 800)
    return (
        f'<svg class="kc-wordmark" viewBox="0 0 4283 800" width="{w}" height="{h}" role="img" aria-label="Kinocut" data-typeface="Chakra Petch" data-weight="700">'
        f'<g transform="translate(-15 750) scale(1 -1)"><g fill="currentColor">{_pal.WORDMARK_KINO_PATHS}</g>'
        f'<g fill="var(--kc-cyan,var(--kc-accent))">{_pal.WORDMARK_CUT_PATHS}</g></g></svg>'
    )


@cache
def build_brand_fonts_css() -> str:
    """Embed self-hosted OFL Space Grotesk & Plus Jakarta Sans WOFF2 faces as zero-network data URIs."""
    font_dir = Path(__file__).resolve().parent / "fonts"
    faces = (
        ("Space Grotesk", "700", "SpaceGrotesk-700.woff2"),
        ("Plus Jakarta Sans", "400", "PlusJakartaSans-400.woff2"),
        ("Plus Jakarta Sans", "700", "PlusJakartaSans-700.woff2"),
    )
    rules = []
    for fam, weight, fname in faces:
        fp = font_dir / fname
        if fp.is_file():
            b64 = base64.b64encode(fp.read_bytes()).decode("ascii")
            rules.append(
                f'@font-face{{font-family:"{fam}";src:url("data:font/woff2;base64,{b64}") format("woff2");font-weight:{weight};font-display:swap}}'
            )
    return "".join(rules)


def get_shared_inspector_data() -> dict[str, Any]:
    df, sf = (
        ("level", "name", "base_min", "span", "blur_px", "saturate_pct"),
        ("id", "code", "short_label", "title", "role_label", "chemistry_note", "chemistry_formula", "default_polarity"),
    )
    mf = ("accent", "bg_void", "surface_1", "text")
    return {
        "default_system": DEFAULT_FILM_CHEMISTRY_SYSTEM,
        "presence": {"min": MIN_PRESENCE, "max": MAX_PRESENCE, "default": DEFAULT_PRESENCE},
        "halation": {"min": MIN_HALATION, "max": MAX_HALATION, "default": DEFAULT_HALATION},
        "depths": [
            {**{k: getattr(d, k) for k in df}, "default_alpha": depth_alpha_for(d.level, DEFAULT_PRESENCE)}
            for d in DEPTH_SPECS
        ],
        "systems": [
            {
                **{k: getattr(s, k) for k in sf},
                "crest_svg": get_lab_crest_svg(s.id, 22),
                "fonts": s.font_stack_summary,
                "modes": {
                    p: {
                        "swatches": list(s.modes[p].swatches),
                        **{k: getattr(s.modes[p], k) for k in mf},
                        **compute_plate_bounds(s.id, p),
                    }
                    for p in VALID_POLARITIES
                },
            }
            for s in FILM_CHEMISTRY_SYSTEM_LIST
        ],
    }


def _swatch_strip_html(swatches: tuple[str, str, str]) -> str:
    spans = "".join(f'<span class="kc-swatch" style="background:{html.escape(c)}"></span>' for c in swatches)
    return f'<span class="kc-swatches" aria-hidden="true">{spans}</span>'


def build_bath_inspector_html(
    *,
    active_system: ThemeSystemId = DEFAULT_FILM_CHEMISTRY_SYSTEM,
    active_polarity: ThemePolarity = "dark",
    presence: float = DEFAULT_PRESENCE,
    halation: float = DEFAULT_HALATION,
    solid: bool = False,
) -> str:
    spec = FILM_CHEMISTRY_SYSTEMS[active_system]
    cards = "".join(
        f'<button type="button" class="kc-system-card" data-theme-id="{s.id}" aria-pressed="{"true" if s.id == active_system else "false"}">'
        f'{get_lab_crest_svg(s.id, 22)}<span class="kc-system-meta"><span class="kc-system-name">{s.code} {html.escape(s.short_label)}</span>'
        f'<span class="kc-system-formula">{html.escape(s.chemistry_formula)}</span></span>{_swatch_strip_html(s.modes[active_polarity].swatches)}</button>'
        for s in FILM_CHEMISTRY_SYSTEM_LIST
    )
    return (
        '<div class="kc-inspector-wrap"><button type="button" class="kc-inspector-trigger kc-film kc-film-d3" id="kcInspectorBtn" aria-expanded="false" aria-controls="kcInspectorPopover" title="Edit Bay Inspector (Shift+B) · B: next bay">'
        f'<span id="kcTriggerCrest">{get_lab_crest_svg(active_system, 18)}</span><span id="kcTriggerName">{spec.code} {html.escape(spec.short_label)}</span><span id="themeModeBtn" data-kc-mode-label="true">{active_polarity.title()}</span><span id="kcTriggerSwatches">{_swatch_strip_html(spec.modes[active_polarity].swatches)}</span></button>'
        '<div id="kcInspectorPopover" class="kc-bezel kc-inspector-popover" role="dialog" aria-label="Edit Bay Inspector" hidden><div class="kc-film kc-film-d4 kc-bezel-core kc-corner-reticles kc-collar kc-inspector-inner">'
        f'<div class="kc-inspector-head"><h2 class="kc-inspector-title">Bay Inspector</h2><span class="kc-inspector-hint">B: next bay · Shift+B: inspector · Esc</span></div><div class="kc-inspector-cards">{cards}</div>'
        '<div class="kc-seg-row" role="group" aria-label="Polarity preference"><button type="button" class="kc-seg-btn" data-mode-pref="light" aria-pressed="false">Light</button><button type="button" class="kc-seg-btn" data-mode-pref="dark" aria-pressed="false">Dark</button><button type="button" class="kc-seg-btn" data-mode-pref="auto" aria-pressed="true">Auto</button></div>'
        f'<div class="kc-slider-row"><div class="kc-slider-head"><label for="kcPresenceSlider">Emulsion Density</label><span id="kcPresenceVal">{round(presence * 100)}%</span></div><input id="kcPresenceSlider" class="kc-range" type="range" min="{MIN_PRESENCE:.2f}" max="{MAX_PRESENCE:.2f}" step="0.01" value="{presence:.2f}"/></div>'
        f'<div class="kc-slider-row"><div class="kc-slider-head"><label for="kcHalationSlider">Halation Sheen</label><span id="kcHalationVal">{round(halation * 100)}%</span></div><input id="kcHalationSlider" class="kc-range" type="range" min="{MIN_HALATION:.2f}" max="{MAX_HALATION:.2f}" step="0.01" value="{halation:.2f}"/></div>'
        f'<button type="button" class="kc-seg-btn kc-solid-toggle" id="themeSolidBtn" aria-pressed="{"true" if solid else "false"}"><span>Solid Readability</span><span class="kc-solid-state" id="kcSolidState">{"On" if solid else "Off"}</span></button><div class="kc-tick-rail" aria-hidden="true"></div></div></div></div>'
    )


@cache
def build_bath_inspector_js(live_src: str = "") -> str:
    """The shared page script. ``live_src`` is the live theme file a ``file:`` page polls, or nothing."""
    js = _pal.BATH_INSPECTOR_JS
    for tag, sid in (
        ("__CREST_HALIDE__", "silver-halide"),
        ("__CREST_ECN2__", "ecn2-bath"),
        ("__CREST_SAFELIGHT__", "safelight-fixer"),
    ):
        js = js.replace(tag, json.dumps(get_lab_crest_svg(sid, 18)))
    return js.replace("__LIVE_THEME_SRC__", json.dumps(live_src))


def build_review_theme_bootstrap_js() -> str:
    """The page script as a page gets it: wired to Kinocut's live theme file while the theme follows Omarchy."""
    from .omarchy_native import live_theme_source

    return build_bath_inspector_js(live_theme_source())


__all__ = [
    "DEFAULT_FILM_CHEMISTRY_SYSTEM",
    "DEFAULT_HALATION",
    "DEFAULT_POLARITY_PREF",
    "DEFAULT_PRESENCE",
    "DEPTH_LEVELS",
    "DEPTH_SPECS",
    "FILM_CHEMISTRY_SYSTEMS",
    "FILM_CHEMISTRY_SYSTEM_LIST",
    "GRAIN_SVG_URI",
    "MAX_HALATION",
    "MAX_PRESENCE",
    "MIN_HALATION",
    "MIN_PRESENCE",
    "THEME_SYSTEM_IDS",
    "VALID_POLARITIES",
    "VALID_POLARITY_PREFS",
    "DepthSpec",
    "FilmChemistrySystem",
    "FilmChemistryTokens",
    "PlateCone",
    "PlateSpec",
    "ThemePolarity",
    "ThemePolarityPref",
    "ThemeSystemId",
    "avg_luma_255",
    "build_all_states_css",
    "build_bath_inspector_html",
    "build_bath_inspector_js",
    "build_brand_fonts_css",
    "build_compact_card_style",
    "build_film_chemistry_root_css",
    "build_popup_theme_css",
    "build_review_theme_bootstrap_js",
    "composite_hex",
    "compute_plate_bounds",
    "contrast_ratio",
    "depth_alpha_for",
    "get_darkroom_joinery_css",
    "get_kinocut_wordmark_svg",
    "get_lab_crest_svg",
    "get_plate_spec",
    "get_plate_token_declarations",
    "get_shared_inspector_data",
    "load_theme_config",
    "normalize_halation",
    "normalize_polarity_pref",
    "normalize_presence",
    "normalize_solid_flag",
    "normalize_theme_system",
    "relative_luminance",
    "resolve_active_theme",
    "resolve_polarity",
    "save_theme_config",
    "theme_config_path",
]
