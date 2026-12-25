"""Tests for Kinocut Darkroom Film-Chemistry optical engine, CLI, contrast & parity."""

from __future__ import annotations

import json
import re
import stat
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest

from kinocut import film_chemistry_themes as fct
from kinocut.cli.handlers_theme import handle_theme_command
from kinocut.data_dirs import _resolve_override
from kinocut.multipliers.review_ui import _render_review_html
from kinocut.review_card import render_review_card

ROOT = Path(__file__).resolve().parents[1]


def _ns(**kw: object) -> SimpleNamespace:
    d = dict.fromkeys(("value", "system", "mode", "solid", "presence", "halation"))
    return SimpleNamespace(**{**d, "command": "theme", "action": "status", "json": False, **kw})


def test_contrast_instrument_positive_control() -> None:
    assert fct.contrast_ratio("#000000", "#ffffff") == pytest.approx(21.0, abs=0.05)
    assert fct.contrast_ratio("#777777", "#888888") < 1.5
    assert fct.contrast_ratio("#ccadb8", fct.composite_hex("#ffffff", 0.6, "#110d0f")) < 3.0
    assert fct.contrast_ratio("#f6eff2", fct.composite_hex("#3d1620", 0.18, "#110d0f")) > 12.0


@pytest.mark.parametrize("system", fct.FILM_CHEMISTRY_SYSTEM_LIST, ids=lambda s: s.id)
@pytest.mark.parametrize("polarity", fct.VALID_POLARITIES)
def test_contrast_luma_and_worst_case_composite_matrix(system, polarity) -> None:
    t, cr, ch = system.modes[polarity], fct.contrast_ratio, fct.composite_hex
    s1, s3 = t.surface_1, t.surface_3
    for _ in range(3):
        s1, s3 = ch(t.film_hex, t.film_alpha, s1), ch(t.film_hex, t.film_alpha, s3)
    bgs = [
        t.bg_void,
        t.bg_shell,
        t.bg_deep,
        t.surface_1,
        t.surface_2,
        t.surface_3,
        *t.slab_1,
        *t.slab_2,
        *t.slab_3,
        s1,
        s3,
    ]
    for bg in bgs:
        assert cr(t.text, bg) >= 10.5 and cr(t.muted, bg) >= 7.5 and cr(t.dim, bg) >= 6.02
    pairs = [
        (t.action_ink, t.action),
        (t.action_ink, t.action_hi),
        (t.accent, t.surface_1),
        (t.accent, s3),
        (t.ok_fg, t.ok_bg),
        (t.warn_fg, t.warn_bg),
        (t.err_fg, t.err_bg),
    ]
    assert all(cr(fg, bg) >= 4.5 for fg, bg in pairs)

    plate, b = fct.get_plate_spec(system.id, polarity), fct.compute_plate_bounds(system.id, polarity)
    if polarity == "dark":
        assert fct.avg_luma_255(t.bg_void) < 60.0 and b["plate_avg_luma_255"] < 48.0 and b["plate_max_luma_255"] < 165.0
    tints = tuple(f"#{c[0]:02x}{c[1]:02x}{c[2]:02x}" for c in (plate.tint_rgb, plate.tint_rgb_2))
    for depth in (1, 2, 3, 4):
        for p in (0.35, 0.50, 0.68, 0.85, 1.0):
            a = fct.depth_alpha_for(depth, p)
            for bg in (ch(fg, a, px) for px in (b["plate_dark_hex"], b["plate_max_hex"]) for fg in tints):
                assert (
                    cr(t.text, bg) >= 10.5
                    and cr(t.muted, bg) >= 7.5
                    and cr(t.dim, bg) >= 6.02
                    and cr(t.accent, bg) >= 4.5
                )


def test_optical_depths_gpu_perf_joinery_and_crests() -> None:
    alphas = [fct.depth_alpha_for(d.level, fct.DEFAULT_PRESENCE) for d in fct.DEPTH_SPECS]
    assert all(0.0 < a < 0.65 for a in alphas) and alphas == sorted(alphas) and len(set(alphas)) == 5
    assert alphas[0] < 0.18 and alphas[2] < 0.35
    css, joinery = fct.build_all_states_css(), fct.get_darkroom_joinery_css()
    tokens = (
        ":root",
        ".kc-darkroom-plate",
        ".kc-bezel",
        "background:transparent!important",
        ".kc-btn-glass",
        ".kc-btn-primary",
        "linear-gradient(",
        ".kc-film-d0",
        ".kc-film-d4",
        "backdrop-filter:blur(",
        "--kc-presence",
        "--kc-halation",
        "--kc-accent-rgb",
        "--kc-glass-btn-rgb",
        "cubic-bezier(0.16, 1, 0.3, 1)",
        "cubic-bezier(0.32, 0.72, 0, 1)",
        "prefers-reduced-motion:reduce",
        "prefers-reduced-transparency:reduce",
        "forced-colors:active",
        "border-bottom:3px solid var(--kc-collar-accent)",
        ".kc-tick-rail",
        ".kc-corner-reticles",
        '[data-kc-solid="true"]',
    )
    assert all(tok in css for tok in tokens) and "backdrop-filter:blur(" in joinery
    ecn2_dark = fct.FILM_CHEMISTRY_SYSTEMS["ecn2-bath"].modes["dark"]
    r_v, _, b_v = (int(ecn2_dark.bg_void[i : i + 2], 16) for i in (1, 3, 5))
    assert b_v >= r_v, f"ecn2-bath dark void must be cool anthracite, got {ecn2_dark.bg_void}"
    assert (
        ".kc-film-surface>.kc-film{position:absolute;inset:0;pointer-events:none;z-index:0;border-radius:inherit;background:rgb(var(--kc-film-rgb)/var(--kc-film-alpha))}"
        in joinery
    )
    assert ".kc-film-surface.kc-pending{backdrop-filter:" in joinery
    assert "var(--kc-grain)" not in joinery.split(".kc-weave{", 1)[1].split("}", 1)[0]
    assert "Inter" not in css and "Roboto" not in css
    plates = [fct.get_plate_spec(s.id, "dark") for s in fct.FILM_CHEMISTRY_SYSTEM_LIST]
    for s in fct.FILM_CHEMISTRY_SYSTEM_LIST:
        crest = fct.get_lab_crest_svg(s.id, 24)
        node = ET.fromstring(crest)  # noqa: S314 - static local SVG generator output
        assert (
            node.tag == "svg"
            and node.attrib.get("viewBox") == "0 0 28 28"
            and "http://" not in crest
            and "https://" not in crest
        )
    assert (
        len({p.corner_svg for p in plates})
        == len({p.range_thumb_svg for p in plates})
        == len({p.pattern_svg_uri for p in plates})
        == 3
    )
    assert {p.joinery_kind for p in plates} == {"vernier-l-reticle", "capillary-meniscus", "guillotine-chamfer"}
    assert fct.get_plate_spec("ecn2-bath", "dark").collar_px == 3


def test_inspector_parity_design_doc_and_zero_network() -> None:
    data = fct.get_shared_inspector_data()
    assert len(data["systems"]) == 3 and len(data["depths"]) == 5
    ih, ij = fct.build_bath_inspector_html(), fct.build_bath_inspector_js()
    assert all(
        k in ih
        for k in (
            'id="kcInspectorBtn"',
            'id="kcInspectorPopover"',
            'id="kcPresenceSlider"',
            'id="kcHalationSlider"',
            'id="themeSolidBtn"',
            'data-mode-pref="auto"',
        )
    )
    assert "kinocut.theme.presence" in ij and "kinocut.theme.halation" in ij and "Escape" in ij
    popup = (ROOT / "extensions" / "chrome" / "popup.css").read_text(encoding="utf-8")
    doc = (ROOT / "docs" / "DESIGN-SYSTEM.md").read_text(encoding="utf-8")
    for s in fct.FILM_CHEMISTRY_SYSTEM_LIST:
        assert s.id in doc
        for pol in fct.VALID_POLARITIES:
            t = s.modes[pol]
            m = re.search(rf'\[data-kc-theme="{re.escape(s.id)}"\]\[data-kc-mode="{pol}"\]\s*\{{([^}}]+)\}}', popup)
            assert m is not None and all(
                v in m.group(1)
                for v in (
                    t.bg_void,
                    t.surface_1,
                    t.text,
                    t.muted,
                    t.dim,
                    t.accent,
                    t.action,
                    t.action_ink,
                    t.ok_fg,
                    t.warn_fg,
                    t.err_fg,
                    t.film_oklch,
                )
            )
            s3 = t.surface_3
            for _ in range(3):
                s3 = fct.composite_hex(t.film_hex, t.film_alpha, s3)
            assert s3 in doc
    compact = fct.build_compact_card_style()
    card = render_review_card(
        title="clip.mp4", facts={"Resolution": "1920x1080"}, images=[], actions=[("Approve", "Approve clip.mp4")]
    )
    review = _render_review_html(timeline_name="timeline.json", session_name=None).decode("utf-8")
    assert len(compact.encode("utf-8")) < 4096 and "data-kc-theme=" in review and review.count("<script>") == 1
    assert all(
        "http://" not in b and "https://" not in b and "999px" not in b
        for b in (ih, ij, compact, card, review, popup, fct.build_all_states_css())
    )


def test_theme_cli_persistence_env_and_rejection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setenv("KINOCUT_DATA_DIR", str(tmp_path))
    for k in (
        "KINOCUT_THEME",
        "KINOCUT_THEME_MODE",
        "KINOCUT_THEME_SOLID",
        "KINOCUT_THEME_PRESENCE",
        "KINOCUT_THEME_HALATION",
    ):
        monkeypatch.delenv(k, raising=False)
    _resolve_override.cache_clear()
    try:
        assert handle_theme_command(_ns(action="list", json=True), use_json=True)
        assert [r["id"] for r in json.loads(capsys.readouterr().out)] == list(fct.FILM_CHEMISTRY_SYSTEMS)
        assert handle_theme_command(
            _ns(action="set", value="ecn2-bath", mode="light", solid="on", presence=0.82, halation=0.35, json=True),
            use_json=True,
        )
        saved = json.loads(capsys.readouterr().out)
        cfg = tmp_path / "theme.json"
        assert (saved["system"], saved["resolved_polarity"], saved["solid"]) == ("ecn2-bath", "light", True)
        assert (
            cfg.is_file()
            and stat.S_IMODE(cfg.stat().st_mode) == 0o600
            and fct.load_theme_config(cfg)["presence"] == pytest.approx(0.82)
        )
        assert handle_theme_command(_ns(action="status", json=True), use_json=True) and json.loads(
            capsys.readouterr().out
        )["halation"] == pytest.approx(0.35)
        for k, v in (
            ("KINOCUT_THEME", "silver-halide"),
            ("KINOCUT_THEME_MODE", "dark"),
            ("KINOCUT_THEME_SOLID", "off"),
            ("KINOCUT_THEME_PRESENCE", "0.50"),
            ("KINOCUT_THEME_HALATION", "0.75"),
        ):
            monkeypatch.setenv(k, v)
        r = fct.resolve_active_theme()
        assert (r["system"], r["resolved_polarity"], r["solid"]) == ("silver-halide", "dark", False)
        assert handle_theme_command(_ns(action="css", system="03", mode="dark"), use_json=False)
        out = capsys.readouterr().out
        assert (
            '[data-kc-theme="safelight-fixer"][data-kc-mode="dark"]' in out
            and "--kc-presence:0.5;" in out
            and "--kc-halation:0.75;" in out
        )
        assert all(fct.normalize_presence(v) is None for v in (0.34, 1.01, True)) and all(
            fct.normalize_halation(v) is None for v in (-0.01, 1.01)
        )
        for bad in ({"value": "bogus"}, {"value": "01", "presence": 0.2}, {"value": "01", "halation": 1.4}):
            with pytest.raises(SystemExit) as exc:
                handle_theme_command(_ns(action="set", **bad), use_json=False)
            assert exc.value.code == 1
    finally:
        _resolve_override.cache_clear()
