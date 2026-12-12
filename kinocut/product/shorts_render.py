"""Review-gated render orchestration for shorts plans.

Fails closed without a current approve decision. Uses existing trim/resize/
audio/caption/thumbnail engines only. No network or posting.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from ..defaults import DEFAULT_AUDIO_NORMALIZE_BITRATE, DEFAULT_AUDIO_NORMALIZE_TRUE_PEAK_DBTP
from ..engine_resize import crop_framing_filter, pad_framing_filter
from ..engine_thumbnail import thumbnail
from ..errors import MCPVideoError
from ..ffmpeg_helpers import (
    _atomic_artifact,
    _open_staged_writer,
    _validate_input_path,
    _validate_output_path,
)
from ..publication import durable_receipt_ownership
from ..subtitle_layout import platform_profile_for
from .captions import CaptionConfig, WordTiming, build_caption_artifact
from .clip_pipeline import clip_moment
from .config import normalise_platform
from .models import CandidateMoment, canonical_dedup_key
from .shorts_plan import RenderRecord, ShortsPlan, ShortsPlanStatus, load_shorts_plan, save_shorts_plan
from .shorts_review import resolve_approved_candidate
from ..validation_errors import rejected_value

build_loudnorm_audio_filter: Any = None

__all__ = ["expected_render_digests", "render_approved_candidate"]


def _file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _candidate_digest(candidate: CandidateMoment) -> str:
    payload = json.dumps(candidate.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _render_digest(
    *,
    source_sha256: str,
    candidate_digest: str,
    platform: str,
    start: float,
    end: float,
    config: dict[str, Any],
    true_peak_dbtp: float,
) -> str:
    material = (
        f"render-v7:{source_sha256}:{candidate_digest}:{platform}:{start}:{end}:"
        f"{true_peak_dbtp}:{json.dumps(config, sort_keys=True, separators=(',', ':'), default=str)}"
    )
    return hashlib.sha256(material.encode()).hexdigest()[:16]


def expected_render_digests(plan: ShortsPlan, candidate: CandidateMoment) -> dict[str, str]:
    """The render digest every platform draft must carry for this exact approved cut.

    Packaging compares stored renders against this, so a render of an earlier
    revision (before a re-approved trim or title edit) is never shipped under
    the new approval.
    """
    cand_digest = _candidate_digest(candidate)
    config = plan.config if isinstance(plan.config, dict) else {}
    expected: dict[str, str] = {}
    for platform in plan.platforms:
        clipped, _rendered, _warning = _clip_bounds(candidate, platform)
        expected[platform] = _render_digest(
            source_sha256=plan.intake.source_sha256,
            candidate_digest=cand_digest,
            platform=platform,
            start=clipped.start_seconds,
            end=clipped.end_seconds,
            config=config,
            true_peak_dbtp=DEFAULT_AUDIO_NORMALIZE_TRUE_PEAK_DBTP,
        )
    return expected


def _words_for(plan: ShortsPlan, candidate: CandidateMoment) -> list[WordTiming]:
    """Prefer real word timings; fall back to even segment splits."""
    segment_ids = {seg.segment_id for seg in plan.transcript if seg.end > candidate.start and seg.start < candidate.end}
    words: list[WordTiming] = []
    if plan.transcript_words:
        for item in plan.transcript_words:
            if item.segment_id not in segment_ids or item.end <= candidate.start or item.start >= candidate.end:
                continue
            start = max(item.start, candidate.start) - candidate.start
            end = min(item.end, candidate.end) - candidate.start
            if end <= start:
                end = start + 0.001
            words.append(WordTiming(word=item.word, start=start, end=end, probability=item.probability))
        if words:
            return words
    for segment in plan.transcript:
        if segment.segment_id not in segment_ids:
            continue
        tokens = segment.text.split()
        if not tokens:
            continue
        step = (segment.end - segment.start) / len(tokens)
        for index, token in enumerate(tokens):
            global_start = segment.start + index * step
            global_end = segment.start + (index + 1) * step
            if global_end <= candidate.start or global_start >= candidate.end:
                continue
            start = max(global_start, candidate.start) - candidate.start
            end = min(global_end, candidate.end) - candidate.start
            words.append(
                WordTiming(word=token, start=start, end=max(end, start + 0.001), probability=segment.confidence)
            )
    return words


def _clip_bounds(candidate: CandidateMoment, platform: str):
    if platform in ("youtube-shorts", "instagram-reel"):
        internal = normalise_platform(platform)
        clipped = clip_moment(candidate, platform=internal)
        label = internal
    else:
        from ..engine_repurpose import PLATFORM_PRESETS

        preset = PLATFORM_PRESETS[platform]
        max_dur = preset.get("max_duration")
        orig_dur = candidate.end - candidate.start
        if max_dur is not None and orig_dur > float(max_dur):
            clipped_end = candidate.start + float(max_dur)
            was_clipped = True
            warn = (
                f"moment {candidate.candidate_id!r} duration {orig_dur:.3f}s exceeded "
                f"{platform} max {float(max_dur):.3f}s; clipped to {float(max_dur):.3f}s"
            )
        else:
            clipped_end = candidate.end
            was_clipped = False
            warn = None
        clipped = SimpleNamespace(
            start_seconds=candidate.start,
            end_seconds=clipped_end,
            original_start_seconds=candidate.start,
            original_end_seconds=candidate.end,
            was_clipped=was_clipped,
            review_warning=warn,
        )
        label = platform
    rendered = candidate.model_copy(
        update={
            "start": clipped.start_seconds,
            "end": clipped.end_seconds,
            "dedup_key": canonical_dedup_key(
                start=clipped.start_seconds,
                end=clipped.end_seconds,
                excerpt=candidate.transcript_excerpt,
                sensitivity=candidate.sensitivity,
            ),
        }
    )
    warning = None
    if clipped.was_clipped or clipped.review_warning is not None:
        warning = clipped.review_warning or (f"moment {candidate.candidate_id!r} clipped for {label}")
    return clipped, rendered, warning


def _payload_for(record: RenderRecord, clipped, *, cache_hit: bool) -> dict[str, Any]:
    payload = record.model_copy(update={"cache_hit": cache_hit}).model_dump(mode="json")
    payload.update(
        {
            "effective_start_seconds": clipped.start_seconds,
            "effective_end_seconds": clipped.end_seconds,
            "original_start_seconds": clipped.original_start_seconds,
            "original_end_seconds": clipped.original_end_seconds,
            "was_clipped": clipped.was_clipped,
            "review_warning": clipped.review_warning,
        }
    )
    return payload


def _render_single_pass(
    *,
    source_path: str,
    final_path: str,
    platform: str,
    start: float,
    end: float,
    audio_cfg: dict[str, Any],
    audio_available: bool,
    caption_cues: list[dict[str, Any]],
    fit_mode: str = "crop",
) -> str:
    from ..engine_repurpose import PLATFORM_PRESETS, _assert_caption_qa
    from ..repurpose_compiled import (
        _prepare_captions_for_variant,
        build_loudnorm_audio_filter as compiled_build_loudnorm_audio_filter,
        render_single_pass,
    )

    loudnorm_fn = build_loudnorm_audio_filter or compiled_build_loudnorm_audio_filter
    preset = PLATFORM_PRESETS.get(platform, PLATFORM_PRESETS["youtube-shorts"])
    width = int(preset["width"])
    height = int(preset["height"])
    framing = pad_framing_filter(width, height) if fit_mode == "pad" else crop_framing_filter(width, height)

    duration = end - start
    audio_filter: str | None = None
    if audio_available:
        fade = float(audio_cfg.get("fade_seconds", 0.05))
        target_lufs = float(audio_cfg.get("lufs", preset["target_lufs"]))
        audio_filter, _warnings = loudnorm_fn(
            source_path,
            target_lufs=target_lufs,
            true_peak_dbtp=DEFAULT_AUDIO_NORMALIZE_TRUE_PEAK_DBTP,
            fade_seconds=fade,
            start=start,
            duration=duration,
        )

    caption_ass_content: str | None = None
    caption_force_style: str | None = None
    if caption_cues:
        caption_profile = platform_profile_for(width, height)
        caption_ass_content, caption_force_style, caption_qa = _prepare_captions_for_variant(
            caption_cues,
            width=width,
            height=height,
            caption_profile=caption_profile,
            legacy_captions=False,
            style=None,
            input_path_for_fallback=source_path,
        )
        _assert_caption_qa(
            {
                "platform": platform,
                "captions": {
                    "rendered": True,
                    "qa": caption_qa,
                    "layout": "safe-area" if caption_profile else "legacy",
                },
            }
        )

    return render_single_pass(
        source_path,
        final_path,
        video_filter=framing,
        audio_filter=audio_filter,
        has_audio=audio_available and audio_filter is not None,
        audio_codec="aac" if audio_available and audio_filter is not None else None,
        audio_bitrate=DEFAULT_AUDIO_NORMALIZE_BITRATE if audio_filter else None,
        start=start,
        duration=duration,
        caption_ass_content=caption_ass_content,
        caption_force_style=caption_force_style,
    ).output_path


def _lookup_cached_render(
    records: list[RenderRecord],
    *,
    candidate_id: str,
    platform: str,
    digest: str,
) -> RenderRecord | None:
    previous = next(
        (
            record
            for record in records
            if record.candidate_id == candidate_id
            and record.platform == platform
            and record.render_digest == digest
            and os.path.isfile(record.output_path)
        ),
        None,
    )
    if previous is not None and previous.output_sha256 is not None:
        try:
            if _file_sha256(previous.output_path) != previous.output_sha256:
                return None
        except OSError:
            return None
    return previous


def _write_platform_captions_srt(
    platform_dir: str,
    plan: ShortsPlan,
    rendered: CandidateMoment,
) -> tuple[str, list[dict[str, Any]]]:
    caption_artifact = build_caption_artifact(_words_for(plan, rendered), config=CaptionConfig())
    caption_cues = [
        {"start": float(cue.start), "end": float(cue.end), "text": cue.text} for cue in caption_artifact.cues
    ]
    srt_path = os.path.join(platform_dir, "captions.srt")
    body = caption_artifact.srt_body
    srt_payload = (body + ("" if body.endswith("\n") else "\n")).encode("utf-8")
    with (
        durable_receipt_ownership(Path(srt_path)),
        _atomic_artifact(srt_path) as staged_srt,
        _open_staged_writer(staged_srt) as stream,
    ):
        stream.write(srt_payload)
    return srt_path, caption_cues


def _render_one_platform(
    plan: ShortsPlan,
    candidate: CandidateMoment,
    *,
    platform: str,
    base_dir: str,
    source_path: str,
    cand_digest: str,
    audio_cfg: dict[str, Any],
    records: list[RenderRecord],
    fit_mode: str = "crop",
) -> tuple[dict[str, Any], RenderRecord | None, str | None]:
    platform_dir = os.path.join(base_dir, platform)
    os.makedirs(platform_dir, exist_ok=True)
    final_path = os.path.join(platform_dir, "vertical.mp4")
    clipped, rendered, warning = _clip_bounds(candidate, platform)
    digest = _render_digest(
        source_sha256=plan.intake.source_sha256,
        candidate_digest=cand_digest,
        platform=platform,
        start=clipped.start_seconds,
        end=clipped.end_seconds,
        config=plan.config if isinstance(plan.config, dict) else {},
        true_peak_dbtp=DEFAULT_AUDIO_NORMALIZE_TRUE_PEAK_DBTP,
    )
    previous = _lookup_cached_render(records, candidate_id=candidate.candidate_id, platform=platform, digest=digest)
    if previous is not None:
        return _payload_for(previous, clipped, cache_hit=True), None, warning

    srt_path, caption_cues = _write_platform_captions_srt(platform_dir, plan, rendered)
    finished = _render_single_pass(
        source_path=source_path,
        final_path=final_path,
        platform=platform,
        start=clipped.start_seconds,
        end=clipped.end_seconds,
        audio_cfg=audio_cfg,
        audio_available=plan.intake.audio_available,
        caption_cues=caption_cues,
        fit_mode=fit_mode,
    )
    thumb = thumbnail(finished, output_path=os.path.join(platform_dir, "thumbnail.jpg")).output_path
    record = RenderRecord(
        candidate_id=candidate.candidate_id,
        platform=platform,  # type: ignore[arg-type]
        output_path=finished,
        render_digest=digest,
        output_sha256=_file_sha256(finished),
        editable_subtitles=srt_path,
        thumbnail_path=thumb,
        cache_hit=False,
    )
    return _payload_for(record, clipped, cache_hit=False), record, warning


def _safe_render_base(plan: ShortsPlan, candidate_id: str, output_path: str | None) -> str:
    """Resolve render output directory under plan.output_dir with write guards."""
    default = os.path.join(plan.output_dir, candidate_id)
    requested = output_path or default
    base = os.path.realpath(os.path.expanduser(requested))
    if os.path.splitext(base)[1]:
        base = os.path.dirname(base)
    # Guard a representative media path so system/symlink/sensitive homes are blocked.
    _validate_output_path(os.path.join(base, "vertical.mp4"))
    output_root = os.path.realpath(os.path.expanduser(plan.output_dir))
    if os.path.commonpath((output_root, base)) != output_root:
        raise MCPVideoError(
            f"Problem: Render output path escapes plan.output_dir. "
            f"Likely cause: {rejected_value(requested)!r} is outside the plan output directory. "
            f"Recovery: Pass a path under the plan output directory.",
            error_type="validation_error",
            code="unsafe_path",
            suggested_action={"auto_fix": False, "description": "Use a directory under plan.output_dir."},
        )
    return base


def render_approved_candidate(
    plan_path_or_dir: str,
    *,
    candidate_id: str,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Render platform drafts for an approved candidate and persist the plan."""
    plan = load_shorts_plan(plan_path_or_dir)
    candidate = resolve_approved_candidate(plan, candidate_id)
    source_path = _validate_input_path(plan.intake.source_path)
    # The review approved specific source bytes. Rendering whatever now sits at
    # that path would label different footage with the reviewed identity.
    if _file_sha256(source_path) != plan.intake.source_sha256:
        raise MCPVideoError(
            "Problem: The source no longer matches the reviewed intake. "
            "Likely cause: the file was replaced or re-exported in place after the plan was proposed. "
            "Recovery: Re-run the proposal stage from the current source and review the new candidates.",
            error_type="validation_error",
            code="shorts_source_changed",
            suggested_action={
                "auto_fix": False,
                "description": "Re-propose the plan; the reviewed source bytes changed.",
            },
        )
    base_dir = _safe_render_base(plan, candidate.candidate_id, output_path)
    os.makedirs(base_dir, exist_ok=True)

    records: list[RenderRecord] = list(plan.renders)
    emitted: list[dict[str, Any]] = []
    warnings: list[str] = []
    cand_digest = _candidate_digest(candidate)
    render_cfg = plan.config.get("render", {}) if isinstance(plan.config, dict) else {}
    audio_cfg = render_cfg.get("audio", {}) if isinstance(render_cfg, dict) else {}
    if not isinstance(audio_cfg, dict):
        audio_cfg = {}
    fit_mode = str(render_cfg.get("fit_mode", "crop")) if isinstance(render_cfg, dict) else "crop"

    for platform in plan.platforms:
        payload, new_record, warning = _render_one_platform(
            plan,
            candidate,
            platform=platform,
            base_dir=base_dir,
            source_path=source_path,
            cand_digest=cand_digest,
            audio_cfg=audio_cfg,
            records=records,
            fit_mode=fit_mode,
        )
        if warning is not None:
            warnings.append(warning)
        if new_record is not None:
            records = [
                item
                for item in records
                if not (item.candidate_id == candidate.candidate_id and item.platform == platform)
            ] + [new_record]
        emitted.append(payload)

    revised = plan.model_copy(update={"renders": tuple(records), "status": ShortsPlanStatus.RENDERED})
    save_shorts_plan(revised)
    return {
        "job_id": plan.job_id,
        "candidate_id": candidate.candidate_id,
        "status": ShortsPlanStatus.RENDERED,
        "renders": emitted,
        "external_posting": False,
        "review_warnings": tuple(dict.fromkeys(warnings)),
    }
