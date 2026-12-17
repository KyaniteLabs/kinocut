"""Static guards for the Hermes Desktop half of the Kinocut plugin.

plugin.js is plain uncompiled ESM loaded by Hermes Desktop; its SDK imports cannot
resolve here, so these tests check the contract rules from the Desktop plugin SDK
(opt-in, theme tokens only, tracked timers) without executing it.
"""

import re
from pathlib import Path

from kinocut.aivideo.subtitle_qa import PLATFORM_PROFILES
from kinocut.subtitle_layout import plan_caption_layout, safe_bounds

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "kinocut" / "desktop" / "plugin.js"


def _source() -> str:
    return PLUGIN.read_text(encoding="utf-8")


def _vertical_guides() -> dict[str, dict[str, float]]:
    """The ``'9:16'`` entries of ``SAFE_ZONE_RECTS`` in plugin.js, each keyed by its label."""
    block = re.search(r"'9:16':\s*\[(.*?)\n  \]", _source(), re.S)
    assert block is not None, "9:16 guide list not found"
    guides: dict[str, dict[str, float]] = {}
    for entry in re.findall(r"\{([^{}]*)\}", block.group(1)):
        label = re.search(r"label:\s*'([^']+)'", entry)
        assert label is not None, "9:16 guide entry without a label"
        guides[label.group(1)] = {key: float(value) for key, value in re.findall(r"(\w+):\s*(\d+(?:\.\d+)?)", entry)}
    return guides


def test_plugin_ships_beside_mcp_json() -> None:
    assert PLUGIN.is_file()
    assert (PLUGIN.parent.parent / "mcp.json").is_file()


def test_plugin_is_opt_in() -> None:
    assert re.search(r"defaultEnabled:\s*false", _source())


def test_plugin_has_no_hardcoded_colours() -> None:
    src = _source()
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", src)
    assert not re.search(r"\b(?:rgba?|hsla?|oklch)\(", src)


def test_plugin_uses_only_resolvable_imports() -> None:
    specs = re.findall(r"""^\s*import\b[^'"]*['"]([^'"]+)['"]""", _source(), re.M)
    assert specs
    assert set(specs) <= {"@hermes/plugin-sdk", "react", "react/jsx-runtime"}


def test_plugin_uses_scoped_timers_only() -> None:
    src = _source()
    assert not re.search(r"\bwindow\.(?:setTimeout|setInterval|addEventListener)\b", src)
    for match in re.finditer(r"(?<![\w.])(setTimeout|setInterval)\(", src):
        raise AssertionError(f"bare {match.group(1)}( outside ctx.")


def test_plugin_does_no_top_level_work() -> None:
    src = _source()
    assert not re.search(r"^\s*await\b", src, re.M)


def test_vertical_caption_lines_are_pinned_and_ordered() -> None:
    """A 9:16 caption has three bottom lines that differ by design; each number is pinned and so is their order.

    78 % is the desktop guide's caption band (a keep-out whose source is unrecorded), 90 % is where Kinocut
    draws a vertical caption's ink bottom, and 92 % is the bottom of the title-safe box the safe-area check
    enforces. The guide's check line must equal the check's own line, so a silent change to either source
    fails here.
    """
    guides = _vertical_guides()
    band = guides["caption band"]
    band_bottom = band["y"] + band["height"]
    check_line = guides["caption check line"]
    vertical = PLATFORM_PROFILES["vertical"]

    assert (band["y"], band_bottom) == (66, 78)
    assert vertical.subtitle_anchor_y_pct == 0.90
    assert (check_line["y1"], check_line["y2"]) == (92, 92)
    assert vertical.title_safe_margin_pct == 0.08
    assert check_line["y1"] == (1 - vertical.title_safe_margin_pct) * 100
    assert band_bottom < vertical.subtitle_anchor_y_pct * 100 < check_line["y1"]

    # On the 1080x1920 frame: the measured cue "The lights come on." (ink box [287, 1664, 504, 64]) is planned
    # with its ink bottom on the anchor, under the band and inside the check's line.
    left, top, right, bottom = safe_bounds(vertical)
    plan = plan_caption_layout("The lights come on.", profile=vertical)
    ink_bottom = plan.y + plan.height
    assert (left, top, right, bottom) == (86, 154, 994, 1766)
    assert ink_bottom == round(vertical.subtitle_anchor_y_pct * vertical.display_height) == 1664 + 64
    assert band_bottom / 100 * vertical.display_height < ink_bottom <= bottom
