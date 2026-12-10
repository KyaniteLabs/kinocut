"""Content repurposing orchestration for platform-ready video packages."""

from __future__ import annotations

import contextlib
import importlib.util
import inspect
import json
import logging
import os
import shutil
from collections.abc import Sequence
from tempfile import TemporaryDirectory
from typing import Any

from ._install_hints import pip_install_hint
from .defaults import DEFAULT_OVERLAY_CAPTION_GAP_DIVISOR, DEFAULT_QUALITY_GATE_SCORE
from .engine_audio_normalize import normalize_audio
from .engine_export import export_video
from .engine_probe import probe
from .engine_resize import VALID_FIT_MODES, resize
from .engine_storyboard import storyboard
from .engine_subtitles import burn_subtitles
from .engine_thumbnail import thumbnail
from .errors import MCPVideoError
from .ffmpeg_helpers import _atomic_artifact, _open_staged_writer, _validate_artifact_path, _validate_input_path
from .json_artifacts import load_json_artifact
from .limits import MAX_CLI_JSON_ARTIFACT_BYTES
from .output_ledger import owns as owns_output
from .paths import _auto_output_dir
from .quality_guardrails import assert_quality
from .repurpose_policy import repurpose_release_policy
from .subtitle_layout import ass_timestamp, measure_caption_ink, safe_bounds
from .subtitles_common import filter_safe_ass_workdir

logger = logging.getLogger(__name__)

_CAPTION_BLOCKS = frozenset({"captions-bounce", "captions-slam", "captions-karaoke", "captions-minimal"})
_OVERLAY_BLOCKS = frozenset({"tiktok-follow", "instagram-follow", "yt-lower-third", "logo-outro"})
_OVERLAY_LABELS = {
    "tiktok-follow": "Follow for more",
    "instagram-follow": "Follow for more",
    "yt-lower-third": "Subscribe for more",
    "logo-outro": "Thanks for watching",
}


PLATFORM_PRESETS: dict[str, dict[str, Any]] = {
    "youtube": {
        "aspect_ratio": "16:9",
        "width": 1920,
        "height": 1080,
        "target_lufs": -16.0,
        "max_duration": None,
        "hyperframes_blocks": ["yt-lower-third", "logo-outro"],
    },
    "youtube-shorts": {
        "aspect_ratio": "9:16",
        "width": 1080,
        "height": 1920,
        "target_lufs": -14.0,
        "max_duration": 180,
        "hyperframes_blocks": ["captions-slam", "yt-lower-third"],
    },
    "tiktok": {
        "aspect_ratio": "9:16",
        "width": 1080,
        "height": 1920,
        "target_lufs": -14.0,
        "max_duration": 600,
        "hyperframes_blocks": ["captions-bounce", "tiktok-follow"],
    },
    "instagram-reel": {
        "aspect_ratio": "9:16",
        "width": 1080,
        "height": 1920,
        "target_lufs": -14.0,
        "max_duration": 90,
        "hyperframes_blocks": ["captions-karaoke", "instagram-follow"],
    },
    "instagram-post": {
        "aspect_ratio": "1:1",
        "width": 1080,
        "height": 1080,
        "target_lufs": -14.0,
        "max_duration": 60,
        "hyperframes_blocks": ["captions-minimal", "instagram-follow"],
    },
}


def _select_platforms(platforms: list[str] | None) -> list[str]:
    selected = platforms or list(PLATFORM_PRESETS)
    unknown = [platform for platform in selected if platform not in PLATFORM_PRESETS]
    if unknown:
        raise MCPVideoError(
            f"Unknown repurpose platform(s): {len(unknown)} submitted name(s) were not accepted. "
            f"Available: {', '.join(PLATFORM_PRESETS)}",
            error_type="validation_error",
            code="invalid_platform",
        )
    return selected


# The plan and the render write different files, so rendering a package that
# was planned first never collides with the plan's own manifest.
PLAN_MANIFEST = "repurpose_plan.json"
RENDER_MANIFEST = "repurpose_manifest.json"

# Gate names recorded under ``failed_gates`` when a package is refused. A
# refusal leaves RENDER_MANIFEST in place as its failure record: it names the
# gates that failed and advertises no output.
CAPTION_QA_GATE = "caption_qa"
RELEASE_QUALITY_GATE = "release_quality"
CAPTION_QA_FAILED = "caption_qa_failed"

# The words the caption gate may publish: verdicts and finding kinds. Everything
# else it reports is a count, so no value read out of a caller-built variant can
# reach an error message.
_CAPTION_QA_STATUSES = ("passed", "failed", "unavailable")
_CAPTION_QA_PROFILES = ("vertical", "horizontal", "square")
_CAPTION_QA_FINDINGS = (
    "eof_overflow",
    "gap",
    "missing_text",
    "overlap",
    "overlay_collision",
    "reading_speed",
    "safe_area",
)


def _prepare_output_dir(
    input_path: str,
    output_dir: str | None,
    manifest_name: str,
    *,
    allow_replace_owned: bool = False,
    created: list[str] | None = None,
) -> str:
    output = output_dir or _auto_output_dir(input_path, "repurposed")
    _validate_artifact_path(os.path.join(output, manifest_name), allow_recorded=allow_replace_owned)
    if not os.path.isdir(output):
        os.makedirs(output, exist_ok=True)
        if created is not None:
            created.append(output)
    return output


def _expect(produced: list[str], *paths: str) -> None:
    """Record a new path this run may write, never a pre-existing user artifact."""
    produced.extend(path for path in paths if path and not os.path.lexists(path))


def _discard_failed_render(produced: list[str], created_dirs: list[str], *, package_dir: str) -> tuple[int, int]:
    """Remove everything a failed render wrote; return ``(removed, kept)`` counts.

    A failed package has no manifest, so nothing it rendered may be left behind
    to be published by mistake or to block a retry. Only paths this run recorded
    inside ``package_dir`` are touched; anything else is kept.
    """
    root = os.path.realpath(package_dir)
    removed = kept = 0
    for path in dict.fromkeys(produced):
        resolved = os.path.realpath(path)
        try:
            inside = os.path.commonpath((root, resolved)) == root and resolved != root
        except ValueError:
            inside = False
        if not inside:
            kept += 1
            continue
        try:
            if os.path.isdir(resolved) and not os.path.islink(resolved):
                shutil.rmtree(resolved)
            else:
                os.unlink(resolved)
        except FileNotFoundError:
            removed += 1
        except OSError:
            kept += 1
        else:
            removed += 1
    for path in reversed(created_dirs):
        # rmdir only removes an empty directory: something this run did not write stays.
        with contextlib.suppress(OSError):
            os.rmdir(path)
    return removed, kept


def _variant_filename(platform: str) -> str:
    safe = platform.replace("-", "_")
    return f"{safe}.mp4"


def _write_manifest(
    manifest: dict[str, Any], output_dir: str, manifest_name: str, *, allow_replace_owned: bool = False
) -> str:
    manifest_path = os.path.join(output_dir, manifest_name)
    with (
        _atomic_artifact(manifest_path, allow_recorded=allow_replace_owned) as staged,
        _open_staged_writer(staged) as stream,
    ):
        stream.write(json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8"))
    return manifest_path


def _is_failure_record(path: str) -> bool:
    """True only for a file Kinocut wrote that is this package's own failure record."""
    if os.path.islink(path) or not owns_output(path):
        return False
    try:
        record = load_json_artifact(path, max_bytes=MAX_CLI_JSON_ARTIFACT_BYTES)
    except MCPVideoError:
        return False
    return (
        isinstance(record, dict)
        and record.get("success") is False
        and record.get("gate_passed") is False
        and isinstance(record.get("failed_gates"), list)
        and bool(record["failed_gates"])
    )


def _clear_stale_failure_record(manifest_path: str) -> None:
    """Let a retry start clean by removing Kinocut's own failure record; touch nothing else.

    A refused package leaves the manifest as its failure record, and without this
    the retry would refuse that file as an existing artifact. Only a file the
    output ledger proves Kinocut wrote, whose content is a failure record, goes.
    A successful manifest still needs overwrite consent to be replaced.
    """
    try:
        if _is_failure_record(manifest_path):
            os.unlink(manifest_path)
    except OSError:
        logger.warning("Repurpose failure record could not be cleared", exc_info=True)


def _assert_caption_qa(variant: dict[str, Any]) -> None:
    """Refuse the package when a rendered caption track has no passing QA verdict.

    Only a ``passed`` verdict passes. A ``failed`` verdict, an advisory that
    could not inspect the captions, or no verdict at all all refuse the package:
    a gate without evidence is not a pass.
    """
    captions = variant.get("captions")
    if not isinstance(captions, dict) or captions.get("rendered") is not True:
        return  # nothing was burned, so there is no caption gate to fail
    qa = captions.get("qa")
    if not isinstance(qa, dict):
        qa = {}
    # Only these words and counts are published. The variant carries the caller's
    # own data (platform names, caption paths), so nothing read out of it is
    # repeated to the caller: each word is picked from a closed vocabulary.
    platform = next((name for name in PLATFORM_PRESETS if name == variant.get("platform")), "")
    status = next((word for word in _CAPTION_QA_STATUSES if word == qa.get("status")), "not_evaluated")
    raw = qa.get("findings")
    counts = raw if isinstance(raw, dict) else {}
    findings = {kind: int(counts.get(kind) or 0) for kind in _CAPTION_QA_FINDINGS}
    findings = {kind: count for kind, count in findings.items() if count}
    unlisted = sum(int(value) for value in counts.values() if value) - sum(findings.values())
    if unlisted:
        findings["unlisted"] = unlisted
    cue_count = int(qa.get("cue_count") or 0)
    if status == "passed" and qa.get("passed") is True and not findings:
        return
    if findings:
        reasons = sorted(findings)
        summary = "caption QA failed with " + ", ".join(f"{kind}={findings[kind]}" for kind in reasons)
        summary += f" ({cue_count} cue{'' if cue_count == 1 else 's'})"
    elif status == "failed":
        reasons, summary = ["no_verified_cues"], "caption QA failed with no verified caption cues"
    elif status == "unavailable":
        reasons, summary = ["unavailable"], "caption QA unavailable: the burned captions could not be inspected"
    else:
        reasons, summary = ["not_evaluated"], "caption QA returned no passing verdict for the burned captions"
    failure = {
        "gate": CAPTION_QA_GATE,
        "platform": platform,
        "passed": False,
        "status": status,
        "reasons": reasons,
        "findings": findings,
        "cue_count": cue_count,
        "message": summary,
    }
    raise MCPVideoError(
        f"Quality gate failed: {CAPTION_QA_GATE} ({platform}): {summary}. "
        "Captions must pass caption QA (safe area, reading speed, timing) before a package is released",
        error_type="quality_error",
        code=CAPTION_QA_FAILED,
        suggested_action={
            "auto_fix": False,
            "description": "Shorten or re-time the captions so caption QA passes, then rerun repurpose.",
        },
        details=[failure],
    )


def _gate_record(gate: str, platform: str | None, exc: MCPVideoError) -> dict[str, Any]:
    return {"gate": gate, "platform": platform, "passed": False, "code": exc.code, "message": exc.to_dict()["message"]}


def _gate_failures(exc: Exception, *, platform: str | None) -> list[dict[str, Any]] | None:
    """The failed gate records a refusal names, or ``None`` when the failure is not a gate verdict."""
    if not isinstance(exc, MCPVideoError):
        return None
    if exc.code == CAPTION_QA_FAILED:
        return [dict(record) for record in exc.details or ()] or [_gate_record(CAPTION_QA_GATE, platform, exc)]
    if exc.code == "quality_gate_failed":
        return [_gate_record(RELEASE_QUALITY_GATE, platform, exc)]
    return None


def _pixel_box(value: Any) -> list[int] | None:
    """A closed-vocabulary ``[x, y, w, h]`` of pixel counts, or ``None`` for anything else."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    if any(isinstance(number, bool) or not isinstance(number, int) or number < 0 for number in value):
        return None
    return list(value)


def _sanitize_caption_qa(qa: Any) -> dict[str, Any]:
    """Return a closed-vocabulary copy of a caption QA summary with no caller text or paths."""
    if not isinstance(qa, dict):
        fallback_status = "not_evaluated"
        return {"status": fallback_status, "passed": False, "cue_count": 0, "findings": {}}
    status = next((word for word in _CAPTION_QA_STATUSES if word == qa.get("status")), "not_evaluated")
    raw = qa.get("findings")
    counts = raw if isinstance(raw, dict) else {}
    findings = {kind: int(counts.get(kind) or 0) for kind in _CAPTION_QA_FINDINGS}
    findings = {kind: count for kind, count in findings.items() if count}
    unlisted = sum(int(value) for value in counts.values() if value) - sum(findings.values())
    if unlisted:
        findings["unlisted"] = unlisted
    sanitized: dict[str, Any] = {
        "status": status,
        "passed": qa.get("passed") if qa.get("passed") in (True, False, None) else False,
    }
    if "profile" in qa:
        profile = qa.get("profile")
        if profile is None or profile in _CAPTION_QA_PROFILES:
            sanitized["profile"] = profile
    if "cue_count" in qa:
        sanitized["cue_count"] = int(qa.get("cue_count") or 0)
    if "max_cps" in qa and isinstance(qa.get("max_cps"), int | float) and not isinstance(qa.get("max_cps"), bool):
        sanitized["max_cps"] = float(qa["max_cps"])
    if "overlap_count" in qa:
        sanitized["overlap_count"] = int(qa.get("overlap_count") or 0)
    if "safe_area_violations" in qa:
        sanitized["safe_area_violations"] = int(qa.get("safe_area_violations") or 0)
    # A verdict read from rendered pixels carries its measurements: pixel counts only, nothing else.
    if qa.get("geometry") == "rendered":
        area = _pixel_box(qa.get("safe_area_px"))
        ink = qa.get("cue_ink_px")
        if (
            area is not None
            and isinstance(ink, list)
            and all(box is None or _pixel_box(box) is not None for box in ink)
        ):
            sanitized.update(
                geometry="rendered",
                safe_area_px=area,
                cue_ink_px=[None if box is None else _pixel_box(box) for box in ink],
            )
    if "findings" in qa or findings:
        sanitized["findings"] = findings
    return sanitized


def _refused_variant(variant: dict[str, Any], failed_gates: list[dict[str, Any]]) -> dict[str, Any]:
    """Describe a variant of a refused package without advertising output or leaking paths/caller text."""
    entry = {
        key: variant[key]
        for key in ("platform", "aspect_ratio", "width", "height", "hyperframes_blocks", "omitted_blocks")
        if key in variant
    }
    captions = variant.get("captions")
    if isinstance(captions, dict):
        # Omit path-bearing fields (such as srt_path) and copy only closed-vocabulary caption/QA fields.
        sanitized_captions: dict[str, Any] = {}
        if captions.get("block") in _CAPTION_BLOCKS:
            sanitized_captions["block"] = captions["block"]
        if "rendered" in captions:
            sanitized_captions["rendered"] = bool(captions["rendered"])
        if captions.get("reason") == "no_speech":
            sanitized_captions["reason"] = "no_speech"
        if "qa" in captions:
            raw_qa = captions.get("qa")
            sanitized_captions["qa"] = None if raw_qa is None else _sanitize_caption_qa(raw_qa)
        entry["captions"] = sanitized_captions
    entry["failed_gates"] = [gate for gate in failed_gates if gate.get("platform") == variant.get("platform")]
    return entry


def _write_failure_record(
    manifest: dict[str, Any], package_dir: str, failed_gates: list[dict[str, Any]], exc: Exception
) -> None:
    """Leave the refusal on disk under the manifest name; a missing record must never hide the refusal."""
    source_info = manifest.get("source")
    safe_source = (
        {key: source_info[key] for key in ("duration", "resolution", "aspect_ratio") if key in source_info}
        if isinstance(source_info, dict)
        else {}
    )
    record: dict[str, Any] = {
        "success": False,
        "gate_passed": False,
        "source": safe_source,
        "failed_gates": failed_gates,
        "error": exc.to_dict() if isinstance(exc, MCPVideoError) else {"type": "internal_error", "code": "unknown"},
        "variants": [_refused_variant(variant, failed_gates) for variant in manifest["variants"]],
    }
    try:
        # Cleanup may have removed a package directory this run created.
        os.makedirs(package_dir, exist_ok=True)
        _write_manifest(record, package_dir, RENDER_MANIFEST, allow_replace_owned=True)
    except Exception:
        logger.warning("Repurpose failure record could not be written", exc_info=True)


def _captions_ready(captions_srt: str | None = None) -> bool:
    if captions_srt:
        return True
    backend = (os.environ.get("KINOCUT_ASR_BACKEND") or "whisper").strip().lower()
    if backend == "lfm3-audio":
        return True
    return importlib.util.find_spec("whisper") is not None


def _resolve_variant_blocks(
    preset_blocks: list[str], *, has_audio: bool, captions_ready: bool
) -> tuple[list[str], list[dict[str, str]], list[str]]:
    active: list[str] = []
    omitted: list[dict[str, str]] = []
    for block in preset_blocks:
        if block in _CAPTION_BLOCKS:
            if not has_audio:
                omitted.append({"block": block, "reason": "source has no audio stream"})
                continue
            if not captions_ready:
                omitted.append({"block": block, "reason": f"requires whisper ({pip_install_hint('transcribe')})"})
                continue
        active.append(block)
    ops = ["resize", "normalize_audio"]
    if any(b in _CAPTION_BLOCKS for b in active):
        ops.append("burn_captions")
    if any(b in _OVERLAY_BLOCKS for b in active):
        ops.append("render_overlays")
    ops.extend(["export", "thumbnail", "storyboard"])
    return active, omitted, ops


def _build_manifest(
    input_path: str,
    output_dir: str,
    platforms: list[str],
    *,
    render: bool,
    captions_srt: str | None = None,
) -> dict[str, Any]:
    info = probe(input_path)
    has_audio = getattr(info, "audio_codec", None) is not None
    captions_ok = _captions_ready(captions_srt)
    variants: list[dict[str, Any]] = []
    for platform in platforms:
        preset = PLATFORM_PRESETS[platform]
        blocks, omitted, ops = _resolve_variant_blocks(
            list(preset["hyperframes_blocks"]), has_audio=has_audio, captions_ready=captions_ok
        )
        entry: dict[str, Any] = {
            "platform": platform,
            "aspect_ratio": preset["aspect_ratio"],
            "width": preset["width"],
            "height": preset["height"],
            "target_lufs": preset["target_lufs"],
            "max_duration": preset["max_duration"],
            "hyperframes_blocks": blocks,
            "planned_ops": ops,
            "render": render,
            "output_path": os.path.join(output_dir, _variant_filename(platform)),
        }
        if omitted:
            entry["omitted_blocks"] = omitted
        variants.append(entry)
    return {
        "success": True,
        "source": {
            "path": input_path,
            "duration": info.duration,
            "resolution": info.display_resolution,
            "aspect_ratio": info.aspect_ratio,
        },
        "variants": variants,
    }


def _legacy_end_card_margin(height: int) -> int:
    return max(48, round(height * 0.14))


def _end_card_script(blocks: list[str], *, width: int, height: int, duration: float, margin_v: int) -> str:
    """ASS that draws the overlay ``blocks`` as one end card ``margin_v`` pixels above the bottom edge."""
    end = max(0.5, duration)
    span = min(2.5, max(0.5, end * 0.45))
    start_ts = ass_timestamp(max(0.0, end - span))
    end_ts = ass_timestamp(end)
    font_size = max(28, round(min(width, height) * 0.045))
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: EndCard,Arial,{font_size},&H00FFFFFF,&H000000FF,&H00141414,&H88000000,"
        f"-1,0,0,0,100,100,0,0,3,10,0,2,40,40,{margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for block in blocks:
        label = _OVERLAY_LABELS.get(block)
        if label:
            lines.append(f"Dialogue: 0,{start_ts},{end_ts},EndCard,,0,0,0,,{label}")
    return "\n".join(lines) + "\n"


def _write_overlay_ass(
    ass_path: str,
    blocks: list[str],
    *,
    width: int,
    height: int,
    duration: float,
    margin_v: int | None = None,
) -> None:
    """Write the end card script; without ``margin_v`` the card sits at its legacy anchor."""
    if margin_v is None:
        margin_v = _legacy_end_card_margin(height)
    with open(ass_path, "w", encoding="utf-8") as handle:
        handle.write(_end_card_script(blocks, width=width, height=height, duration=duration, margin_v=margin_v))


def _boxes_overlap(a: Sequence[int], b: Sequence[int]) -> bool:
    """True when two ``[x, y, w, h]`` pixel boxes share at least one pixel."""
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _lift_above(box: Sequence[int], caption_ink: Sequence[Sequence[int]], *, gap: int) -> int:
    """Pixels ``box`` must rise to leave ``gap`` free pixels above the highest caption in its columns."""
    tops = [ink[1] for ink in caption_ink if ink[0] < box[0] + box[2] and box[0] < ink[0] + ink[2]]
    if not tops:
        return 0
    return max(0, box[1] + box[3] + gap - min(tops))


def _end_card_margin(
    blocks: list[str], *, width: int, height: int, duration: float, caption_ink: list[list[int]]
) -> tuple[int, int]:
    """``(margin_v, measured caption boxes the end card covers)`` for the card below the captions.

    Captions laid out for the vertical safe area end 192 px above the bottom edge, which is where
    the end card anchors, so the card burned over the middle lines of a three-line cue. The card
    still starts at that anchor; with measured caption ink it is raised to leave a gap above the
    highest caption in its columns, stopping at the top of the title-safe box. Its ink is measured
    with the renderer that burns it, at the margin it returns, so the number of caption boxes it
    still covers is read from pixels. With no measured captions nothing moves.
    """
    from .aivideo.subtitle_qa import PLATFORM_PROFILES

    margin_v = _legacy_end_card_margin(height)

    def drawn() -> list[tuple[int, int, int, int]]:
        script = _end_card_script(blocks, width=width, height=height, duration=duration, margin_v=margin_v)
        if "Dialogue:" not in script:
            return []
        with TemporaryDirectory(prefix="kc_end_card_ink_") as work:
            ink = measure_caption_ink(script, width=width, height=height, workdir=filter_safe_ass_workdir(work))
        return [box for box in ink if box is not None]

    boxes = drawn() if caption_ink else []
    if boxes:
        gap = max(8, height // DEFAULT_OVERLAY_CAPTION_GAP_DIVISOR)
        lift = max(_lift_above(box, caption_ink, gap=gap) for box in boxes)
        if lift:
            safe_top = safe_bounds(PLATFORM_PROFILES["vertical"])[1]
            margin_v = max(margin_v, min(margin_v + lift, height - safe_top - max(box[3] for box in boxes)))
            boxes = drawn()
    covered = sum(1 for ink in caption_ink if any(_boxes_overlap(ink, box) for box in boxes))
    return margin_v, covered


def _caption_ink(variant: dict[str, Any]) -> list[list[int]]:
    """Ink boxes measured on the captions burned for ``variant``; empty when none were measured."""
    captions = variant.get("captions")
    qa = captions.get("qa") if isinstance(captions, dict) else None
    ink = qa.get("cue_ink_px") if isinstance(qa, dict) else None
    if not isinstance(ink, list):
        return []
    return [measured for box in ink if (measured := _pixel_box(box)) is not None]


def _fail_caption_qa(qa: Any, kind: str, count: int) -> dict[str, Any]:
    """A caption QA verdict with one more failed finding, for a defect the burn could not see."""
    failed = dict(qa) if isinstance(qa, dict) else {}
    failed["status"], failed["passed"] = "failed", False
    findings = failed.get("findings")
    findings = dict(findings) if isinstance(findings, dict) else {}
    findings[kind] = int(findings.get(kind) or 0) + count
    failed["findings"] = findings
    return failed


def _apply_variant_blocks(
    video_path: str,
    platform_dir: str,
    variant: dict[str, Any],
    *,
    captions_srt: str | None = None,
    produced: list[str] | None = None,
) -> str:
    current = video_path
    if not os.path.isfile(current):
        variant["rendered_blocks"] = []
        return current
    blocks = variant.get("hyperframes_blocks", [])
    rendered: list[str] = []
    cap_block = next((b for b in blocks if b in _CAPTION_BLOCKS), None)
    if cap_block is not None:
        srt_path = captions_srt
        if srt_path is None:
            from .ai_engine import ai_transcribe

            candidate_srt = os.path.join(platform_dir, "captions.srt")
            if produced is not None:
                _expect(produced, candidate_srt)
            tx = ai_transcribe(current, output_srt=candidate_srt, model="base")
            if tx.get("transcript", "").strip() and tx.get("segments"):
                srt_path = candidate_srt
        if srt_path is not None and os.path.isfile(srt_path):
            qa_prof = "vertical" if variant["aspect_ratio"] == "9:16" else None
            if produced is not None:
                _expect(produced, os.path.join(platform_dir, "03_captioned.mp4"))
            burned, qa = burn_subtitles(
                current,
                srt_path,
                output_path=os.path.join(platform_dir, "03_captioned.mp4"),
                check_captions=True,
                # 9:16 captions are laid out for the vertical safe area and judged from rendered ink;
                # other aspects keep the legacy style and an estimated verdict.
                caption_profile=qa_prof,
            )
            current = burned.output_path
            rendered.append(cap_block)
            variant["captions"] = {"block": cap_block, "rendered": True, "srt_path": srt_path, "qa": qa}
        else:
            variant["captions"] = {"block": cap_block, "rendered": False, "reason": "no_speech"}

    overlay_blocks = [b for b in blocks if b in _OVERLAY_BLOCKS]
    if overlay_blocks:
        info = probe(current)
        ass_path = os.path.join(platform_dir, "overlays.ass")
        if produced is not None:
            _expect(produced, ass_path, os.path.join(platform_dir, "04_overlaid.mp4"))
        size = {"width": variant["width"], "height": variant["height"]}
        margin_v, covered = _end_card_margin(
            overlay_blocks, duration=info.duration, caption_ink=_caption_ink(variant), **size
        )
        if covered:
            # The card cannot be placed without covering caption ink: refuse before burning either.
            variant["captions"]["qa"] = _fail_caption_qa(variant["captions"].get("qa"), "overlay_collision", covered)
            _assert_caption_qa(variant)
        _write_overlay_ass(ass_path, overlay_blocks, duration=info.duration, margin_v=margin_v, **size)
        overlaid, _ = burn_subtitles(
            current,
            ass_path,
            output_path=os.path.join(platform_dir, "04_overlaid.mp4"),
        )
        current = overlaid.output_path
        rendered.extend(overlay_blocks)
    variant["rendered_blocks"] = rendered
    return current


def repurpose_plan(
    input_path: str,
    output_dir: str | None = None,
    platforms: list[str] | None = None,
) -> dict[str, Any]:
    """Create a dry-run manifest for a local content repurposing package."""
    input_path = _validate_input_path(input_path)
    selected = _select_platforms(platforms)
    package_dir = _prepare_output_dir(input_path, output_dir, PLAN_MANIFEST, allow_replace_owned=True)
    manifest = _build_manifest(input_path, package_dir, selected, render=False)
    manifest["manifest_path"] = _write_manifest(manifest, package_dir, PLAN_MANIFEST, allow_replace_owned=True)
    return manifest


def _release_checkpoint(
    video_path: str,
    output_dir: str,
    min_score: float,
    *,
    profile: str | None = None,
    profile_reason: str | None = None,
    produced: list[str] | None = None,
) -> dict[str, Any]:
    quality = assert_quality(
        video_path,
        min_score=min_score,
        profile=profile,
        profile_reason=profile_reason,
    )
    review_dir = os.path.join(output_dir, "release_review")
    if produced is not None:
        _expect(produced, review_dir)
    os.makedirs(review_dir, exist_ok=True)
    thumb = thumbnail(video_path, output_path=os.path.join(review_dir, "thumbnail.jpg"))
    board = storyboard(video_path, output_dir=os.path.join(review_dir, "storyboard"), frame_count=4)
    return {
        "quality": quality,
        "thumbnail": thumb.output_path,
        "storyboard": board.model_dump() if hasattr(board, "model_dump") else board,
        "review_required": True,
    }


def _render_variant(
    input_path: str,
    platform_dir: str,
    variant: dict[str, Any],
    *,
    fit_mode: str,
    captions_srt: str | None,
    include_release_checkpoint: bool,
    min_score: float,
    profile: str | None,
    profile_reason: str | None,
    produced: list[str],
) -> None:
    resize_kwargs: dict[str, Any] = {
        "aspect_ratio": variant["aspect_ratio"],
        "output_path": os.path.join(platform_dir, "01_resized.mp4"),
    }
    resize_params = inspect.signature(resize).parameters
    if "fit_mode" in resize_params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in resize_params.values()):
        resize_kwargs["fit_mode"] = fit_mode
    _expect(produced, resize_kwargs["output_path"])
    resized = resize(input_path, **resize_kwargs)
    _expect(produced, resized.output_path)
    normalized_path = os.path.join(platform_dir, "02_normalized.mp4")
    _expect(produced, normalized_path)
    normalized = normalize_audio(resized.output_path, target_lufs=variant["target_lufs"], output_path=normalized_path)
    _expect(produced, normalized.output_path)
    staged_video = _apply_variant_blocks(
        normalized.output_path, platform_dir, variant, captions_srt=captions_srt, produced=produced
    )
    _assert_caption_qa(variant)  # before export: a caption track without a passing verdict is never packaged
    _expect(produced, variant["output_path"])
    exported = export_video(staged_video, output_path=variant["output_path"], quality="high", format="mp4")
    variant["output_path"] = exported.output_path
    variant_thumb = os.path.join(platform_dir, "thumbnail.jpg")
    variant_board = os.path.join(platform_dir, "storyboard")
    _expect(produced, variant_thumb, variant_board)
    variant["thumbnail"] = thumbnail(exported.output_path, output_path=variant_thumb).output_path
    variant["storyboard"] = storyboard(exported.output_path, output_dir=variant_board, frame_count=4).model_dump()
    if include_release_checkpoint:
        ckpt_kwargs: dict[str, Any] = {"min_score": min_score, "produced": produced}
        if profile is not None or profile_reason is not None:
            ckpt_kwargs["profile"] = profile
            ckpt_kwargs["profile_reason"] = profile_reason
        variant["release_checkpoint"] = _release_checkpoint(
            exported.output_path,
            os.path.join(platform_dir, "checkpoint"),
            **ckpt_kwargs,
        )


def repurpose(
    input_path: str,
    output_dir: str | None = None,
    platforms: list[str] | None = None,
    include_release_checkpoint: bool = True,
    min_score: float = DEFAULT_QUALITY_GATE_SCORE,
    profile: str | None = None,
    profile_reason: str | None = None,
    *,
    fit_mode: str = "crop",
    captions_srt: str | None = None,
) -> dict[str, Any]:
    """Render a local content repurposing package and manifest.

    The package is all-or-nothing: a failed run removes every media file it
    rendered, so no variant is left behind without a manifest and a retry starts
    clean. A failed gate is recorded: the manifest stays as a failure record that
    names the failed gates, and the next run replaces it.
    """
    if fit_mode not in VALID_FIT_MODES:
        raise MCPVideoError(
            "fit_mode must be crop, blur, reframe, or pad",
            error_type="validation_error",
            code="invalid_parameter",
        )
    policy = repurpose_release_policy(include_release_checkpoint, min_score)
    input_path = _validate_input_path(input_path)
    selected = _select_platforms(platforms)
    created_dirs: list[str] = []
    package_dir = output_dir or _auto_output_dir(input_path, "repurposed")
    _clear_stale_failure_record(os.path.join(package_dir, RENDER_MANIFEST))
    package_dir = _prepare_output_dir(
        input_path, package_dir, RENDER_MANIFEST, allow_replace_owned=True, created=created_dirs
    )
    manifest = _build_manifest(input_path, package_dir, selected, render=True, captions_srt=captions_srt)
    produced: list[str] = []
    platform: str | None = None

    try:
        for variant in manifest["variants"]:
            platform = str(variant["platform"])
            platform_dir = os.path.join(package_dir, variant["platform"])
            if not os.path.isdir(platform_dir):
                created_dirs.append(platform_dir)
            os.makedirs(platform_dir, exist_ok=True)
            _render_variant(
                input_path,
                platform_dir,
                variant,
                fit_mode=fit_mode,
                captions_srt=captions_srt,
                include_release_checkpoint=policy.include_release_checkpoint,
                min_score=policy.min_score,
                profile=profile,
                profile_reason=profile_reason,
                produced=produced,
            )
    except Exception as exc:
        removed, kept = _discard_failed_render(produced, created_dirs, package_dir=package_dir)
        logger.warning("Repurpose failed: removed %d rendered path(s), kept %d", removed, kept)
        failed_gates = _gate_failures(exc, platform=platform)
        if failed_gates is not None:
            _write_failure_record(manifest, package_dir, failed_gates, exc)
        raise

    manifest["manifest_path"] = _write_manifest(manifest, package_dir, RENDER_MANIFEST, allow_replace_owned=True)
    return manifest
