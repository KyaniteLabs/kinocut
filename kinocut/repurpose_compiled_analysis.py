"""Source analysis, transcript/SRT helpers, and clip window resolution for compiled repurpose."""

from __future__ import annotations

import contextlib
import hashlib
import inspect
import json
import math
import os
import subprocess
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from .engine_probe import probe
from .errors import MCPVideoError

ClipMode = Literal["auto", "highlight", "full"]
VALID_CLIP_MODES: tuple[str, ...] = ("auto", "highlight", "full")


@dataclass(frozen=True)
class SourceRange:
    """Clipped source time interval in seconds."""

    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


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


def _load_cached_analysis(input_path: str, source_digest: str, cache_dir: str | None) -> SourceAnalysis | None:
    if not cache_dir:
        return None
    cache_file = _analysis_cache_path(cache_dir, source_digest)
    if not cache_file.is_file():
        return None
    try:
        loaded = json.loads(cache_file.read_text(encoding="utf-8"))
        if isinstance(loaded, dict) and loaded.get("source_digest") == source_digest:
            return SourceAnalysis.from_cache_dict(input_path, loaded, cache_dir=cache_dir)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None
    return None


def _build_initial_analysis(
    input_path: str,
    source_digest: str,
    cache_dir: str | None,
    probe_fn: Callable[[str], Any] | None,
) -> SourceAnalysis:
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
    return SourceAnalysis(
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


def _populate_transcript(
    analysis: SourceAnalysis,
    input_path: str,
    transcribe_fn: Callable[..., dict[str, Any]] | None,
) -> None:
    if transcribe_fn is None:
        from .ai_engine import ai_transcribe as _default_transcribe

        fn = _default_transcribe
    else:
        fn = transcribe_fn
    with tempfile.TemporaryDirectory(prefix="kinocut-analyze-tx-") as tx_dir:
        temp_srt = os.path.join(tx_dir, "captions.srt")
        kwargs: dict[str, Any] = {"output_srt": temp_srt, "model": "base"}
        if "word_timestamps" in inspect.signature(fn).parameters:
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


def _populate_reframe_focus(analysis: SourceAnalysis, input_path: str) -> None:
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

    analysis = _load_cached_analysis(input_path, source_digest, cache_dir)
    dirty = False
    if analysis is None:
        analysis = _build_initial_analysis(input_path, source_digest, cache_dir, probe_fn)
        dirty = True

    if (
        need_transcript
        and captions_srt is None
        and analysis.audio_codec is not None
        and not analysis.transcript_attempted
    ):
        _populate_transcript(analysis, input_path, transcribe_fn)
        dirty = True

    if (
        need_reframe_focus
        and not analysis.reframe_attempted
        and analysis.reframe_analysis is None
        and analysis.reframe_focus is None
        and analysis.display_width > 0
        and analysis.display_height > 0
    ):
        _populate_reframe_focus(analysis, input_path)
        dirty = True

    if dirty:
        _save_analysis_cache(analysis)
    return analysis


def _validate_clip_window_args(clip_mode: ClipMode, target_duration: float | None) -> None:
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


def _resolve_literal_spans(
    selection_spans: Sequence[Sequence[float]],
    total: float,
    max_duration: float | None,
) -> SourceRange:
    raw_start = max(0.0, float(selection_spans[0][0]))
    raw_end = max(raw_start, float(selection_spans[-1][1]))
    if total > 0:
        raw_start = min(raw_start, total)
        raw_end = min(raw_end, total)
    if max_duration is not None and raw_end - raw_start > float(max_duration):
        raw_end = raw_start + float(max_duration)
    return SourceRange(start=raw_start, end=raw_end)


def _parse_transcript_segments(transcript_segments: Sequence[Mapping[str, Any]]) -> list[Any]:
    from .product.models import TranscriptSegment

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
    return parsed_segments


def _resolve_clip_signals(
    signals: Sequence[Any],
    parsed_segments: Sequence[Any],
    *,
    source_path: str | None,
    has_audio: bool,
    clip_mode: ClipMode,
    target_duration: float | None,
    max_duration: float | None,
    total: float,
) -> tuple[Any, ...]:
    from .product.highlight_discovery import extract_audio_energy_signals, resolve_effective_ceiling
    from .product.models import SourceSignal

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
    return resolved_signals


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
    _validate_clip_window_args(clip_mode, target_duration)
    total = max(0.0, float(source_duration))
    if selection_spans:
        return _resolve_literal_spans(selection_spans, total, max_duration)
    if total <= 0.0:
        return SourceRange(start=0.0, end=0.0)

    from .product.highlight_discovery import select_clip_window

    parsed_segments = _parse_transcript_segments(transcript_segments)
    resolved_signals = _resolve_clip_signals(
        signals,
        parsed_segments,
        source_path=source_path,
        has_audio=has_audio,
        clip_mode=clip_mode,
        target_duration=target_duration,
        max_duration=max_duration,
        total=total,
    )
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
