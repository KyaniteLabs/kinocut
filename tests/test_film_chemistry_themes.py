"""Tests for Kinocut Edit-Bay cinema-glass optical engine, CLI, contrast & parity."""

from __future__ import annotations

import json
import os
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


def _strip_a11y_blocks(css: str) -> str:
    """Remove @media, [data-kc-solid="true"], and [data-reduced-motion="true"] rules."""
    out = re.sub(r"@media[^{]+\{(?:[^{}]|\{[^{}]*\})*\}", "", css)
    return "\n".join(
        line
        for line in out.splitlines()
        if '[data-kc-solid="true"]' not in line and '[data-reduced-motion="true"]' not in line
    )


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
        (t.cyan, t.surface_1),
        (t.amber, t.surface_1),
        (t.magenta, t.surface_1),
        (t.mint, t.surface_1),
        (t.cyan, s3),
        (t.amber, s3),
        (t.magenta, s3),
        (t.mint, s3),
    ]
    assert all(cr(fg, bg) >= 4.5 for fg, bg in pairs)

    plate, b = fct.get_plate_spec(system.id, polarity), fct.compute_plate_bounds(system.id, polarity)
    if polarity == "dark":
        assert fct.avg_luma_255(t.bg_void) < 60.0 and b["plate_avg_luma_255"] < 48.0 and b["plate_max_luma_255"] < 165.0
    tints = tuple(f"#{c[0]:02x}{c[1]:02x}{c[2]:02x}" for c in (plate.tint_rgb, plate.tint_rgb_2))
    acc_floor = 4.8 if (system.id == "safelight-fixer" and polarity == "dark") else 4.5
    for depth in (1, 2, 3):
        for p in (0.35, 0.50, 0.68, 0.85, 1.0):
            a = fct.depth_alpha_for(depth, p)
            for bg in (ch(fg, a, px) for px in (b["plate_dark_hex"], b["plate_max_hex"]) for fg in tints):
                assert (
                    cr(t.text, bg) >= 10.5
                    and cr(t.muted, bg) >= 7.5
                    and cr(t.dim, bg) >= 6.02
                    and cr(t.accent, bg) >= acc_floor
                )
    for p in (0.35, 0.50, 0.68, 0.85, 1.0):
        a = fct.depth_alpha_for(4, p)
        assert 0.62 <= a <= 0.68
        for video_px in ("#000000", "#ffffff"):
            for fg in tints:
                bg = ch(fg, a, video_px)
                assert cr(t.text, bg) >= 4.8 and cr(t.muted, bg) >= 4.5
                scrim_bg = ch(fg, 0.62, video_px)
                assert cr(t.text, scrim_bg) >= 4.5


def test_remastered_palette_purity() -> None:
    assert fct.DEFAULT_FILM_CHEMISTRY_SYSTEM == "ecn2-bath"
    ecn2_dark = fct.FILM_CHEMISTRY_SYSTEMS["ecn2-bath"].modes["dark"]
    assert ecn2_dark.bg_void == "#030508"
    r_v, _, b_v = (int(ecn2_dark.bg_void[i : i + 2], 16) for i in (1, 3, 5))
    assert b_v >= r_v, f"ecn2-bath dark void must be cool basalt, got {ecn2_dark.bg_void}"
    for cone in fct.get_plate_spec("ecn2-bath", "dark").cones:
        r, g, b = cone.rgb
        assert not (b > r and b > g and r > g), f"violet cone prohibited in ecn2-bath dark: {cone.rgb}"
    for cone in fct.get_plate_spec("safelight-fixer", "dark").cones:
        r, g, b = cone.rgb
        assert r > b and r > g, f"non-ruby cone prohibited in safelight-fixer dark: {cone.rgb}"
    sh_light = fct.FILM_CHEMISTRY_SYSTEMS["silver-halide"].modes["light"]
    assert sh_light.bg_void == "#f2f6f7"
    r_c, _, b_c = (int(sh_light.bg_void[i : i + 2], 16) for i in (1, 3, 5))
    assert b_c >= r_c, f"silver-halide light void must be cool optical calcite, got {sh_light.bg_void}"
    assert fct.FILM_CHEMISTRY_SYSTEMS["safelight-fixer"].title == "650nm Finishing Bay"


def test_optical_depths_thin_membrane_contract_and_crests() -> None:
    bounds = ((0.06, 0.13), (0.09, 0.16), (0.13, 0.20), (0.24, 0.34), (0.62, 0.68))
    for d, (lo, hi) in zip(fct.DEPTH_SPECS, bounds, strict=True):
        vals = [fct.depth_alpha_for(d.level, p) for p in (0.35, 0.68, 1.0)]
        assert all(lo <= v <= hi for v in vals), f"D{d.level} out of [{lo}, {hi}]: {vals}"
    alphas = [fct.depth_alpha_for(d.level, fct.DEFAULT_PRESENCE) for d in fct.DEPTH_SPECS]
    assert alphas == sorted(alphas) and len(set(alphas)) == 5

    css, joinery = fct.build_all_states_css(), fct.get_darkroom_joinery_css()
    tokens = (
        ":root",
        "--kc-r-xs:4px",
        "--kc-radius-sm:5px",
        "--kc-radius:8px",
        "--kc-r-shell:10px",
        "--kc-cyan:",
        "--kc-amber:",
        "--kc-magenta:",
        "--kc-mint:",
        ".kc-darkroom-plate",
        ".kc-darkroom-plate::after",
        "48px",
        ".kc-bay-playhead",
        ".kc-ambient-bleed",
        ".kc-bezel",
        "background:transparent",
        ".kc-btn-glass",
        ".kc-btn-primary",
        ".kc-film-d0",
        ".kc-film-d4",
        "backdrop-filter:blur(",
        "backdrop-filter:none!important",
        "-webkit-backdrop-filter:none!important",
        ".kc-film-d0,.kc-film-d1,.kc-film-d2,.kc-film-d3,.kc-film-d4",
        "@supports (background:oklch(50% .05 260))",
        "oklch(var(--kc-film-oklch)/var(--kc-film-alpha))",
        "top:calc(100% + 32px)",
        "min-height:44px",
        "--kc-presence",
        "--kc-halation",
        "--kc-bleed-opacity",
        "--kc-accent-rgb",
        "--kc-glass-btn-rgb",
        "Space Grotesk",
        "Plus Jakarta Sans",
        "JetBrains Mono",
        "cubic-bezier(0.22, 1, 0.36, 1)",
        "cubic-bezier(0.32, 0.72, 0, 1)",
        "prefers-reduced-motion:reduce",
        "prefers-reduced-transparency:reduce",
        "forced-colors:active",
        '[data-kc-solid="true"]',
    )
    assert all(tok in css for tok in tokens) and "backdrop-filter:blur(" in joinery
    assert "240px 180px" not in css and "var(--kc-plate-pattern)" not in joinery
    for bad in ("New York", "Instrument Serif", "Courier", "Inter", "Roboto"):
        assert bad not in css

    wm = fct.get_kinocut_wordmark_svg()
    wm_node = ET.fromstring(wm)  # noqa: S314 - static local SVG generator output
    assert (
        wm_node.tag == "svg"
        and wm_node.attrib.get("role") == "img"
        and wm_node.attrib.get("aria-label") == "Kinocut"
        and "http://" not in wm
        and "https://" not in wm
    )
    fonts_css = fct.build_brand_fonts_css()
    assert "@font-face" in fonts_css and "data:font/woff2;base64," in fonts_css
    assert all(name in fonts_css for name in ("Space Grotesk", "Plus Jakarta Sans"))
    base_css = _strip_a11y_blocks(css)
    assert "!important" not in base_css, f"Unexpected base-layer !important: {base_css}"

    plates = [fct.get_plate_spec(s.id, "dark") for s in fct.FILM_CHEMISTRY_SYSTEM_LIST]
    assert all(p.pattern_svg_uri == "none" for p in plates)
    for s in fct.FILM_CHEMISTRY_SYSTEM_LIST:
        crest = fct.get_lab_crest_svg(s.id, 24)
        node = ET.fromstring(crest)  # noqa: S314 - static local SVG generator output
        assert (
            node.tag == "svg"
            and node.attrib.get("viewBox") == "0 0 28 28"
            and "http://" not in crest
            and "https://" not in crest
        )
    assert len({p.corner_svg for p in plates}) == len({p.range_thumb_svg for p in plates}) == 3
    assert {p.joinery_kind for p in plates} == {"vernier-l-reticle", "capillary-meniscus", "guillotine-chamfer"}


def test_inspector_popup_parity_design_doc_and_zero_network() -> None:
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
    assert all(
        k in ij
        for k in (
            "kinocut.theme.pref",
            "kinocut.theme.presence",
            "kinocut.theme.halation",
            ".crest-well svg",
            "data-kc-crest",
            "kc-ambient-bleed",
            "hero-poster",
            "Escape",
        )
    )

    popup_css = (ROOT / "extensions" / "chrome" / "popup.css").read_text(encoding="utf-8")
    m_gen = re.search(
        r"/\* BEGIN GENERATED THEME CSS \*/\n(.*?)\n/\* END GENERATED THEME CSS \*/",
        popup_css,
        re.DOTALL,
    )
    assert m_gen is not None, "popup.css missing generated theme markers"
    assert m_gen.group(1) == fct.build_popup_theme_css(), "popup.css drifted from build_popup_theme_css()"
    popup_base = _strip_a11y_blocks(popup_css)
    for forbidden in (".kc-bezel", ".kc-film", "--kc-plate-cones"):
        for line in popup_base.splitlines():
            if forbidden in line:
                assert "!important" not in line, f"Unexpected !important in popup.css: {line}"
    assert "white-space: pre" in popup_css and "word-break: normal" in popup_css
    assert "background: var(--kc-warn-bg)" not in popup_css.split('.pill[data-state="warn"]', 1)[0]

    popup_js = (ROOT / "extensions" / "chrome" / "popup.js").read_text(encoding="utf-8")
    assert "650nm Finishing Bay" in popup_js and "kinocut.theme.pref" in popup_js
    assert "innerHTML" not in popup_js and "outerHTML" not in popup_js

    doc = (ROOT / "docs" / "DESIGN-SYSTEM.md").read_text(encoding="utf-8")
    assert "review_ui_assets.py" not in doc and "Beer-Lambert" not in doc and "650nm Finishing Bay" in doc
    for s in fct.FILM_CHEMISTRY_SYSTEM_LIST:
        assert s.id in doc
        for pol in fct.VALID_POLARITIES:
            t = s.modes[pol]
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
        for b in (ih, ij, compact, card, review, popup_css, fct.build_all_states_css())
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


def test_save_theme_config_chmods_the_file_it_wrote_not_whatever_the_name_points_at(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KINOCUT_DATA_DIR", str(tmp_path))
    _resolve_override.cache_clear()
    theirs = tmp_path / "theirs.txt"
    theirs.write_text("kept by hand\n", encoding="utf-8")
    theirs.chmod(0o644)
    real_replace = os.replace

    def replace_and_substitute(tmp: str, path: object) -> None:
        real_replace(tmp, path)  # Kinocut's own file lands, closed down by the descriptor's fchmod
        assert stat.S_IMODE(os.lstat(path).st_mode) == 0o600, "the file Kinocut wrote carries 0600"
        os.unlink(path)
        os.symlink(theirs, path)  # a rival swaps a symlink in before the old by-path chmod could land

    monkeypatch.setattr(os, "replace", replace_and_substitute)
    try:
        fct.save_theme_config(system="silver-halide")
    finally:
        _resolve_override.cache_clear()
    assert stat.S_IMODE(theirs.stat().st_mode) == 0o644, "the chmod followed the substitution onto someone else's file"


def _extract_inline_styles(html_doc: str) -> str:
    return "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html_doc, re.S))


def _assert_no_consumer_theme_overrides(surface_name: str, css: str, generated_blocks: tuple[str, ...]) -> None:
    stripped = css
    for gen in generated_blocks:
        stripped = stripped.replace(gen, "")
    assert "{{" not in stripped, f"{surface_name} emits malformed double-open-brace CSS"
    assert "rgba(var(--kc-" not in stripped, f"{surface_name} uses invalid comma alpha with space-separated --kc-*-rgb"
    depth = 0
    for ch in stripped:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            assert depth >= 0, f"{surface_name} has unmatched closing brace in CSS"
    assert depth == 0, f"{surface_name} has unclosed CSS brace (depth={depth})"
    assert not re.search(r"[^{}@\s][^{};]*\{\s*\{", stripped), f"{surface_name} has selector{{{{ malformed CSS"
    for token in ("--kc-plate-cones", "--kc-d0-min", "--kc-d1-min", "--kc-d2-min", "--kc-d3-min", "--kc-d4-min"):
        assert token not in stripped, f"{surface_name} overrides {token} outside generated theme CSS"
    base = _strip_a11y_blocks(stripped)
    for sel, decls in re.findall(r"([^{}]+)\{([^{}]+)\}", base):
        if "!important" not in decls:
            continue
        sel_clean = sel.strip()
        allowed = (sel_clean == ".hidden", "video::-webkit-media-controls" in sel_clean)
        assert any(allowed), f"{surface_name} has disallowed base !important in {sel_clean!r}: {decls}"


def test_shipped_html_css_cascade_and_no_consumer_overrides(tmp_path: Path) -> None:
    from kinocut.audio_sync import audition

    review_html = _render_review_html(timeline_name="timeline.json", session_name=None).decode("utf-8")
    card_html = render_review_card(
        title="clip.mp4",
        facts={"Resolution": "1280x720", "FPS": "24"},
        images=[],
        actions=[("Approve", "Approve clip.mp4")],
    )
    popup_css = (ROOT / "extensions" / "chrome" / "popup.css").read_text(encoding="utf-8")
    aud_html_path = tmp_path / "audition.html"
    audition._write_page(
        aud_html_path,
        "picture.mp4",
        [{"display_label": "Mix A", "measured_lufs": -16.0, "measured_rms_dbfs": -18.0}],
        [],
        [None, None],
    )
    aud_html = aud_html_path.read_text(encoding="utf-8")
    generated = (fct.build_all_states_css(), fct.build_popup_theme_css(), fct.build_compact_card_style())

    _assert_no_consumer_theme_overrides("review_ui", _extract_inline_styles(review_html), generated)
    _assert_no_consumer_theme_overrides("audition", _extract_inline_styles(aud_html), generated)
    _assert_no_consumer_theme_overrides("review_card", _extract_inline_styles(card_html), generated)
    _assert_no_consumer_theme_overrides("popup.css", popup_css, generated)
