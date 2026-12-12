"""Unified single-pass compiled repurpose pipeline (`analyze_source -> compile_variant -> render_variant`).

Shared by synchronous CLI/Python repurposing, durable projectstore
``repurpose_variant`` execution, ``shorts_render``, and fused ``video_shorts``.
"""

from __future__ import annotations

import contextlib
import hashlib
import inspect
import json
import math
import os
import subprocess
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from .defaults import (
    DEFAULT_AUDIO_NORMALIZE_BITRATE,
    DEFAULT_AUDIO_NORMALIZE_TRUE_PEAK_DBTP,
    DEFAULT_SUBTITLE_STYLE,
)
from .encoder_contract import run_with_encoder_contract
from .engine_audio_normalize import (
    _build_loudnorm_render_filter,
    _normalization_probe,
    _resample_filter,
)
from .engine_audio_validation import _run_audio_ffmpeg
from .engine_probe import probe
from .engine_resize import (
    VALID_FIT_MODES,
    blur_framing_filter,
    crop_framing_filter,
    pad_framing_filter,
    reframe_framing_filter,
)
from .engine_runtime_utils import (
    _build_edit_result,
    _get_audio_stream,
    _has_audio,
    _require_filter,
    _run_video_only,
    _timed_operation,
)
from .errors import MCPVideoError
from .ffmpeg_helpers import (
    _atomic_artifact,
    _atomic_output,
    _build_ffmpeg_cmd,
    _escape_ffmpeg_filter_path,
    _escape_ffmpeg_filter_value,
    _format_ffmpeg_number,
    _open_staged_writer,
    _run_ffmpeg,
    _run_ffmpeg_with_progress,
    _sanitize_ffmpeg_number,
)
from .models import QUALITY_PRESETS, EditResult, QualityLevel
from .repurpose_end_card import measure_end_card_layout, schedule_overlay_blocks
from .subtitle_layout import platform_profile_for
from .subtitles_common import (
    _convert_to_dimensioned_ass,
    _record_burn_style,
    filter_safe_ass_workdir,
    parse_force_style,
)

ClipMode = Literal["auto", "highlight", "full"]
VALID_CLIP_MODES: tuple[str, ...] = ("auto", "highlight", "full")

_DURABLE_SELECTION_SPANS: ContextVar[dict[str, list[list[float]]] | None] = ContextVar(
    "durable_selection_spans", default=None
)


@contextlib.contextmanager
def bind_durable_selection_spans(spans_by_record: Mapping[str, Sequence[Sequence[float]]] | None) -> Iterator[None]:
    """Bind lazily resolved MomentSelectionRecord spans for the active Render runner."""
    normalized = (
        {
            record_id: [[float(span[0]), float(span[1])] for span in spans]
            for record_id, spans in spans_by_record.items()
        }
        if spans_by_record
        else None
    )
    token = _DURABLE_SELECTION_SPANS.set(normalized)
    try:
        yield
    finally:
        _DURABLE_SELECTION_SPANS.reset(token)


def get_bound_selection_spans(record_id: str) -> list[list[float]] | None:
    """Return bound spans for *record_id*, or None if not bound in the current runner."""
    bound = _DURABLE_SELECTION_SPANS.get()
    if bound is None:
        return None
    return bound.get(record_id)


@dataclass(frozen=True)
class SourceRange:
    """Clipped source time interval in seconds."""

    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass(frozen=True)
class SpatialTransform:
    """Target spatial framing transform for a compiled variant."""

    fit_mode: str
    target_width: int
    target_height: int
    video_filter: str
    focus_x: float | None = None
    focus_y: float | None = None


@dataclass(frozen=True)
class AudioNormalizePlan:
    """Audio normalization and stream disposition plan."""

    enabled: bool
    target_lufs: float
    lra: float = 11.0
    true_peak_dbtp: float = DEFAULT_AUDIO_NORMALIZE_TRUE_PEAK_DBTP
    fade_seconds: float = 0.01
    disposition: Literal["preserve", "mute", "remove"] = "preserve"
    audio_filter: str | None = None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class OverlayInterval:
    """One scheduled end-card overlay interval."""

    block: str
    label: str
    start: float
    end: float


@dataclass
class SourceAnalysis:
    """Cached source observations shared across all target platform variants."""

    source_path: str
    source_digest: str
    duration: float
    width: int
    height: int
    display_width: int
    display_height: int
    display_resolution: str
    aspect_ratio: str
    fps: float
    codec: str | None
    audio_codec: str | None
    sample_rate: int
    transcript: str = ""
    transcript_segments: list[dict[str, Any]] = field(default_factory=list)
    transcript_words: list[dict[str, Any]] = field(default_factory=list)
    transcript_attempted: bool = False
    loudnorm_measurements: dict[str, dict[str, Any]] = field(default_factory=dict)
    reframe_focus: tuple[float, float] | None = None
    reframe_analysis: dict[str, Any] | None = None
    reframe_shot_cuts: list[float] = field(default_factory=list)
    reframe_attempted: bool = False
    audio_signals: list[dict[str, Any]] = field(default_factory=list)
    cache_dir: str | None = None

    def to_cache_dict(self) -> dict[str, Any]:
        return {
            "source_digest": self.source_digest,
            "duration": self.duration,
            "width": self.width,
            "height": self.height,
            "display_width": self.display_width,
            "display_height": self.display_height,
            "display_resolution": self.display_resolution,
            "aspect_ratio": self.aspect_ratio,
            "fps": self.fps,
            "codec": self.codec,
            "audio_codec": self.audio_codec,
            "sample_rate": self.sample_rate,
            "transcript": self.transcript,
            "transcript_segments": self.transcript_segments,
            "transcript_words": self.transcript_words,
            "transcript_attempted": self.transcript_attempted,
            "loudnorm_measurements": self.loudnorm_measurements,
            "reframe_focus": list(self.reframe_focus) if self.reframe_focus is not None else None,
            "reframe_analysis": self.reframe_analysis,
            "reframe_shot_cuts": self.reframe_shot_cuts,
            "reframe_attempted": self.reframe_attempted,
            "audio_signals": self.audio_signals,
        }

    @classmethod
    def from_cache_dict(cls, source_path: str, data: Mapping[str, Any], *, cache_dir: str | None) -> SourceAnalysis:
        focus = data.get("reframe_focus")
        focus_pair = (
            (float(focus[0]), float(focus[1])) if isinstance(focus, (list, tuple)) and len(focus) == 2 else None
        )
        raw_reframe = data.get("reframe_analysis")
        return cls(
            source_path=source_path,
            source_digest=str(data["source_digest"]),
            duration=float(data["duration"]),
            width=int(data["width"]),
            height=int(data["height"]),
            display_width=int(data["display_width"]),
            display_height=int(data["display_height"]),
            display_resolution=str(data["display_resolution"]),
            aspect_ratio=str(data["aspect_ratio"]),
            fps=float(data["fps"]),
            codec=data.get("codec"),
            audio_codec=data.get("audio_codec"),
            sample_rate=int(data.get("sample_rate") or 48000),
            transcript=str(data.get("transcript") or ""),
            transcript_segments=list(data.get("transcript_segments") or []),
            transcript_words=list(data.get("transcript_words") or []),
            transcript_attempted=bool(data.get("transcript_attempted", False)),
            loudnorm_measurements=dict(data.get("loudnorm_measurements") or {}),
            reframe_focus=focus_pair,
            reframe_analysis=dict(raw_reframe) if isinstance(raw_reframe, Mapping) else None,
            reframe_shot_cuts=[float(c) for c in (data.get("reframe_shot_cuts") or [])],
            reframe_attempted=bool(data.get("reframe_attempted", False)),
            audio_signals=[dict(s) for s in (data.get("audio_signals") or []) if isinstance(s, Mapping)],
            cache_dir=cache_dir,
        )


@dataclass(frozen=True)
class CompiledVariantPlan:
    """Transport-independent compiled plan for rendering one platform variant."""

    platform: str
    aspect_ratio: str
    source_path: str
    output_path: str
    source_range: SourceRange
    fps: float
    sample_rate: int
    has_audio: bool
    spatial: SpatialTransform
    audio: AudioNormalizePlan
    blocks: tuple[str, ...]
    omitted_blocks: tuple[dict[str, str], ...]
    caption_block: str | None = None
    caption_layout_name: str | None = None
    caption_profile: str | None = None
    caption_cues: tuple[dict[str, Any], ...] = ()
    caption_ass_content: str | None = None
    caption_force_style: str | None = None
    caption_qa: dict[str, Any] | None = None
    caption_reason: str | None = None
    caption_style_requested: str | None = None
    caption_style_applied: str | None = None
    caption_word_alignment: str | None = None
    caption_degraded_from: str | None = None
    caption_srt_path: str | None = None
    write_caption_srt: bool = False
    overlay_intervals: tuple[OverlayInterval, ...] = ()
    overlay_ass_content: str | None = None
    overlay_margin_v: int | None = None
    encoder_profile: str = "libx264"
    quality: QualityLevel = "high"
    allow_encoder_fallback: bool = True


def _file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _analysis_cache_path(cache_dir: str, source_digest: str) -> Path:
    return Path(cache_dir) / f"source_analysis_{source_digest[:24]}.json"


def _save_analysis_cache(analysis: SourceAnalysis) -> None:
    if not analysis.cache_dir:
        return
    cache_path = _analysis_cache_path(analysis.cache_dir, analysis.source_digest)
    if cache_path.is_symlink():
        return
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(analysis.to_cache_dict(), sort_keys=True, separators=(",", ":")).encode("utf-8")
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=str(cache_path.parent),
            prefix=".analysis_cache_",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = handle.name
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, cache_path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)


def _format_srt_ts(seconds: float) -> str:
    ms_total = max(0, round(seconds * 1000))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def format_srt_cues(cues: Sequence[Mapping[str, Any]]) -> str:
    """Serialize shifted cues into SRT text."""
    blocks: list[str] = []
    for index, cue in enumerate(cues, start=1):
        text = str(cue.get("text") or "").strip()
        if not text:
            continue
        start = float(cue["start"])
        end = float(cue["end"])
        if end <= start:
            continue
        blocks.append(f"{index}\n{_format_srt_ts(start)} --> {_format_srt_ts(end)}\n{text}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def _parse_srt_or_segments(srt_path: str) -> list[dict[str, Any]]:
    from .aivideo.subtitle_qa import parse_subtitle_cues

    cues = parse_subtitle_cues(srt_path)
    return [{"start": float(cue.start), "end": float(cue.end), "text": cue.text} for cue in cues]


def _extract_transcript_words(tx: Mapping[str, Any]) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    if isinstance(tx.get("words"), list):
        for item in tx["words"]:
            if isinstance(item, Mapping) and "start" in item and "end" in item:
                words.append(dict(item))
    if not words:
        for seg in tx.get("segments") or ():
            if isinstance(seg, Mapping) and isinstance(seg.get("words"), list):
                for item in seg["words"]:
                    if isinstance(item, Mapping) and "start" in item and "end" in item:
                        words.append(dict(item))
    return words


def analyze_source(
    input_path: str,
    *,
    need_transcript: bool = False,
    need_reframe_focus: bool = False,
    captions_srt: str | None = None,
    cache_dir: str | None = None,
    probe_fn: Callable[[str], Any] | None = None,
    transcribe_fn: Callable[..., dict[str, Any]] | None = None,
) -> SourceAnalysis:
    """Analyze a source clip once (probe, transcription, reframe focus) and optionally cache to disk."""
    try:
        source_digest = _file_sha256(input_path)
    except OSError:
        source_digest = hashlib.sha256(input_path.encode("utf-8")).hexdigest()

    analysis: SourceAnalysis | None = None
    if cache_dir:
        cache_file = _analysis_cache_path(cache_dir, source_digest)
        if cache_file.is_file():
            try:
                loaded = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and loaded.get("source_digest") == source_digest:
                    analysis = SourceAnalysis.from_cache_dict(input_path, loaded, cache_dir=cache_dir)
            except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
                analysis = None

    dirty = False
    if analysis is None:
        info = (probe_fn or probe)(input_path)
        width = int(getattr(info, "width", 0) or 0)
        height = int(getattr(info, "height", 0) or 0)
        disp_res = str(getattr(info, "display_resolution", "") or f"{width}x{height}")
        disp_w = int(getattr(info, "display_width", 0) or width)
        disp_h = int(getattr(info, "display_height", 0) or height)
        if (disp_w <= 0 or disp_h <= 0) and "x" in disp_res:
            parts = disp_res.lower().split("x", 1)
            with contextlib.suppress(ValueError):
                disp_w, disp_h = int(parts[0]), int(parts[1])
        analysis = SourceAnalysis(
            source_path=input_path,
            source_digest=source_digest,
            duration=float(getattr(info, "duration", 0.0) or 0.0),
            width=width,
            height=height,
            display_width=max(0, disp_w),
            display_height=max(0, disp_h),
            display_resolution=disp_res,
            aspect_ratio=str(getattr(info, "aspect_ratio", "") or ""),
            fps=float(getattr(info, "fps", 30.0) or 30.0),
            codec=getattr(info, "codec", None),
            audio_codec=getattr(info, "audio_codec", None),
            sample_rate=int(getattr(info, "audio_sample_rate", None) or 48000),
            cache_dir=cache_dir,
        )
        dirty = True

    if (
        need_transcript
        and captions_srt is None
        and analysis.audio_codec is not None
        and not analysis.transcript_attempted
    ):
        if transcribe_fn is None:
            from .ai_engine import ai_transcribe as _default_transcribe

            fn = _default_transcribe
        else:
            fn = transcribe_fn
        with tempfile.TemporaryDirectory(prefix="kinocut-analyze-tx-") as tx_dir:
            temp_srt = os.path.join(tx_dir, "captions.srt")
            kwargs: dict[str, Any] = {"output_srt": temp_srt, "model": "base"}
            params = inspect.signature(fn).parameters
            if "word_timestamps" in params:
                kwargs["word_timestamps"] = True
            tx = fn(input_path, **kwargs)
            segments = list(tx.get("segments") or [])
            if os.path.isfile(temp_srt):
                with contextlib.suppress(MCPVideoError, ValueError, OSError):
                    srt_segments = _parse_srt_or_segments(temp_srt)
                    if srt_segments:
                        segments = srt_segments
            analysis.transcript = str(tx.get("transcript") or "")
            analysis.transcript_segments = segments
            analysis.transcript_words = _extract_transcript_words(tx)
            analysis.transcript_attempted = True
            dirty = True

    if (
        need_reframe_focus
        and not analysis.reframe_attempted
        and analysis.reframe_analysis is None
        and analysis.reframe_focus is None
        and analysis.display_width > 0
        and analysis.display_height > 0
    ):
        try:
            from .visual_intelligence.analysis import analyze_local_subjects

            vis_plan, tracking = analyze_local_subjects(input_path)
            analysis.reframe_analysis = vis_plan.model_dump(mode="json")
            analysis.reframe_shot_cuts = list(tracking.shot_cuts)
        except MCPVideoError as exc:
            if exc.code in {"process_ownership_unavailable", "process_cleanup_failed"}:
                raise
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        analysis.reframe_attempted = True
        dirty = True

    if dirty:
        _save_analysis_cache(analysis)
    return analysis


def resolve_clip_window(
    source_duration: float,
    *,
    clip_mode: ClipMode = "auto",
    target_duration: float | None = None,
    max_duration: float | None = None,
    selection_spans: Sequence[Sequence[float]] | None = None,
    transcript_segments: Sequence[Mapping[str, Any]] = (),
    source_path: str | None = None,
    has_audio: bool = True,
    signals: Sequence[Any] = (),
) -> SourceRange:
    """Resolve the source ``[start, end]`` range respecting literal spans, ``clip_mode``, and ``max_duration``."""
    if clip_mode not in VALID_CLIP_MODES:
        raise MCPVideoError(
            "clip_mode must be auto, highlight, or full",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if target_duration is not None and (
        isinstance(target_duration, bool) or not math.isfinite(target_duration) or target_duration <= 0
    ):
        raise MCPVideoError(
            "target_duration must be a positive finite number",
            error_type="validation_error",
            code="invalid_parameter",
        )

    total = max(0.0, float(source_duration))
    if selection_spans:
        raw_start = max(0.0, float(selection_spans[0][0]))
        raw_end = max(raw_start, float(selection_spans[-1][1]))
        if total > 0:
            raw_start = min(raw_start, total)
            raw_end = min(raw_end, total)
        if max_duration is not None and raw_end - raw_start > float(max_duration):
            raw_end = raw_start + float(max_duration)
        return SourceRange(start=raw_start, end=raw_end)

    if total <= 0.0:
        return SourceRange(start=0.0, end=0.0)

    from .product.highlight_discovery import (
        extract_audio_energy_signals,
        resolve_effective_ceiling,
        select_clip_window,
    )
    from .product.models import SourceSignal, TranscriptSegment

    parsed_segments: list[TranscriptSegment] = []
    last_start = 0.0
    for idx, raw_seg in enumerate(transcript_segments):
        text = str(raw_seg.get("text") or "").strip()
        s_val = float(raw_seg.get("start") or 0.0)
        e_val = float(raw_seg.get("end") or 0.0)
        if e_val <= s_val or s_val < last_start or not text:
            continue
        last_start = s_val
        parsed_segments.append(TranscriptSegment(segment_id=f"seg_{idx}", start=s_val, end=e_val, text=text))

    resolved_signals: tuple[SourceSignal, ...] = tuple(
        s if isinstance(s, SourceSignal) else SourceSignal.model_validate(s) for s in signals
    )
    if not parsed_segments and not resolved_signals and source_path and has_audio and os.path.isfile(source_path):
        ceiling = resolve_effective_ceiling(
            clip_mode,
            target_duration=target_duration,
            preset_max_duration=max_duration,
        )
        if clip_mode == "highlight" or (ceiling is not None and total > ceiling):
            try:
                resolved_signals = extract_audio_energy_signals(source_path)
            except MCPVideoError as exc:
                if exc.code in {"process_ownership_unavailable", "process_cleanup_failed"}:
                    raise
                resolved_signals = ()
            except (OSError, ValueError):
                resolved_signals = ()

    selection = select_clip_window(
        total,
        tuple(parsed_segments),
        clip_mode=clip_mode,
        target_duration=target_duration,
        preset_max_duration=max_duration,
        signals=resolved_signals,
    )
    start_s = max(0.0, min(total, float(selection.start)))
    end_s = max(start_s, min(total, float(selection.end)))
    if max_duration is not None and end_s - start_s > float(max_duration):
        end_s = start_s + float(max_duration)
    return SourceRange(start=start_s, end=end_s)


def _build_spatial_transform(
    analysis: SourceAnalysis,
    *,
    fit_mode: str,
    width: int,
    height: int,
    source_range: SourceRange | None = None,
) -> SpatialTransform:
    if fit_mode not in VALID_FIT_MODES:
        raise MCPVideoError(
            "fit_mode must be crop, blur, reframe, or pad",
            error_type="validation_error",
            code="invalid_parameter",
        )
    focus_x = focus_y = None
    if fit_mode == "crop":
        vf = crop_framing_filter(width, height)
    elif fit_mode == "blur":
        vf = blur_framing_filter(width, height)
    elif fit_mode == "pad":
        vf = pad_framing_filter(width, height)
    else:
        if analysis.reframe_focus is not None:
            focus_x, focus_y = analysis.reframe_focus
        info_stub = type(
            "_Info",
            (),
            {
                "width": analysis.width or width,
                "height": analysis.height or height,
                "display_width": analysis.display_width or width,
                "display_height": analysis.display_height or height,
                "duration": analysis.duration,
                "fps": analysis.fps,
            },
        )()
        vf = reframe_framing_filter(
            analysis.source_path,
            info_stub,
            width,
            height,
            focus_x=focus_x,
            focus_y=focus_y,
            subject_analysis=analysis.reframe_analysis,
            shot_cuts=analysis.reframe_shot_cuts,
            skip_tracking=bool(analysis.reframe_attempted and analysis.reframe_analysis is None),
            source_start=source_range.start if source_range is not None else 0.0,
            source_end=source_range.end if source_range is not None else None,
        )
    return SpatialTransform(
        fit_mode=fit_mode,
        target_width=width,
        target_height=height,
        video_filter=vf,
        focus_x=focus_x,
        focus_y=focus_y,
    )


def _shift_cues_to_range(cues: Sequence[Mapping[str, Any]], source_range: SourceRange) -> list[dict[str, Any]]:
    shifted: list[dict[str, Any]] = []
    span_end = source_range.end
    span_start = source_range.start
    for idx, cue in enumerate(cues):
        text = str(cue.get("text") or "").strip()
        if not text:
            continue
        c_start = float(cue.get("start") or 0.0)
        c_end = float(cue.get("end") or 0.0)
        if c_end <= span_start or c_start >= span_end:
            continue
        rel_start = max(0.0, c_start - span_start)
        rel_end = min(source_range.duration, c_end - span_start)
        if rel_end <= rel_start:
            continue
        shifted.append({"index": idx, "start": rel_start, "end": rel_end, "text": text})
    return shifted


def _shift_words_to_range(
    words: Sequence[Mapping[str, Any]],
    source_range: SourceRange,
) -> list[Any]:
    from .product.captions import WordTiming

    shifted: list[WordTiming] = []
    span_start = source_range.start
    span_end = source_range.end
    prev_end = 0.0
    for item in words:
        token = str(item.get("word") or item.get("text") or "").strip()
        if not token or "start" not in item or "end" not in item:
            continue
        w_start = float(item["start"])
        w_end = float(item["end"])
        if w_end <= span_start or w_start >= span_end:
            continue
        rel_start = max(prev_end, max(0.0, w_start - span_start))
        rel_end = min(source_range.duration, w_end - span_start)
        if rel_end <= rel_start:
            continue
        prob = item.get("probability")
        if prob is not None:
            prob = max(0.0, min(1.0, float(prob)))
        wt = WordTiming(
            word=token,
            start=round(rel_start, 4),
            end=round(max(rel_start + 0.001, rel_end), 4),
            probability=prob,
        )
        shifted.append(wt)
        prev_end = wt.end
    return shifted


def _prepare_captions_for_variant(
    cues: Sequence[Mapping[str, Any]],
    *,
    width: int,
    height: int,
    caption_profile: str | None,
    legacy_captions: bool,
    style: str | None,
    input_path_for_fallback: str,
    caption_block: str | None = None,
    word_timings: Sequence[Any] | None = None,
    style_metadata: dict[str, Any] | None = None,
) -> tuple[str, str | None, dict[str, Any]]:
    """Build ASS script and run ink-measured caption QA without rendering a video file."""
    from .aivideo.subtitle_advisory import subtitle_advisory
    from .aivideo.subtitle_qa import PLATFORM_PROFILES, SubtitleCue
    from .repurpose_captions import compile_styled_captions

    srt_text = format_srt_cues(cues)
    workdir = filter_safe_ass_workdir(os.path.dirname(os.path.abspath(input_path_for_fallback)))
    with tempfile.TemporaryDirectory(prefix="kc_compile_cap_", dir=workdir) as stage:
        srt_file = os.path.join(stage, "captions.srt")
        ass_file = os.path.join(stage, "captions.ass")
        Path(srt_file).write_text(srt_text, encoding="utf-8")
        if caption_profile is not None:
            profile = PLATFORM_PROFILES[caption_profile]
            parsed_cues = [
                SubtitleCue(index=i, start=float(c["start"]), end=float(c["end"]), text=str(c["text"]))
                for i, c in enumerate(cues)
            ]
            styled = compile_styled_captions(
                parsed_cues,
                profile=profile,
                style_block=caption_block or "captions-minimal",
                words=word_timings,
            )
            ass_content = styled.script
            if style_metadata is not None:
                style_metadata.update(styled.metadata())
            Path(ass_file).write_text(ass_content, encoding="utf-8")
            qa = subtitle_advisory(
                input_path_for_fallback,
                srt_file,
                profile=caption_profile,
                burn_ass=ass_file,
                layouts=styled.layouts,
            )
            return ass_content, None, qa

        # Legacy layout path (16:9 / 1:1 with legacy_captions=True): judge against target variant geometry.
        force_style = parse_force_style(style or DEFAULT_SUBTITLE_STYLE)
        fd = os.open(ass_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        _convert_to_dimensioned_ass(srt_file, fd, "srt", (width, height), stage)
        ass_content = Path(ass_file).read_text(encoding="utf-8")
        _record_burn_style(ass_file, force_style)
        qa_profile = platform_profile_for(width, height)
        qa = subtitle_advisory(input_path_for_fallback, srt_file, profile=qa_profile, burn_ass=ass_file)
        return ass_content, force_style, qa


def compile_variant(
    analysis: SourceAnalysis,
    *,
    platform: str,
    preset: Mapping[str, Any],
    output_path: str,
    fit_mode: str = "crop",
    clip_mode: ClipMode = "auto",
    target_duration: float | None = None,
    selection_spans: Sequence[Sequence[float]] | None = None,
    captions_srt: str | None = None,
    legacy_captions: bool = False,
    captions_enabled: bool = True,
    quality: QualityLevel = "high",
    requested_encoder: str = "libx264",
    caption_srt_output: str | None = None,
) -> CompiledVariantPlan:
    """Compile one platform variant into a ``CompiledVariantPlan`` without running a video encode."""
    from .engine_repurpose import _CAPTION_BLOCKS, _OVERLAY_BLOCKS, _OVERLAY_LABELS, _resolve_variant_blocks
    from .repurpose_captions import caption_layout

    has_audio = analysis.audio_codec is not None
    blocks, omitted, _ops = _resolve_variant_blocks(
        list(preset["hyperframes_blocks"]),
        has_audio=has_audio,
        captions_ready=captions_enabled,
    )
    width = int(preset["width"])
    height = int(preset["height"])
    aspect_ratio = str(preset["aspect_ratio"])

    raw_cues: list[dict[str, Any]] = []
    if captions_srt is not None:
        raw_cues = _parse_srt_or_segments(captions_srt)
    elif analysis.transcript_segments:
        raw_cues = [
            {"start": float(s.get("start") or 0.0), "end": float(s.get("end") or 0.0), "text": str(s.get("text") or "")}
            for s in analysis.transcript_segments
            if str(s.get("text") or "").strip()
        ]

    if (
        not raw_cues
        and not analysis.audio_signals
        and has_audio
        and clip_mode != "full"
        and selection_spans is None
        and os.path.isfile(analysis.source_path)
    ):
        from .product.highlight_discovery import extract_audio_energy_signals, resolve_effective_ceiling

        ceiling = resolve_effective_ceiling(
            clip_mode,
            target_duration=target_duration,
            preset_max_duration=preset.get("max_duration"),
        )
        if clip_mode == "highlight" or (ceiling is not None and analysis.duration > ceiling):
            try:
                extracted = extract_audio_energy_signals(analysis.source_path)
                analysis.audio_signals = [s.model_dump(mode="json") for s in extracted]
                _save_analysis_cache(analysis)
            except MCPVideoError as exc:
                if exc.code in {"process_ownership_unavailable", "process_cleanup_failed"}:
                    raise
            except (OSError, ValueError):
                pass

    source_range = resolve_clip_window(
        analysis.duration,
        clip_mode=clip_mode,
        target_duration=target_duration,
        max_duration=preset.get("max_duration"),
        selection_spans=selection_spans,
        transcript_segments=raw_cues,
        source_path=analysis.source_path,
        has_audio=has_audio,
        signals=analysis.audio_signals,
    )
    spatial = _build_spatial_transform(
        analysis, fit_mode=fit_mode, width=width, height=height, source_range=source_range
    )
    audio = AudioNormalizePlan(
        enabled=has_audio,
        target_lufs=float(preset["target_lufs"]),
        disposition="preserve" if has_audio else "remove",
    )

    cap_block = next((b for b in blocks if b in _CAPTION_BLOCKS), None)
    caption_cues: tuple[dict[str, Any], ...] = ()
    caption_ass: str | None = None
    caption_force_style: str | None = None
    caption_qa: dict[str, Any] | None = None
    caption_layout_name: str | None = None
    caption_profile: str | None = None
    caption_reason: str | None = None
    style_meta: dict[str, Any] = {}

    if cap_block is not None:
        shifted_cues = _shift_cues_to_range(raw_cues, source_range)
        if shifted_cues:
            caption_cues = tuple(shifted_cues)
            caption_profile, caption_layout_name = caption_layout(
                {"width": width, "height": height, "aspect_ratio": aspect_ratio},
                legacy_captions=legacy_captions,
            )
            raw_words: Sequence[Mapping[str, Any]] = analysis.transcript_words
            if not raw_words and analysis.transcript_segments and captions_srt is None:
                raw_words = _extract_transcript_words({"segments": analysis.transcript_segments})
            shifted_words = _shift_words_to_range(raw_words, source_range) if raw_words else []
            caption_ass, caption_force_style, caption_qa = _prepare_captions_for_variant(
                shifted_cues,
                width=width,
                height=height,
                caption_profile=caption_profile,
                legacy_captions=legacy_captions,
                style=None,
                input_path_for_fallback=analysis.source_path,
                caption_block=cap_block,
                word_timings=shifted_words or None,
                style_metadata=style_meta,
            )
        else:
            caption_reason = "no_speech"

    overlay_blocks = [b for b in blocks if b in _OVERLAY_BLOCKS]
    overlay_intervals: tuple[OverlayInterval, ...] = ()
    overlay_ass: str | None = None
    overlay_margin_v: int | None = None
    if overlay_blocks:
        clip_dur = source_range.duration if source_range.duration > 0 else max(0.5, analysis.duration)
        scheduled = schedule_overlay_blocks(overlay_blocks, _OVERLAY_LABELS, duration=clip_dur)
        overlay_intervals = tuple(OverlayInterval(block=b, label=lbl, start=s, end=e) for b, lbl, s, e in scheduled)
        caption_ink_boxes: list[list[int]] = []
        caption_times: list[tuple[float, float]] = []
        if isinstance(caption_qa, dict) and isinstance(caption_qa.get("cue_ink_px"), list):
            for idx, box in enumerate(caption_qa["cue_ink_px"]):
                if isinstance(box, (list, tuple)) and len(box) == 4 and idx < len(caption_cues):
                    caption_ink_boxes.append([int(v) for v in box])
                    caption_times.append((float(caption_cues[idx]["start"]), float(caption_cues[idx]["end"])))
        overlay_margin_v, covered = measure_end_card_layout(
            overlay_blocks,
            _OVERLAY_LABELS,
            width=width,
            height=height,
            duration=clip_dur,
            caption_ink=caption_ink_boxes,
            profile=platform_profile_for(width, height),
            caption_times=caption_times if caption_ink_boxes else None,
        )
        if covered:
            from .engine_repurpose import _fail_caption_qa

            caption_qa = _fail_caption_qa(caption_qa, "overlay_collision", covered)
        from .repurpose_end_card import _script as _overlay_script

        overlay_ass = _overlay_script(
            overlay_blocks,
            _OVERLAY_LABELS,
            width=width,
            height=height,
            duration=clip_dur,
            margin_v=overlay_margin_v,
        )

    return CompiledVariantPlan(
        platform=platform,
        aspect_ratio=aspect_ratio,
        source_path=analysis.source_path,
        output_path=output_path,
        source_range=source_range,
        fps=analysis.fps,
        sample_rate=analysis.sample_rate,
        has_audio=has_audio,
        spatial=spatial,
        audio=audio,
        blocks=tuple(blocks),
        omitted_blocks=tuple(omitted),
        caption_block=cap_block,
        caption_layout_name=caption_layout_name,
        caption_profile=caption_profile,
        caption_cues=caption_cues,
        caption_ass_content=caption_ass,
        caption_force_style=caption_force_style,
        caption_qa=caption_qa,
        caption_reason=caption_reason,
        caption_style_requested=style_meta.get("style_requested"),
        caption_style_applied=style_meta.get("style_applied"),
        caption_word_alignment=style_meta.get("word_alignment"),
        caption_degraded_from=style_meta.get("degraded_from"),
        caption_srt_path=(captions_srt or caption_srt_output) if caption_ass is not None else None,
        write_caption_srt=(caption_ass is not None and captions_srt is None and caption_srt_output is not None),
        overlay_intervals=overlay_intervals,
        overlay_ass_content=overlay_ass,
        overlay_margin_v=overlay_margin_v,
        encoder_profile=requested_encoder,
        quality=quality,
    )


def build_loudnorm_audio_filter(
    input_path: str,
    *,
    target_lufs: float,
    lra: float = 11.0,
    true_peak_dbtp: float = DEFAULT_AUDIO_NORMALIZE_TRUE_PEAK_DBTP,
    fade_seconds: float = 0.01,
    start: float = 0.0,
    duration: float | None = None,
    analysis: SourceAnalysis | None = None,
) -> tuple[str | None, tuple[str, ...]]:
    """Measure loudnorm pass-1 (cached on *analysis*) and return the pass-2 ``-af`` string."""
    _require_filter("loudnorm", "Audio normalization")
    cache_key = f"{start:.3f}:{(duration or 0.0):.3f}:{target_lufs:.2f}:{lra:.2f}:{true_peak_dbtp:.2f}"
    if analysis is not None and cache_key in analysis.loudnorm_measurements:
        cached = analysis.loudnorm_measurements[cache_key]
        return cached.get("audio_filter"), tuple(cached.get("warnings") or ())

    probe_data = _normalization_probe(input_path)
    if not _has_audio(probe_data):
        return None, ("input_has_no_audio_stream: nothing was normalized.",)

    def _escaped(value: float, name: str) -> str:
        return _escape_ffmpeg_filter_value(str(_sanitize_ffmpeg_number(value, name)))

    target_s = _escaped(target_lufs, "target_lufs")
    lra_s = _escaped(lra, "lra")
    peak_s = _escaped(true_peak_dbtp, "true_peak_dbtp")

    audio_stream = _get_audio_stream(probe_data) or {}
    stream_dur = float(audio_stream.get("duration") or 0.0)
    eff_dur = duration if duration is not None and duration > 0 else stream_dur
    if eff_dur <= 0:
        fade_filter = ""
    else:
        boundary = min(fade_seconds, eff_dur / 2.0)
        if boundary <= 0:
            fade_filter = ""
        else:
            b_s = _escape_ffmpeg_filter_value(str(_sanitize_ffmpeg_number(boundary, "fade_seconds")))
            out_s = _escape_ffmpeg_filter_value(str(_sanitize_ffmpeg_number(max(0.0, eff_dur - boundary), "fade_out")))
            fade_filter = f"afade=t=in:st=0:d={b_s},afade=t=out:st={out_s}:d={b_s},"

    pass1_cmd: list[str] = ["-xerror"]
    if start > 0:
        pass1_cmd.extend(["-ss", _format_ffmpeg_number(start)])
    pass1_cmd.extend(["-i", input_path])
    if duration is not None and duration > 0:
        pass1_cmd.extend(["-t", _format_ffmpeg_number(duration)])
    pass1_cmd.extend(
        [
            "-vn",
            "-map",
            "0:a:0",
            "-af",
            f"{fade_filter}loudnorm=I={target_s}:LRA={lra_s}:TP={peak_s}:print_format=json",
            "-f",
            "null",
            "-",
        ]
    )
    analysis_proc = _run_audio_ffmpeg(pass1_cmd, runner=_run_ffmpeg)
    render_filter, warnings, _measured = _build_loudnorm_render_filter(
        fade_filter,
        target_s,
        lra_s,
        peak_s,
        analysis_proc.stderr,
        _resample_filter(probe_data),
    )
    if analysis is not None:
        analysis.loudnorm_measurements[cache_key] = {
            "audio_filter": render_filter,
            "warnings": list(warnings),
        }
        _save_analysis_cache(analysis)
    return render_filter, tuple(warnings)


def _write_temp_ass(content: str, workdir: str) -> str:
    fd, path = tempfile.mkstemp(suffix=".ass", dir=workdir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = -1
            handle.write(content)
    finally:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
    return path


def render_single_pass(
    input_path: str,
    output_path: str,
    *,
    video_filter: str,
    audio_filter: str | None = None,
    has_audio: bool = True,
    audio_codec: str | None = "aac",
    audio_bitrate: str | None = None,
    start: float | None = None,
    duration: float | None = None,
    quality: QualityLevel = "high",
    requested_encoder: str = "libx264",
    allow_encoder_fallback: bool = True,
    caption_ass_content: str | None = None,
    caption_force_style: str | None = None,
    overlay_ass_content: str | None = None,
    on_progress: Callable[[float], None] | None = None,
    estimated_duration: float | None = None,
    extra: list[str] | None = None,
) -> EditResult:
    """Shared single-pass FFmpeg render kernel with staged ASS burn-ins and encoder contract."""
    if caption_ass_content is not None or overlay_ass_content is not None:
        _require_filter("subtitles", "Subtitle burn-in")

    preset = QUALITY_PRESETS[quality]
    workdir = filter_safe_ass_workdir(os.path.dirname(os.path.abspath(output_path)))
    temp_ass_files: list[str] = []
    try:
        full_vf = video_filter
        if caption_ass_content is not None:
            cap_ass_path = _write_temp_ass(caption_ass_content, workdir)
            temp_ass_files.append(cap_ass_path)
            sub_filter = f"subtitles={_escape_ffmpeg_filter_path(cap_ass_path)}"
            if caption_force_style is not None:
                sub_filter += f":force_style='{caption_force_style}'"
            full_vf = f"{full_vf},{sub_filter}"
        if overlay_ass_content is not None:
            ov_ass_path = _write_temp_ass(overlay_ass_content, workdir)
            temp_ass_files.append(ov_ass_path)
            full_vf = f"{full_vf},subtitles={_escape_ffmpeg_filter_path(ov_ass_path)}"

        trim_prefix: list[str] = []
        if start is not None and start > 0:
            trim_prefix.extend(["-ss", _format_ffmpeg_number(start)])
        trim_prefix.extend(["-i", input_path])

        out_extra: list[str] = ["-pix_fmt", "yuv420p", "-map", "0:v:0"]
        eff_audio_codec: str | None = None
        eff_audio_filter: str | None = None
        if has_audio and audio_codec is not None:
            out_extra.extend(["-map", "0:a:0?"])
            eff_audio_codec = audio_codec
            eff_audio_filter = audio_filter
        if duration is not None and duration > 0:
            out_extra.extend(["-t", _format_ffmpeg_number(duration)])
        if extra:
            out_extra.extend(extra)

        with _timed_operation() as timing, _atomic_output(output_path) as staged:

            def _build_cmd(encoder: str) -> list[str]:
                cmd = _build_ffmpeg_cmd(
                    output_path=staged,
                    video_codec=encoder,
                    video_filter=full_vf,
                    audio_codec=eff_audio_codec,
                    audio_filter=eff_audio_filter,
                    audio_bitrate=audio_bitrate,
                    crf=preset["crf"],
                    preset=preset["preset"],
                    extra=out_extra,
                    allow_encoder_fallback=False,
                )
                return [*trim_prefix, *cmd]

            def _run_fn(args: list[str]) -> Any:
                est = estimated_duration or duration
                if on_progress is None:
                    if eff_audio_codec == "copy":
                        return _run_video_only(_run_ffmpeg, args)
                    return _run_ffmpeg(args)
                if eff_audio_codec == "copy":
                    return _run_video_only(_run_ffmpeg_with_progress, args, est, on_progress)
                return _run_ffmpeg_with_progress(args, est, on_progress)

            _, selection = run_with_encoder_contract(
                requested_encoder,
                build_cmd=_build_cmd,
                run_fn=_run_fn,
                allow_fallback=allow_encoder_fallback,
            )
            result = _build_edit_result(staged, "repurpose", timing)
        result.output_path = output_path
        result.elapsed_ms = timing["elapsed_ms"]
        result.encoder_metadata = selection.to_metadata()
        return result
    finally:
        for temp_path in temp_ass_files:
            with contextlib.suppress(OSError):
                os.unlink(temp_path)


def render_variant(
    plan: CompiledVariantPlan,
    *,
    analysis: SourceAnalysis | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> EditResult:
    """Execute one ``CompiledVariantPlan`` in a single FFmpeg video encode."""
    audio_filter = plan.audio.audio_filter
    if plan.audio.enabled and audio_filter is None:
        audio_filter, _warnings = build_loudnorm_audio_filter(
            plan.source_path,
            target_lufs=plan.audio.target_lufs,
            lra=plan.audio.lra,
            true_peak_dbtp=plan.audio.true_peak_dbtp,
            fade_seconds=plan.audio.fade_seconds,
            start=plan.source_range.start,
            duration=plan.source_range.duration if plan.source_range.duration > 0 else None,
            analysis=analysis,
        )

    if plan.write_caption_srt and plan.caption_srt_path and plan.caption_cues:
        os.makedirs(os.path.dirname(plan.caption_srt_path), exist_ok=True)
        srt_bytes = format_srt_cues(plan.caption_cues).encode("utf-8")
        with (
            _atomic_artifact(plan.caption_srt_path, allow_recorded=True) as staged_srt,
            _open_staged_writer(staged_srt) as stream,
        ):
            stream.write(srt_bytes)

    is_trimmed = plan.source_range.start > 0 or (
        analysis is not None and analysis.duration > 0 and plan.source_range.end < analysis.duration - 1e-3
    )
    return render_single_pass(
        plan.source_path,
        plan.output_path,
        video_filter=plan.spatial.video_filter,
        audio_filter=audio_filter,
        has_audio=plan.has_audio and plan.audio.disposition != "remove",
        audio_codec="aac" if plan.has_audio and plan.audio.disposition != "remove" else None,
        audio_bitrate=DEFAULT_AUDIO_NORMALIZE_BITRATE if audio_filter else None,
        start=plan.source_range.start if is_trimmed else None,
        duration=plan.source_range.duration if is_trimmed else None,
        quality=plan.quality,
        requested_encoder=plan.encoder_profile,
        allow_encoder_fallback=plan.allow_encoder_fallback,
        caption_ass_content=plan.caption_ass_content,
        caption_force_style=plan.caption_force_style,
        overlay_ass_content=plan.overlay_ass_content,
        on_progress=on_progress,
        estimated_duration=plan.source_range.duration,
    )


def populate_variant_metadata(
    variant: dict[str, Any],
    compiled: CompiledVariantPlan,
    *,
    clip_mode: str,
) -> None:
    """Populate compiled source-range, fit-mode, and caption fields on a variant dict."""
    variant["fit_mode"] = compiled.spatial.fit_mode
    variant["clip_mode"] = clip_mode
    variant["source_range"] = {"start": compiled.source_range.start, "end": compiled.source_range.end}
    if compiled.caption_block is not None:
        if compiled.caption_ass_content is not None:
            captions_meta: dict[str, Any] = {
                "block": compiled.caption_block,
                "rendered": True,
                "qa": compiled.caption_qa,
                "layout": compiled.caption_layout_name,
            }
            if compiled.caption_style_requested is not None:
                captions_meta["style_requested"] = compiled.caption_style_requested
            if compiled.caption_style_applied is not None:
                captions_meta["style_applied"] = compiled.caption_style_applied
            if compiled.caption_word_alignment is not None:
                captions_meta["word_alignment"] = compiled.caption_word_alignment
            if compiled.caption_degraded_from is not None:
                captions_meta["degraded_from"] = compiled.caption_degraded_from
            if compiled.caption_srt_path:
                captions_meta["srt_path"] = compiled.caption_srt_path
            variant["captions"] = captions_meta
        else:
            variant["captions"] = {
                "block": compiled.caption_block,
                "rendered": False,
                "reason": compiled.caption_reason or "no_speech",
            }


def repurpose_variant_step(
    input_path: str,
    output_path: str,
    *,
    platform: str,
    fit_mode: str = "crop",
    clip_mode: ClipMode = "auto",
    target_duration: float | None = None,
    legacy_captions: bool = False,
    moment_selection_record_id: str | None = None,
    analysis_cache_dir: str | None = None,
) -> dict[str, Any]:
    """Internal workflow adapter executing one compiled repurpose variant in a single pass."""
    from .engine_repurpose import (
        PLATFORM_PRESETS,
        _CAPTION_BLOCKS,
        _assert_caption_qa,
        _captions_ready,
        probe as repurpose_probe,
    )

    if platform not in PLATFORM_PRESETS:
        raise MCPVideoError(
            f"Unknown repurpose platform: {platform!r}",
            error_type="validation_error",
            code="invalid_platform",
        )
    if fit_mode not in VALID_FIT_MODES:
        raise MCPVideoError(
            "fit_mode must be crop, blur, reframe, or pad",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if clip_mode not in VALID_CLIP_MODES:
        raise MCPVideoError(
            "clip_mode must be auto, highlight, or full",
            error_type="validation_error",
            code="invalid_parameter",
        )
    selection_spans: list[list[float]] | None = None
    if moment_selection_record_id is not None:
        selection_spans = get_bound_selection_spans(moment_selection_record_id)
        if not selection_spans:
            raise MCPVideoError(
                "Bound moment selection spans could not be resolved",
                error_type="validation_error",
                code="moment_selection_unresolved",
            )

    preset = PLATFORM_PRESETS[platform]
    captions_ok = _captions_ready()
    has_cap_block = any(b in _CAPTION_BLOCKS for b in preset["hyperframes_blocks"])
    need_transcript = captions_ok and (has_cap_block or (clip_mode != "full" and selection_spans is None))
    analysis = analyze_source(
        input_path,
        need_transcript=need_transcript,
        need_reframe_focus=(fit_mode == "reframe"),
        cache_dir=analysis_cache_dir,
        probe_fn=repurpose_probe,
    )
    compiled = compile_variant(
        analysis,
        platform=platform,
        preset=preset,
        output_path=output_path,
        fit_mode=fit_mode,
        clip_mode=clip_mode,
        target_duration=target_duration,
        selection_spans=selection_spans,
        legacy_captions=legacy_captions,
        captions_enabled=captions_ok,
    )
    variant_meta: dict[str, Any] = {"platform": platform, "aspect_ratio": preset["aspect_ratio"]}
    populate_variant_metadata(variant_meta, compiled, clip_mode=clip_mode)
    _assert_caption_qa(variant_meta)
    rendered_edit = render_variant(compiled, analysis=analysis)
    return {
        "platform": platform,
        "output_path": rendered_edit.output_path,
        "source_range": {"start": compiled.source_range.start, "end": compiled.source_range.end},
        "encoder_metadata": rendered_edit.encoder_metadata,
    }
