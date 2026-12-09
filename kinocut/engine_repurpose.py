"""Content repurposing orchestration for platform-ready video packages."""

from __future__ import annotations

import contextlib
import importlib.util
import inspect
import json
import logging
import os
import shutil
from typing import Any

from ._install_hints import pip_install_hint
from .defaults import DEFAULT_QUALITY_GATE_SCORE
from .engine_audio_normalize import normalize_audio
from .engine_export import export_video
from .engine_probe import probe
from .engine_resize import VALID_FIT_MODES, resize
from .engine_storyboard import storyboard
from .engine_subtitles import burn_subtitles
from .engine_thumbnail import thumbnail
from .errors import MCPVideoError
from .ffmpeg_helpers import _atomic_artifact, _open_staged_writer, _validate_artifact_path, _validate_input_path
from .paths import _auto_output_dir
from .quality_guardrails import assert_quality
from .repurpose_policy import repurpose_release_policy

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


def _ass_timestamp(seconds: float) -> str:
    cs = max(0, round(seconds * 100))
    hours, rem = divmod(cs, 360000)
    minutes, rem = divmod(rem, 6000)
    secs, centis = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{centis:02d}"


def _write_overlay_ass(ass_path: str, blocks: list[str], *, width: int, height: int, duration: float) -> None:
    end = max(0.5, duration)
    span = min(2.5, max(0.5, end * 0.45))
    start_ts = _ass_timestamp(max(0.0, end - span))
    end_ts = _ass_timestamp(end)
    font_size = max(28, round(min(width, height) * 0.045))
    margin_v = max(48, round(height * 0.14))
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
    with open(ass_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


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
                qa_profile=qa_prof,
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
        _write_overlay_ass(
            ass_path, overlay_blocks, width=variant["width"], height=variant["height"], duration=info.duration
        )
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

    The package is all-or-nothing: a failed run removes every file it rendered,
    so no variant is left behind without a manifest and a retry starts clean.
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
    package_dir = _prepare_output_dir(
        input_path, output_dir, RENDER_MANIFEST, allow_replace_owned=True, created=created_dirs
    )
    manifest = _build_manifest(input_path, package_dir, selected, render=True, captions_srt=captions_srt)
    produced: list[str] = []

    try:
        for variant in manifest["variants"]:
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
    except Exception:
        removed, kept = _discard_failed_render(produced, created_dirs, package_dir=package_dir)
        logger.warning("Repurpose failed: removed %d rendered path(s), kept %d", removed, kept)
        raise

    manifest["manifest_path"] = _write_manifest(manifest, package_dir, RENDER_MANIFEST, allow_replace_owned=True)
    return manifest
