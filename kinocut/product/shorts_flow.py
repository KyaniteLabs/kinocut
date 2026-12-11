"""One-call, local-only shorts assembly over the existing edit engines."""

from __future__ import annotations

import inspect
import math
import os
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

from ..errors import MCPVideoError, ProcessingError
from ..engine_edit import trim
from ..engine_merge import merge
from ..engine_resize import crop_framing_filter, render_resize, resize
from ..engine_runtime_utils import _intermediate_outputs
from ..engine_subtitle_generate import generate_subtitles
from ..engine_subtitles import burn_subtitles
from ..ffmpeg_helpers import _validate_input_path, _validate_output_path
from ..models import ASPECT_RATIOS, QualityLevel
from ..subtitles_common import staged_burn_source
from ..workflow.status import StepStatus

Progress = Callable[[float], None]


class _StagedProgress:
    """One 0-100 for the whole flow, built from each render's own 0-100.

    Each stage gets a weight (seconds of video it renders). A stage's
    percent maps onto its slice; ``finish`` jumps to the slice's end for a
    stage that cannot report progress itself.
    """

    def __init__(self, on_progress: Progress | None, weights: Sequence[float]) -> None:
        self._on_progress = on_progress
        self._total = sum(weights)
        self._done = 0.0

    def stage(self, span: float) -> Progress | None:
        if self._on_progress is None or self._total <= 0 or span <= 0:
            return None
        start, report = self._done, self._on_progress
        total = self._total

        def stage_progress(percent: float) -> None:
            report(min(100.0, (start + span * min(max(percent, 0.0), 100.0) / 100.0) / total * 100.0))

        return stage_progress

    def finish(self, span: float) -> None:
        self._done += max(span, 0.0)
        if self._on_progress is not None and self._total > 0:
            self._on_progress(min(100.0, self._done / self._total * 100.0))


__all__ = ["video_shorts"]


def _flow_error(message: str, code: str = "invalid_parameter") -> MCPVideoError:
    return MCPVideoError(message, error_type="validation_error", code=code)


@contextmanager
def _private_ffmpeg_diagnostics() -> Iterator[None]:
    """Keep child argv/stderr available to engine retries, not to Shorts callers."""
    try:
        yield
    except ProcessingError as exc:
        exc.command = ""
        exc.full_stderr = ""
        raise


def _segment_parts(segment: Mapping[str, Any] | Sequence[Any], index: int) -> tuple[float, float, str | None]:
    if isinstance(segment, Mapping):
        start, end, text = segment.get("start"), segment.get("end"), segment.get("text")
    elif isinstance(segment, Sequence) and not isinstance(segment, (str, bytes)) and len(segment) in {2, 3}:
        start, end = segment[0], segment[1]
        text = segment[2] if len(segment) == 3 else None
    else:
        raise _flow_error(f"segment {index} must provide start and end")
    if (
        isinstance(start, bool)
        or isinstance(end, bool)
        or not isinstance(start, (int, float))
        or not isinstance(end, (int, float))
        or not math.isfinite(float(start))
        or not math.isfinite(float(end))
    ):
        raise _flow_error(f"segment {index} start and end must be finite numbers")
    start_f, end_f = float(start), float(end)
    if start_f < 0 or end_f <= start_f:
        raise _flow_error(f"segment {index} end must be greater than start and start must be non-negative")
    if text is not None and not isinstance(text, str):
        raise _flow_error(f"segment {index} text must be a string when provided")
    return start_f, end_f, text


def _style_options(style: str | Mapping[str, Any] | None) -> tuple[str | None, QualityLevel, str, str | None]:
    """``(caption style, quality, fit mode, caption profile)`` from the ``style`` argument.

    ``caption_profile`` opts the burn in to the shared safe-area layout and its ink-judged verdict;
    without it the legacy style and placement stay as they were.
    """
    if style is None:
        return None, "high", "pad", None
    if isinstance(style, str):
        return style, "high", "pad", None
    if not isinstance(style, Mapping):
        raise _flow_error("style must be a string or object")
    caption_style = style.get("caption_style") or style.get("subtitle_style")
    if caption_style is not None and not isinstance(caption_style, str):
        raise _flow_error("style.caption_style must be a string")
    caption_profile = style.get("caption_profile")
    if caption_profile is not None and not isinstance(caption_profile, str):
        raise _flow_error("style.caption_profile must be a string")
    quality = style.get("quality", "high")
    if quality not in {"low", "medium", "high", "ultra"}:
        raise _flow_error("style.quality must be low, medium, high, or ultra")
    fit_mode = style.get("fit_mode", "pad")
    if fit_mode not in ("pad", "crop"):
        raise _flow_error("style.fit_mode must be pad or crop")
    return caption_style, cast(QualityLevel, quality), fit_mode, caption_profile


def _default_output(input_path: str) -> str:
    path = Path(input_path)
    return str(path.with_name(f"{path.stem}_shorts{path.suffix or '.mp4'}"))


def _assemble_segments(
    source: str,
    parsed: list[tuple[float, float, str | None]],
    workdir: str,
    progress: _StagedProgress,
) -> tuple[list[str], str, dict[str, Any]]:
    """Trim every segment, then merge the trims into one assembled master."""

    trimmed_paths: list[str] = []
    for index, (start, end, _text) in enumerate(parsed):
        trimmed = os.path.join(workdir, f"segment-{index:03d}.mp4")
        span = end - start
        result = trim(
            source, start=start, end=end, output_path=trimmed, accurate=True, on_progress=progress.stage(span)
        )
        progress.finish(span)
        trimmed_paths.append(result.output_path)

    if len(trimmed_paths) == 1:
        return (
            trimmed_paths,
            trimmed_paths[0],
            {"stage": "merge", "status": StepStatus.SKIPPED, "reason": "one segment"},
        )
    assembled_path = os.path.join(workdir, "assembled.mp4")
    seconds = _seconds(parsed)
    merged = merge(trimmed_paths, output_path=assembled_path, on_progress=progress.stage(seconds))
    progress.finish(seconds)
    return trimmed_paths, merged.output_path, {"stage": "merge", "status": StepStatus.COMPLETED}


def _seconds(parsed: list[tuple[float, float, str | None]]) -> float:
    return sum(end - start for (start, end, _text) in parsed)


def _measured_segment_durations(paths: list[str]) -> list[float]:
    """Measure each rendered trim so caption timing matches the shipped media.

    The requested ``end - start`` is what the caller asked for; what actually
    renders can be shorter, and a caption timed from the request can sit past
    the media. A trim that cannot be measured is not guessed at: the flow
    refuses, because a silent fallback is exactly how the caption timeline
    drifts out of the picture (t_e3775201 F7, Gate 4 NEW-6).
    """
    from ..engine_probe import probe as _probe_source

    measured: list[float] = []
    for index, path in enumerate(paths):
        try:
            value = float(_probe_source(path).duration or 0.0)
        except (OSError, ValueError, MCPVideoError) as exc:
            raise _flow_error(f"could not measure the rendered trim for segment {index}") from exc
        if value <= 0:
            raise _flow_error(f"could not measure the rendered trim for segment {index}")
        measured.append(value)
    return measured


_CAPTION_TEXT_LIMIT = 240
_RECEIPT_ENTRY_LIMIT = 50
# The source probe rounds to the centisecond, so a segment may end a hair past
# the measured EOF without really exceeding it. This tolerance is the accepted
# boundary; anything beyond it is refused.
_SOURCE_EOF_TOLERANCE = 0.05


def _caption_receipt(
    caption_entries: Sequence[Mapping[str, Any]],
    generated: Any,
    truncated_captions: int,
) -> dict[str, Any]:
    """The caption stage receipt: what was burned, and what can be evidenced.

    A count the generator reported but returned no list for cannot be verified,
    so it is never presented as the burned count.
    """
    warnings = list(getattr(generated, "warnings", []) or [])
    generated_count = getattr(generated, "entry_count", None)
    generated_entries = list(getattr(generated, "entries", None) or [])
    requested_count = len(caption_entries)
    requested_entries = caption_entries
    if truncated_captions:
        warnings.append(f"{truncated_captions} caption(s) were truncated to {_CAPTION_TEXT_LIMIT} characters")
    count_unverified = False
    evidenced = bool(generated_entries)
    if generated_entries:
        burned_entries = generated_entries
        burned_count = len(burned_entries)
        if isinstance(generated_count, int) and generated_count != burned_count:
            count_unverified = True
            warnings.append(
                f"subtitle generator reported {generated_count} entries but returned {burned_count}; "
                "the returned list is used and the count is unverified"
            )
    else:
        # No list means no evidence of the burn, so there is no burned count
        # to report. The receipt carries the request and says the burn is
        # unevidenced, rather than presenting the request as what was burned.
        burned_entries = []
        burned_count = None
        # No list means no evidence of the burn. A count that happens to match
        # the request is still a count nobody can evidence, so it stays
        # unverified.
        count_unverified = True
        warnings.append(
            "the subtitle generator returned no entry list; the burned count is unverified "
            "and the requested captions are listed"
        )
        if isinstance(generated_count, int):
            warnings.append(
                f"subtitle generator reported {generated_count} entries and returned no list; "
                "the count is reported as rendered but cannot be evidenced"
            )
    if evidenced and burned_count is not None and burned_count != requested_count:
        dropped = requested_count - burned_count
        noun = "caption was" if dropped == 1 else "captions were"
        warnings.append(f"{dropped} requested {noun} not burned")
    carried = burned_entries[:_RECEIPT_ENTRY_LIMIT]
    carried_requested = requested_entries[:_RECEIPT_ENTRY_LIMIT]
    requested_truncated = max(0, len(requested_entries) - len(carried_requested))
    if requested_truncated:
        warnings.append(
            f"{requested_truncated} requested caption entries are not listed in this receipt; "
            "the count above is the whole request"
        )
    caption_step = {
        "stage": "captions",
        "status": StepStatus.COMPLETED,
        "entry_count": burned_count,
        "requested_entry_count": requested_count,
        "burned_entry_count": burned_count,
        "count_unverified": count_unverified,
        "burned_evidence": "generator_list" if evidenced else "requested_only",
        "entries": carried,
        "requested_entries": carried_requested,
        "entries_truncated": max(0, (burned_count or 0) - len(carried)),
        "requested_entries_truncated": requested_truncated,
        # The SRT is a transient build input inside the flow-owned workdir, so
        # there is no durable path to report. The key stays for readers that
        # expect it; the value is honestly empty.
        "subtitle_path": None,
        "warnings": warnings,
    }
    if isinstance(generated_count, int):
        caption_step["rendered_entry_count"] = generated_count
    return caption_step


def _prepare_captions(
    parsed: list[tuple[float, float, str | None]],
    measured: list[float],
    assembled_path: str,
    workdir: str,
    truncated_captions: int = 0,
) -> tuple[str | None, dict[str, Any]]:
    """Create the timed sidecar and receipt shared by both render orders."""

    if not any(text for (_start, _end, text) in parsed):
        # No caption needs a timeline, so the render needs no measured
        # durations: a segment that cannot be timed does not block a flow
        # that never reads a timing.
        return None, {"stage": "captions", "status": StepStatus.SKIPPED, "reason": "segments have no text"}

    if len(measured) != len(parsed):
        # The caption timeline is timed from the media that actually rendered.
        # A short measurement list cannot time the captions, and falling back
        # to the requested span is exactly the drift this flow refuses.
        raise _flow_error(
            "the measured segment durations do not match the requested segments; refusing to time the captions"
        )

    caption_entries: list[Mapping[str, Any]] = []
    offset = 0.0
    for index, (_start, _end, text) in enumerate(parsed):
        # The caption timeline follows the media that actually rendered, not
        # the requested range: a trim can be shorter than asked for, and a
        # caption timed from the request would sit past the media (F7).
        span = measured[index]
        if text:
            caption_entries.append({"start": offset, "end": offset + span, "text": text})
        offset += span

    # The SRT is a transient build input, not a durable sidecar: it lives in the
    # flow-owned workdir so a re-run with overwrite consent is never blocked by
    # a stale companion file next to the requested output.
    subtitle_path = os.path.join(workdir, "captions.srt")
    generated = generate_subtitles(caption_entries, assembled_path, output_path=subtitle_path, burn=False)
    return generated.srt_path, _caption_receipt(caption_entries, generated, truncated_captions)


def _render_crop(
    assembled: str,
    output: str,
    srt: str | None,
    style: str | None,
    quality: QualityLevel,
    duration: float,
    progress: Progress | None,
    caption_profile: str | None = None,
) -> dict[str, Any] | None:
    """Frame the assembled master and, when present, paint captions in output coordinates."""
    size = ASPECT_RATIOS["9:16"]
    framing = crop_framing_filter(*size)
    if srt is None:
        render_resize(assembled, output, framing, quality, duration, progress)
        return None
    with staged_burn_source(
        srt, assembled, output, style=style, display_size=size, caption_profile=caption_profile
    ) as burn:
        render_resize(assembled, output, f"{framing},{burn.video_filter}", quality, duration, progress)
        return burn.advisory(assembled, profile=caption_profile or "vertical")


def _parse_segments(
    segments: Sequence[Mapping[str, Any] | Sequence[Any]],
) -> tuple[list[tuple[float, float, str | None]], int]:
    """Validate the requested segments and bound their caption text."""
    if not isinstance(segments, Sequence) or isinstance(segments, (str, bytes)) or not segments:
        raise _flow_error("segments must be a non-empty list")
    parsed: list[tuple[float, float, str | None]] = []
    truncated_captions = 0
    for index, segment in enumerate(segments):
        start, end, text = _segment_parts(segment, index)
        if text is not None and len(text) > _CAPTION_TEXT_LIMIT:
            # A caption is burned into the picture and echoed in the receipt;
            # an unbounded string would be duplicated across both.
            text = text[:_CAPTION_TEXT_LIMIT]
            truncated_captions += 1
        parsed.append((start, end, text))
    return parsed, truncated_captions


def _check_segment_bounds(duration: float, parsed: list[tuple[float, float, str | None]]) -> None:
    for index, (_start, end, _text) in enumerate(parsed):
        if end > duration + _SOURCE_EOF_TOLERANCE:
            raise _flow_error(
                f"segment {index} end ({end}s) exceeds the source duration "
                f"({duration:.2f}s, tolerance {_SOURCE_EOF_TOLERANCE}s)"
            )


def _validate_source_duration(
    source: str, parsed: list[tuple[float, float, str | None]], *, require_measurable: bool = True
) -> None:
    """Refuse segments the source cannot support."""
    from ..engine_probe import probe as _probe_source

    try:
        duration = float(_probe_source(source).duration or 0.0)
    except (OSError, ValueError, MCPVideoError) as exc:
        if require_measurable:
            raise _flow_error("could not measure the source duration") from exc
        return
    if duration <= 0:
        if require_measurable:
            raise _flow_error(
                "could not measure the source duration; refusing to render segments that cannot be verified"
            )
        return
    _check_segment_bounds(duration, parsed)


def _caption_timings(source: str, parsed: list[tuple[float, float, str | None]]) -> bool:
    """Whether this flow burns in captions, and validate requested segment bounds."""
    has_captions = any(text for (_start, _end, text) in parsed)
    _validate_source_duration(source, parsed, require_measurable=has_captions)
    return has_captions


def _resize_with_pad(assembled: str, quality: QualityLevel, output: str, progress_cb: Progress | None):
    kwargs: dict[str, Any] = {
        "aspect_ratio": "9:16",
        "quality": quality,
        "output_path": output,
        "on_progress": progress_cb,
    }
    if "fit_mode" in inspect.signature(resize).parameters:
        kwargs["fit_mode"] = "pad"
    return resize(assembled, **kwargs)


def _render_pad(
    assembled: str,
    output: str,
    srt: str | None,
    style: str | None,
    quality: QualityLevel,
    workdir: str,
    seconds: float,
    progress: _StagedProgress,
    caption_profile: str | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """Resize to 9:16 first so captions render crisp at full vertical resolution."""
    if srt is None:
        resized = _resize_with_pad(assembled, quality, output, progress.stage(seconds))
        return resized.output_path, None
    vertical_path = os.path.join(workdir, "vertical.mp4")
    resized_path = _resize_with_pad(assembled, quality, vertical_path, progress.stage(seconds)).output_path
    progress.finish(seconds)
    if caption_profile is not None:
        burned, caption_qa = burn_subtitles(resized_path, srt, output_path=output, caption_profile=caption_profile)
    else:
        burned, caption_qa = burn_subtitles(resized_path, srt, output_path=output, style=style, qa_profile="vertical")
    return burned.output_path, caption_qa


def _shorts_result(
    segment_count: int, merge_step: dict[str, Any], caption_step: dict[str, Any], output_path: str, fit_mode: str
) -> dict[str, Any]:
    vertical_step: dict[str, Any] = {
        "stage": "vertical_template",
        "status": StepStatus.COMPLETED,
        "aspect_ratio": "9:16",
        "output_path": output_path,
    }
    if fit_mode == "crop":
        vertical_step["fit_mode"] = fit_mode
    steps = [
        {"stage": "trim", "status": StepStatus.COMPLETED, "segment_count": segment_count},
        merge_step,
        vertical_step,
        caption_step,
        {"stage": "export", "status": StepStatus.COMPLETED, "output_path": output_path},
    ]
    try:
        size_bytes = Path(output_path).stat().st_size
    except OSError:
        size_bytes = None
    return {
        "success": True,
        "operation": "video_shorts",
        "output_path": output_path,
        "size_bytes": size_bytes,
        "external_posting": False,
        "receipt": {"schema_version": 2, "receipt_kind": "video_shorts", "steps": steps},
    }


def video_shorts(
    input_path: str,
    segments: Sequence[Mapping[str, Any] | Sequence[Any]],
    style: str | Mapping[str, Any] | None = None,
    output_path: str | None = None,
    overwrite: bool = False,
    on_progress: Progress | None = None,
) -> dict[str, Any]:
    """Trim, caption, make vertical, and export selected segments in one call.

    ``segments`` accepts mappings with ``start``, ``end``, and optional ``text``
    or compact ``(start, end[, text])`` sequences.  All work stays local and
    uses the existing trim, merge, subtitle, and resize engines.
    """

    parsed, truncated_captions = _parse_segments(segments)

    from ..output_policy import output_operation

    with output_operation(overwrite), _private_ffmpeg_diagnostics():
        # The source must be validated INSIDE the operation scope. A fresh
        # `output_operation` resets the recorded-input set, so validating the
        # source first would let a later publish target this operation's own
        # input (Gate 2 P2-1: `video_shorts` could overwrite its source when
        # `overwrite=True` and `output_path == input_path`).
        source = _validate_input_path(input_path)
        caption_style, quality, fit_mode, caption_profile = _style_options(style)
        final_output = output_path or _default_output(source)

        # Fail fast on an occupied destination (same guard the final resize
        # applies) so a refusal arrives before minutes of rendering.
        _validate_output_path(final_output)

        has_captions = _caption_timings(source, parsed)
        seconds = _seconds(parsed)
        progress = _StagedProgress(
            on_progress,
            [
                seconds,
                seconds if len(parsed) > 1 else 0.0,
                seconds if has_captions and fit_mode == "pad" else 0.0,
                seconds,
            ],
        )
        with tempfile.TemporaryDirectory(prefix="kinocut-shorts-") as workdir, _intermediate_outputs(workdir):
            trimmed_paths, assembled_path, merge_step = _assemble_segments(source, parsed, workdir, progress)
            segment_durations = _measured_segment_durations(trimmed_paths) if has_captions else []
            srt, caption_step = _prepare_captions(
                parsed, segment_durations, assembled_path, workdir, truncated_captions
            )
            caption_qa = None
            if fit_mode == "crop":
                caption_qa = _render_crop(
                    assembled_path,
                    final_output,
                    srt,
                    caption_style,
                    quality,
                    seconds,
                    progress.stage(seconds),
                    caption_profile,
                )
            else:
                final_output, caption_qa = _render_pad(
                    assembled_path,
                    final_output,
                    srt,
                    caption_style,
                    quality,
                    workdir,
                    seconds,
                    progress,
                    caption_profile,
                )
            if caption_qa is not None:
                caption_step["subtitle_qa"] = caption_qa
            progress.finish(seconds)
            return _shorts_result(len(trimmed_paths), merge_step, caption_step, final_output, fit_mode)
