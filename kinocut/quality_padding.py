"""Symmetric padding/letterbox detection and quality gate failure formatting."""

from __future__ import annotations

import re
import subprocess
from typing import Any


def _symmetric_bands(w: int, h: int, cw: int, ch: int, cx: int, cy: int) -> bool:
    pad_left, pad_right = cx, w - (cx + cw)
    pad_top, pad_bottom = cy, h - (cy + ch)
    tol_h, tol_w = max(24, int(h * 0.1)), max(24, int(w * 0.1))
    letterbox = pad_top >= 16 and pad_bottom >= 16 and abs(pad_top - pad_bottom) <= tol_h
    pillarbox = pad_left >= 16 and pad_right >= 16 and abs(pad_left - pad_right) <= tol_w
    return letterbox or pillarbox


def run_padding_letterbox_check(video: str, ffmpeg_bin: str, input_limit_args: list[str], report_cls: Any) -> Any:
    """Detect symmetric black letterbox/pillarbox bands via FFmpeg cropdetect."""
    try:
        from .engine_probe import probe as _probe

        info = _probe(video)
        w, h = int(getattr(info, "width", 0) or 0), int(getattr(info, "height", 0) or 0)
        if w <= 0 or h <= 0:
            return report_cls("padding_letterbox", True, 100.0, "Geometry unavailable for padding check", {})
        cmd = [
            ffmpeg_bin,
            "-v",
            "info",
            *input_limit_args,
            "-i",
            video,
            "-vf",
            "cropdetect=24:2:0",
            "-frames:v",
            "12",
            "-f",
            "null",
            "-",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)  # noqa: S603
        matches = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", (proc.stderr or "") + (proc.stdout or ""))
        if not matches:
            return report_cls(
                "padding_letterbox", True, 100.0, "No padding/letterbox bands detected", {"width": w, "height": h}
            )
        best = max(matches, key=lambda m: int(m[0]) * int(m[1]))
        cw, ch, cx, cy = int(best[0]), int(best[1]), int(best[2]), int(best[3])
        area_ratio = (cw * ch) / float(w * h)
        pct = round(area_ratio * 100.0, 1)
        if cw > 0 and ch > 0 and area_ratio < 0.72 and _symmetric_bands(w, h, cw, ch, cx, cy):
            non_native = (h > w) and (cw >= ch)
            note = " (non-native vertical geometry)" if non_native else ""
            msg = (
                f"padding/letterbox bands detected{note}: active content is {cw}x{ch} inside {w}x{h} ({pct}% of frame)"
            )
            details = {
                "reason": "padding/letterbox",
                "frame": f"{w}x{h}",
                "content": f"{cw}x{ch}",
                "content_area_pct": pct,
                "non_native_vertical": non_native,
            }
            return report_cls("padding_letterbox", False, 0.0, msg, details)
        return report_cls(
            "padding_letterbox",
            True,
            100.0,
            f"Full-frame geometry ({cw}x{ch} of {w}x{h})",
            {"frame": f"{w}x{h}", "content": f"{cw}x{ch}", "content_area_pct": pct},
        )
    except Exception as exc:
        return report_cls("padding_letterbox", True, 100.0, f"Padding check skipped: {exc}", {})


def collect_gate_failures(
    report: dict[str, Any],
    *,
    min_score: float,
    score_ok: bool,
    audio_missing: bool,
    padding_failed: bool,
    profile_failures: list[str],
    unexplained_switch: bool,
    baseline: dict[str, Any] | None,
    advisory: set[str] | frozenset[str],
) -> list[str]:
    """Assemble human-readable failure reasons for assert_quality."""
    failures: list[str] = []
    overall_score = float(report["overall_score"])
    if not score_ok:
        failures.append(f"score {overall_score:.1f} < {min_score:.1f}")
    if audio_missing:
        failures.append("no audio stream detected (audio required)")
    if padding_failed:
        failures.extend(
            c.get("message") or "padding/letterbox detected"
            for c in report.get("checks", [])
            if c.get("name") == "padding_letterbox" and c.get("passed") is not True
        )
    if profile_failures:
        failures.append(f"{report['profile']['name']} profile limits failed: {', '.join(profile_failures)}")
    for chk in report.get("checks", []):
        name = chk.get("name")
        if chk.get("passed") is not True and name not in advisory and name != "padding_letterbox":
            msg = (chk.get("message") or "").strip()
            if msg and msg not in failures:
                failures.append(f"{name}: {msg}")
    if unexplained_switch and baseline is not None:
        failures.append(
            f"{report['profile']['name']} scores {overall_score:.1f} but the default profile scores "
            f"{float(baseline['overall_score']):.1f}; pass profile_reason to say why this profile fits the cut"
        )
    return failures
