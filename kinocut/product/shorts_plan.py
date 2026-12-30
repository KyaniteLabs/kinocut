"""Strict persisted plans for human-reviewed shorts workflows."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..errors import MCPVideoError
from ..hashing import file_sha256 as _file_sha256
from ..ffmpeg_helpers import (
    _atomic_artifact,
    _open_staged_writer,
    _validate_artifact_input_path,
    _validate_artifact_path,
    _validate_input_path,
)
from ..publication import durable_receipt_ownership, with_output_policy
from .highlight_discovery import discover_highlights
from .models import (
    CandidateMoment,
    HighlightDiscoveryConfig,
    SelectionExample,
    SourceSignal,
    TranscriptSegment,
    TranscriptWord,
    canonical_dedup_key,
)
from ..validation_errors import exception_kind, likely_cause, own_reason, rejected_value


__all__ = [
    "SHORTS_PLATFORMS",
    "IntakeReport",
    "RenderRecord",
    "ReviewAction",
    "ReviewDecision",
    "ShortsPlan",
    "ShortsPlanStatus",
    "ShortsPlatform",
    "create_shorts_plan",
    "load_shorts_plan",
    "propose_shorts_plan",
    "save_shorts_plan",
    "shorts_plan_payload",
]


SHORTS_PLATFORMS: tuple[str, ...] = (
    "youtube",
    "youtube-shorts",
    "tiktok",
    "instagram-reel",
    "instagram-post",
)

ShortsPlatform = Literal[
    "youtube",
    "youtube-shorts",
    "tiktok",
    "instagram-reel",
    "instagram-post",
]


class _StrictModel(BaseModel):
    """Frozen plan model."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


_JOB_ID_PATTERN = r"^shorts_[0-9a-f]{16}$"
_PLAN_FILENAME_RE = re.compile(r"^shorts_[0-9a-f]{16}\.plan\.json$")


ReviewAction = Literal[
    "preview",
    "approve",
    "reject",
    "trim",
    "title_hook_edit",
    "sensitive_unsuitable",
]


class ShortsPlanStatus(StrEnum):
    """The last stage any candidate in the plan reached.

    This is a progress marker, not a gate: the plan holds many candidates, so
    reviewing candidate B after packaging candidate A legitimately moves it back
    to ``reviewed``.  The gates are per candidate: rendering needs a current
    ``approve`` decision and packaging needs that candidate's renders.  The
    values equal the strings stored in plan files.
    """

    REVIEW_REQUIRED = "review_required"
    REVIEWED = "reviewed"
    RENDERED = "rendered"
    PACKAGED = "packaged"


class IntakeReport(_StrictModel):
    """Source-media facts captured at proposal time."""

    source_path: str = Field(min_length=1)
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    duration: float = Field(gt=0.0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    audio_available: bool
    format: str | None = None
    problems: tuple[str, ...] = ()


class ReviewDecision(_StrictModel):
    """One append-only human review record."""

    candidate_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
    action: ReviewAction
    start: float | None = Field(default=None, ge=0.0)
    end: float | None = Field(default=None, gt=0.0)
    title: str | None = Field(default=None, min_length=1, max_length=160)
    hook: str | None = Field(default=None, min_length=1, max_length=240)
    sensitive: bool | None = None
    unsuitable: bool | None = None
    evidence_ref: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _validate_action_shape(self) -> ReviewDecision:
        if self.action == "trim":
            if self.start is None or self.end is None or self.end <= self.start:
                raise ValueError("trim decisions require 0 <= start < end")
            forbidden = ("title", "hook", "sensitive", "unsuitable")
            if any(getattr(self, name) is not None for name in forbidden):
                raise ValueError("trim decisions must not carry title/hook/sensitive/unsuitable")
        elif self.action == "title_hook_edit":
            if self.title is None and self.hook is None:
                raise ValueError("title_hook_edit decisions require title or hook")
            if self.start is not None or self.end is not None:
                raise ValueError("title_hook_edit decisions must not carry start/end")
        elif self.action == "sensitive_unsuitable":
            if self.sensitive is None and self.unsuitable is None:
                raise ValueError("sensitive_unsuitable decisions require sensitive or unsuitable")
            if any(getattr(self, name) is not None for name in ("start", "end", "title", "hook")):
                raise ValueError("sensitive_unsuitable decisions must not carry trim/title fields")
        else:
            if any(
                getattr(self, name) is not None for name in ("start", "end", "title", "hook", "sensitive", "unsuitable")
            ):
                raise ValueError(f"{self.action} decisions must not carry extra fields")
        return self


class RenderRecord(_StrictModel):
    """One platform draft produced by the render stage."""

    candidate_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
    platform: ShortsPlatform
    output_path: str = Field(min_length=1)
    render_digest: str = Field(pattern=r"^[0-9a-f]{16}$")
    output_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    editable_subtitles: str = Field(min_length=1)
    thumbnail_path: str = Field(min_length=1)
    cache_hit: bool = False


class ShortsPlan(_StrictModel):
    """Persisted receipt consumed by downstream workflow stages."""

    schema_version: Literal[1] = 1
    job_id: str = Field(pattern=_JOB_ID_PATTERN)
    status: ShortsPlanStatus = ShortsPlanStatus.REVIEW_REQUIRED
    project_dir: str = Field(min_length=1)
    output_dir: str = Field(min_length=1)
    intake: IntakeReport
    platforms: tuple[ShortsPlatform, ...]
    config: dict[str, Any]
    transcript: tuple[TranscriptSegment, ...]
    proposals: tuple[CandidateMoment, ...]
    decisions: tuple[ReviewDecision, ...] = ()
    renders: tuple[RenderRecord, ...] = ()
    package_manifests: tuple[str, ...] = ()
    transcript_words: tuple[TranscriptWord, ...] = ()
    external_posting: Literal[False] = False

    @model_validator(mode="after")
    def _validate_invariants(self) -> ShortsPlan:
        if not self.platforms:
            raise ValueError("shorts plan must list at least one platform")
        if not self.proposals:
            raise ValueError("shorts plan must contain at least one proposal")
        proposal_ids = {item.candidate_id for item in self.proposals}
        if len(proposal_ids) != len(self.proposals):
            raise ValueError("shorts plan proposals must have unique candidate ids")
        for decision in self.decisions:
            if decision.candidate_id not in proposal_ids:
                raise ValueError(f"decision references unknown candidate {decision.candidate_id!r}")
        for render in self.renders:
            if render.candidate_id not in proposal_ids:
                raise ValueError(f"render references unknown candidate {render.candidate_id!r}")
            if render.platform not in self.platforms:
                raise ValueError(f"render platform {render.platform!r} is not in plan.platforms")
        if any(segment.end > self.intake.duration for segment in self.transcript):
            raise ValueError("shorts plan transcript segments must stay within intake.duration")
        if any(word.end > self.intake.duration for word in self.transcript_words):
            raise ValueError("shorts plan transcript words must stay within intake.duration")
        for proposal in self.proposals:
            if proposal.end > self.intake.duration:
                raise ValueError("shorts plan proposals must stay within intake.duration")
            if any(signal.timestamp > self.intake.duration for signal in proposal.source_signals):
                raise ValueError("shorts plan proposal signals must stay within intake.duration")
        if self.external_posting is not False:
            raise ValueError("external_posting must remain False")
        return self


def _plan_error(problem: str, *, code: str, cause: str, recovery: str) -> MCPVideoError:
    return MCPVideoError(
        f"Problem: {problem} Likely cause: {likely_cause(cause)} Recovery: {recovery}",
        error_type="validation_error",
        code=code,
        suggested_action={"auto_fix": False, "description": recovery},
    )


def _plan_filename(plan: ShortsPlan) -> str:
    return f"{plan.job_id}.plan.json"


def _candidate_plan_paths(root: str) -> list[str]:
    """Return sorted plan files under the root and its shorts directory."""
    if not os.path.isdir(root):
        return []
    primary = sorted(entry for entry in os.listdir(root) if _PLAN_FILENAME_RE.match(entry))
    nested_dir = os.path.join(root, "shorts")
    nested = []
    if os.path.isdir(nested_dir):
        nested = sorted(
            os.path.join("shorts", entry) for entry in os.listdir(nested_dir) if _PLAN_FILENAME_RE.match(entry)
        )
    return [os.path.join(root, entry) for entry in (*primary, *nested)]


def _resolve_plan_path(plan_path_or_dir: str) -> str:
    from ..validation import require_path_text

    try:
        require_path_text(plan_path_or_dir, "plan_path_or_dir")
    except MCPVideoError as exc:
        raise _plan_error(
            "The saved shorts plan path must be a non-empty string.",
            code="shorts_plan_malformed",
            cause=own_reason("The requested path is empty or contains invalid characters."),
            recovery="Pass an exact plan path or a directory containing one plan.",
        ) from exc
    if os.path.isfile(plan_path_or_dir):
        return _validate_artifact_input_path(plan_path_or_dir)
    if os.path.isdir(plan_path_or_dir):
        candidates = _candidate_plan_paths(os.path.realpath(plan_path_or_dir))
        if len(candidates) == 1:
            return _validate_artifact_input_path(candidates[0])
        code = "shorts_plan_not_found" if not candidates else "shorts_plan_ambiguous"
        raise _plan_error(
            "The saved shorts plan lookup was not exact.",
            code=code,
            cause=own_reason(f"Found {len(candidates)} matching plans in the requested directory."),
            recovery="Pass an exact plan path or a directory containing one plan.",
        )
    raise _plan_error(
        "The saved shorts plan could not be found.",
        code="shorts_plan_not_found",
        cause=own_reason("The requested path is not an existing plan file or directory."),
        recovery="Pass an exact plan path or a directory containing one plan.",
    )


def _plan_to_json(plan: ShortsPlan) -> str:
    """Render a plan to canonical JSON."""
    payload = plan.model_dump(mode="json")
    return (
        json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n"
    )


def _safe_output_dir(plan: ShortsPlan) -> str:
    requested = Path(plan.output_dir).expanduser().absolute()
    resolved = os.path.realpath(_validate_artifact_path(str(requested)))
    project_root = os.path.realpath(os.path.expanduser(plan.project_dir))
    has_symlink = any(path.is_symlink() for path in (requested, *requested.parents))
    if has_symlink or os.path.commonpath((project_root, resolved)) != project_root:
        raise _plan_error(
            "The plan output path is unsafe.",
            code="unsafe_path",
            cause=own_reason("The output directory resolves through a symlink or outside project_dir."),
            recovery="Choose a real directory inside project_dir.",
        )
    return resolved


def _validate_source_bounds(
    intake: IntakeReport,
    *,
    transcript: tuple[TranscriptSegment, ...] = (),
    transcript_words: tuple[TranscriptWord, ...] = (),
    signals: tuple[SourceSignal, ...] = (),
    proposals: tuple[CandidateMoment, ...] = (),
) -> None:
    """Reject transcript, signal, or candidate timestamps outside intake.duration."""
    duration = intake.duration
    if any(segment.end > duration for segment in transcript):
        raise _plan_error(
            "The Shorts transcript extends past the source duration.",
            code="shorts_out_of_range",
            cause=own_reason("one or more transcript segments exceed intake.duration."),
            recovery="Provide transcript segments whose timestamps stay within the source duration.",
        )
    if any(word.end > duration for word in transcript_words):
        raise _plan_error(
            "The Shorts transcript words extend past the source duration.",
            code="shorts_out_of_range",
            cause=own_reason("one or more transcript words exceed intake.duration."),
            recovery="Provide transcript words whose timestamps stay within the source duration.",
        )
    if any(signal.timestamp > duration for signal in signals):
        raise _plan_error(
            "The Shorts source signals extend past the source duration.",
            code="shorts_out_of_range",
            cause=own_reason("one or more source signals exceed intake.duration."),
            recovery="Provide source signals whose timestamps stay within the source duration.",
        )
    if any(
        proposal.end > duration or any(signal.timestamp > duration for signal in proposal.source_signals)
        for proposal in proposals
    ):
        raise _plan_error(
            "The Shorts proposals extend past the source duration.",
            code="shorts_out_of_range",
            cause=own_reason("one or more candidate proposals exceed intake.duration."),
            recovery="Provide proposals whose timestamps stay within the source duration.",
        )


def propose_shorts_plan(
    *,
    job_id: str,
    project_dir: str,
    output_dir: str,
    intake: IntakeReport,
    platforms: Sequence[ShortsPlatform],
    transcript: tuple[TranscriptSegment, ...],
    transcript_words: tuple[TranscriptWord, ...] = (),
    signals: tuple[SourceSignal, ...] = (),
    examples: tuple[SelectionExample, ...] = (),
    config: HighlightDiscoveryConfig | None = None,
    fallback_proposals: tuple[CandidateMoment, ...] = (),
) -> ShortsPlan:
    """Persist new proposals for review; never recompute a saved candidate or transfer an approval."""
    _validate_source_bounds(
        intake,
        transcript=transcript,
        transcript_words=transcript_words,
        signals=signals,
        proposals=fallback_proposals,
    )
    selection = discover_highlights(transcript, signals=signals, examples=examples, config=config)
    proposals = selection.candidates or fallback_proposals
    if not proposals:
        raise _plan_error(
            "No Shorts candidates were found.",
            code="shorts_no_candidates",
            cause=own_reason("no complete transcript window met the requested bounds."),
            recovery="Provide more timed transcript or supply fallback proposals for review.",
        )
    _validate_source_bounds(intake, proposals=proposals)
    return save_shorts_plan(
        ShortsPlan(
            job_id=job_id,
            project_dir=project_dir,
            output_dir=output_dir,
            intake=intake,
            platforms=tuple(platforms),
            transcript=transcript,
            transcript_words=transcript_words,
            config=selection.config.model_dump(mode="json"),
            proposals=proposals,
        )
    )


def _normalise_plan_platforms(platforms: Sequence[str] | None) -> tuple[ShortsPlatform, ...]:
    raw = tuple(platforms) if platforms is not None else ("youtube-shorts", "instagram-reel")
    if not raw:
        raise _plan_error(
            "Shorts plan requires at least one platform.",
            code="invalid_platform",
            cause=own_reason("an empty platform list was supplied."),
            recovery=f"Choose one or more platforms from: {', '.join(SHORTS_PLATFORMS)}.",
        )
    deduped: list[ShortsPlatform] = []
    seen: set[str] = set()
    for item in raw:
        if item not in SHORTS_PLATFORMS:
            raise _plan_error(
                "Unknown shorts platform requested.",
                code="invalid_platform",
                cause=own_reason(f"unsupported platform {rejected_value(item)}."),
                recovery=f"Choose from: {', '.join(SHORTS_PLATFORMS)}.",
            )
        if item not in seen:
            seen.add(item)
            deduped.append(cast(ShortsPlatform, item))
    return tuple(deduped)


def shorts_plan_payload(plan: ShortsPlan, *, include_plan_path: bool = False) -> dict[str, Any]:
    """Return canonical public dictionary representation for a ``ShortsPlan``."""
    payload: dict[str, Any] = {
        "job_id": plan.job_id,
        "status": plan.status,
        "platforms": list(plan.platforms),
        "proposals": [item.model_dump(mode="json") for item in plan.proposals],
        "decisions": [item.model_dump(mode="json") for item in plan.decisions],
        "renders": [item.model_dump(mode="json") for item in plan.renders],
        "package_manifests": list(plan.package_manifests),
        "external_posting": False,
        "source_path": plan.intake.source_path,
    }
    if include_plan_path:
        payload["project_dir"] = plan.project_dir
        payload["output_dir"] = plan.output_dir
        payload["plan_path"] = os.path.join(os.path.realpath(os.path.expanduser(plan.output_dir)), _plan_filename(plan))
    return payload


def _resolve_plan_dirs(resolved_input: str, project_dir: str | None, output_dir: str | None) -> tuple[str, str]:
    if project_dir is None and output_dir is None:
        resolved_project = os.path.dirname(resolved_input)
        return resolved_project, os.path.join(resolved_project, "shorts_plans")
    if project_dir is None:
        resolved_output = os.path.abspath(os.path.expanduser(str(output_dir)))
        return resolved_output, resolved_output
    if output_dir is None:
        resolved_project = os.path.abspath(os.path.expanduser(project_dir))
        return resolved_project, os.path.join(resolved_project, "shorts_plans")
    return (
        os.path.abspath(os.path.expanduser(project_dir)),
        os.path.abspath(os.path.expanduser(output_dir)),
    )


def _normalise_shorts_inputs(
    transcript: Sequence[TranscriptSegment | dict[str, Any]] | None,
    transcript_words: Sequence[TranscriptWord | dict[str, Any]],
    signals: Sequence[SourceSignal | dict[str, Any]],
    examples: Sequence[SelectionExample | dict[str, Any]],
    fallback_proposals: Sequence[CandidateMoment | dict[str, Any]],
    config: HighlightDiscoveryConfig | dict[str, Any] | None,
    duration: float,
) -> tuple[
    tuple[TranscriptSegment, ...],
    tuple[TranscriptWord, ...],
    tuple[SourceSignal, ...],
    tuple[SelectionExample, ...],
    tuple[CandidateMoment, ...],
    HighlightDiscoveryConfig | None,
]:
    seg_models = tuple(
        item if isinstance(item, TranscriptSegment) else TranscriptSegment.model_validate(item)
        for item in (transcript or ())
    )
    word_models = tuple(
        item if isinstance(item, TranscriptWord) else TranscriptWord.model_validate(item) for item in transcript_words
    )
    signal_models = tuple(
        item if isinstance(item, SourceSignal) else SourceSignal.model_validate(item) for item in signals
    )
    example_models = tuple(
        item if isinstance(item, SelectionExample) else SelectionExample.model_validate(item) for item in examples
    )
    fallback_models = tuple(
        item if isinstance(item, CandidateMoment) else CandidateMoment.model_validate(item)
        for item in fallback_proposals
    )
    cfg_model: HighlightDiscoveryConfig | None
    if config is None:
        if seg_models and duration < 15.0:
            min_dur = max(0.25, min(2.0, duration * 0.5))
            cfg_model = HighlightDiscoveryConfig(min_duration=min_dur, max_duration=max(duration, min_dur + 0.1))
        else:
            cfg_model = None
    elif isinstance(config, HighlightDiscoveryConfig):
        cfg_model = config
    else:
        cfg_model = HighlightDiscoveryConfig.model_validate(config)
    return seg_models, word_models, signal_models, example_models, fallback_models, cfg_model


def _default_fallback_and_job_id(
    source_sha256: str,
    selected_platforms: tuple[ShortsPlatform, ...],
    seg_models: tuple[TranscriptSegment, ...],
    fallback_models: tuple[CandidateMoment, ...],
    duration: float,
    job_id: str | None,
) -> tuple[tuple[CandidateMoment, ...], str]:
    if not seg_models and not fallback_models:
        clip_end = min(duration, 30.0)
        excerpt = "(no transcript provided)"
        fallback_models = (
            CandidateMoment(
                candidate_id="cand_001",
                start=0.0,
                end=clip_end,
                transcript_excerpt=excerpt,
                suggested_title="Opening clip",
                suggested_hook="Opening clip",
                rationale="Source-duration fallback window when no transcript was provided.",
                confidence=0.5,
                dedup_key=canonical_dedup_key(start=0.0, end=clip_end, excerpt=excerpt, sensitivity="none"),
            ),
        )
    if job_id is None:
        seed = json.dumps(
            {
                "sha256": source_sha256,
                "platforms": list(selected_platforms),
                "segments": [seg.model_dump(mode="json") for seg in seg_models],
                "fallback": [fb.model_dump(mode="json") for fb in fallback_models],
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        job_id = f"shorts_{hashlib.sha256(seed).hexdigest()[:16]}"
    return fallback_models, job_id


def create_shorts_plan(
    input_path: str,
    *,
    output_dir: str | None = None,
    project_dir: str | None = None,
    platforms: Sequence[str] | None = None,
    transcript: Sequence[TranscriptSegment | dict[str, Any]] | None = None,
    transcript_words: Sequence[TranscriptWord | dict[str, Any]] = (),
    signals: Sequence[SourceSignal | dict[str, Any]] = (),
    examples: Sequence[SelectionExample | dict[str, Any]] = (),
    config: HighlightDiscoveryConfig | dict[str, Any] | None = None,
    fallback_proposals: Sequence[CandidateMoment | dict[str, Any]] = (),
    job_id: str | None = None,
) -> ShortsPlan:
    """Create and persist a strict ``ShortsPlan`` directly from a source video file."""
    from ..engine_probe import probe

    resolved_input = os.path.abspath(_validate_input_path(input_path))
    selected_platforms = _normalise_plan_platforms(platforms)
    resolved_project, resolved_output = _resolve_plan_dirs(resolved_input, project_dir, output_dir)

    info = probe(resolved_input)
    source_sha256 = _file_sha256(resolved_input)
    intake = IntakeReport(
        source_path=resolved_input,
        source_sha256=source_sha256,
        duration=info.duration,
        width=info.width,
        height=info.height,
        audio_available=bool(info.audio_stream_count > 0 or info.audio_codec),
        format=info.format,
    )
    seg_models, word_models, signal_models, example_models, fallback_models, cfg_model = _normalise_shorts_inputs(
        transcript, transcript_words, signals, examples, fallback_proposals, config, info.duration
    )
    fallback_models, resolved_job_id = _default_fallback_and_job_id(
        source_sha256, selected_platforms, seg_models, fallback_models, info.duration, job_id
    )

    return propose_shorts_plan(
        job_id=resolved_job_id,
        project_dir=resolved_project,
        output_dir=resolved_output,
        intake=intake,
        platforms=selected_platforms,
        transcript=seg_models,
        transcript_words=word_models,
        signals=signal_models,
        examples=example_models,
        config=cfg_model,
        fallback_proposals=fallback_models,
    )


@with_output_policy
def save_shorts_plan(plan: ShortsPlan) -> ShortsPlan:
    """Persist a plan atomically."""
    if not isinstance(plan, ShortsPlan):
        raise _plan_error(
            "save_shorts_plan requires a strict ShortsPlan.",
            code="invalid_plan",
            cause=own_reason("the value is not a ShortsPlan instance."),
            recovery="Construct the plan with ShortsPlan.model_validate(...) first.",
        )
    safe_output_dir = _safe_output_dir(plan)
    os.makedirs(safe_output_dir, exist_ok=True)
    target = os.path.join(safe_output_dir, _plan_filename(plan))
    payload = _plan_to_json(plan).encode("utf-8")
    with (
        durable_receipt_ownership(Path(target)),
        _atomic_artifact(target) as staged,
        _open_staged_writer(staged) as stream,
    ):
        stream.write(payload)
    return plan


def load_shorts_plan(plan_path_or_dir: str) -> ShortsPlan:
    """Load one exact, unambiguous, strictly valid plan."""
    plan_path = _resolve_plan_path(plan_path_or_dir)
    try:
        with open(plan_path, encoding="utf-8") as handle:
            raw = handle.read()
    except (OSError, UnicodeDecodeError) as exc:
        code = "shorts_plan_malformed" if isinstance(exc, UnicodeDecodeError) else "shorts_plan_not_found"
        msg = (
            "The saved shorts plan is not valid UTF-8 text."
            if isinstance(exc, UnicodeDecodeError)
            else "The saved shorts plan could not be read."
        )
        raise _plan_error(
            msg,
            code=code,
            cause=own_reason(exception_kind(exc)),
            recovery="Restore the plan file or re-run discovery to regenerate it.",
        ) from exc
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise _plan_error(
            "The saved shorts plan is not valid JSON.",
            code="shorts_plan_malformed",
            cause=own_reason(exception_kind(exc)),
            recovery="Restore the plan from a previous good backup or rerun discovery.",
        ) from exc
    try:
        return ShortsPlan.model_validate(payload)
    except Exception as exc:  # pydantic.ValidationError or coercion failure
        raise _plan_error(
            "The saved shorts plan failed strict validation.",
            code="shorts_plan_malformed",
            cause=own_reason(exception_kind(exc)),
            recovery="Restore the plan from a previous good backup or rerun discovery.",
        ) from exc
