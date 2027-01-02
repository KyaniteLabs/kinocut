"""Review and execute the closed set of spoken-direction edits."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

from .. import engine
from .._install_hints import pip_install_hint
from ..direct_validation import clean_path, invalid, validate_args, validate_plan
from ..engine_probe import probe
from ..errors import MCPVideoError
from ..ffmpeg_helpers import _atomic_artifact, _atomic_output, _validate_input_path, _validate_output_path
from ..host_probes import whisper_model_path
from ..offline import is_offline_mode
from ..operation_results import _error_result, _result
from ..output_policy import output_operation
from ..publication import open_staged_writer
from . import parse_direction, plan_direction


def _probe_whisper_status(model: str = "base") -> dict[str, Any]:
    """Side-effect-free probe of Whisper installation and local weights."""
    backend = (os.environ.get("KINOCUT_ASR_BACKEND") or "whisper").strip().lower()
    if backend == "lfm3-audio":
        return {"backend": backend, "whisper_installed": True, "model_cached": True, "offline": is_offline_mode()}
    installed = importlib.util.find_spec("whisper") is not None
    weights = whisper_model_path(model)
    cached = installed and weights.is_file()
    return {
        "backend": backend,
        "whisper_installed": installed,
        "model_cached": cached,
        "model_path": str(weights),
        "offline": is_offline_mode(),
    }


def _check_captions_dependency(plan: dict[str, Any], *, update_assumptions: bool = False) -> None:
    transcribe_step = next((step for step in plan.get("steps", []) if step.get("tool") == "video_ai_transcribe"), None)
    if transcribe_step is None:
        return
    model = str(transcribe_step.get("args", {}).get("model") or "base")
    status = _probe_whisper_status(model)
    if not status["whisper_installed"]:
        hint = pip_install_hint("transcribe")
        raise MCPVideoError(
            f"Captions need the transcribe extra and a Whisper model download. Install with: {hint}",
            error_type="dependency_error",
            code="missing_whisper",
            suggested_action={"auto_fix": False, "description": f"Run: {hint} to enable captions"},
        )
    if status["offline"] and not status["model_cached"]:
        from ..ai_engine.transcribe import _offline_whisper_path

        _offline_whisper_path(model)
    if update_assumptions and not status["model_cached"]:
        plan["assumptions"] = [
            (
                f"Captions will download the Whisper {model} model on first run (requires network if not cached), "
                "using automatic language and default subtitle style; no speech means captions are skipped."
                if a.startswith("Captions use the existing local base transcription model")
                else a
            )
            for a in plan.get("assumptions", [])
        ]


def review(
    input_path: str,
    direction: str | None = None,
    audio_path: str | None = None,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Turn the user's words verbatim into a reviewable edit plan. Never renders.

    Read assumptions back, ask the single question if present, then call
    video_direct_apply with confirm=true only after the user agrees. An optional
    voice memo is transcribed locally only when direction is empty.
    """
    input_path = _validate_input_path(input_path)
    if audio_path is not None:
        audio_path = _validate_input_path(audio_path)
    if output_path is None:
        source = Path(input_path)
        output = str(source.with_name(f"{source.stem}_direct.mp4"))
        suffix = 2
        while Path(output).exists() or Path(output).is_symlink():
            output = str(source.with_name(f"{source.stem}_direct-{suffix}.mp4"))
            suffix += 1
    else:
        output = output_path
    clean_path(output)
    # Planning never writes, so checking an existing media target here should
    # not force the caller to supply apply-time overwrite consent prematurely.
    with output_operation(True):
        _validate_output_path(output)
    if Path(output).resolve() == Path(input_path).resolve():
        invalid("Direct output must not replace the source.")
    response: dict[str, Any] = {"success": True}
    if (not direction or not direction.strip()) and audio_path:
        from ..ai_engine import ai_transcribe

        result = ai_transcribe(audio_path)
        if result.get("success") is False:
            return result
        direction = result.get("transcript", "")
        response["transcript"] = direction
    info = probe(input_path)
    metadata = info.model_dump() if hasattr(info, "model_dump") else dict(info)
    for key in ("display_width", "display_height"):
        if hasattr(info, key):
            metadata[key] = getattr(info, key)
    parsed = replace(parse_direction(direction or ""), input_path=input_path, output_path=output)
    if output_path is None:
        parsed.assumptions.append(
            "The default output is a new clip named with _direct beside the source, numbered if needed."
        )
    elif Path(output).exists():
        parsed.assumptions.append("The output already exists; applying this plan requires explicit overwrite consent.")
    signals: tuple[Any, ...] = ()
    has_audio = metadata.get(
        "has_audio", metadata.get("audio_codec") is not None if "audio_codec" in metadata else False
    )
    if parsed.editorial_selection and has_audio and Path(input_path).is_file():
        from ..product.highlight_discovery import extract_audio_energy_signals

        try:
            signals = extract_audio_energy_signals(input_path)
        except MCPVideoError as exc:
            if exc.code in {"process_ownership_unavailable", "process_cleanup_failed"}:
                raise
            signals = ()
        except (OSError, ValueError):
            signals = ()
    plan = plan_direction(parsed, metadata, signals=signals).to_dict()
    _check_captions_dependency(plan, update_assumptions=True)
    plan_id = hashlib.sha256(json.dumps(plan, sort_keys=True, allow_nan=False).encode()).hexdigest()
    response.update(plan=plan, assumptions=plan["assumptions"], question=plan["question"], plan_id=plan_id)
    return _with_conversation_proposal(response, direction or "", plan, metadata)


def _with_conversation_proposal(
    response: dict[str, Any], direction: str, plan: dict, metadata: dict[str, Any]
) -> dict[str, Any]:
    """F-V01-5: when direct cannot render an interior removal, answer with the conversation proposal instead."""
    proposal = _conversation_proposal(direction, plan, metadata)
    if proposal is None:
        return response
    response["conversation_proposal"] = proposal
    response["question"] = None
    response["assumptions"] = [
        *plan["assumptions"],
        "Direct cannot render an interior removal; this is a conversation proposal (kino conversation or "
        "video_conversation). Reviewing it changed nothing.",
    ]
    return response


def _conversation_proposal(direction: str, plan: dict, metadata: dict[str, Any]) -> dict[str, Any] | None:
    """When the direct plan expresses nothing, read the words with the conversation grammar (no fork)."""
    if plan.get("steps"):
        return None
    from ..conversation import grammar

    read = grammar.interpret(direction, clip_seconds=float(metadata.get("duration") or 0.0) or None)
    if read.kind != "proposal" or read.operation != "set_removal":
        return None
    duration = float(metadata.get("duration") or 0.0)
    seconds = read.args.get("seconds") or (read.args.get("head_seconds"), read.args.get("tail_seconds"))
    if duration and any(float(value) > duration for value in seconds if value is not None):
        return None  # beyond the source: the controller would reject it, so direct does not propose it
    return {
        "operation": read.operation,
        "args": {key: (list(value) if isinstance(value, tuple) else value) for key, value in read.args.items()},
        "time_domain": "original",
        "applies_to": "conversation",
    }


def _run_step(tool: str, args: dict) -> dict:
    """Dispatch only to the media engines; no evaluation or shell text."""
    if tool == "video_ai_transcribe":
        from ..ai_engine import ai_transcribe
        from ..ai_engine.transcribe import _format_srt

        # Keep sidecar publication under the same artifact guard as other plans.
        result = ai_transcribe(args["input_path"], model=args["model"])
        if result.get("success") is False:
            return result
        if result.get("transcript", "").strip() and result.get("segments"):
            with _atomic_artifact(args["output_srt"]) as staged, open_staged_writer(staged) as handle:
                handle.write(_format_srt(result["segments"]).encode("utf-8"))
            return {"success": True, **result, "output_srt": args["output_srt"]}
        return {"success": True, **result, "no_speech": True}
    if tool == "video_ai_remove_silence":
        from ..ai_engine import ai_remove_silence

        return _result(
            ai_remove_silence(
                args["input_path"],
                args["output_path"],
                args["silence_threshold"],
                args["min_silence_duration"],
                args["keep_margin"],
            )
        )
    handlers = {
        "video_trim": engine.trim,
        "video_speed": engine.speed,
        "video_crop": engine.crop,
        "video_resize": engine.resize,
        "video_normalize_audio": engine.normalize_audio,
        "video_subtitles": engine.subtitles,
        "video_thumbnail": engine.thumbnail,
        "video_add_audio": engine.add_audio,
    }
    result = _result(handlers[tool](**args))
    if tool == "video_add_audio":
        from ..receipts_ai_video import attach_add_audio_receipt

        return attach_add_audio_receipt(result, args["duration_policy"])
    return result


def _stat_or_none(path: str | None) -> os.stat_result | None:
    try:
        return Path(path).stat() if path else None
    except OSError:
        return None


def _artifact_changed(before: os.stat_result | None, after: os.stat_result | None) -> bool:
    if after is None:
        return False
    if before is None:
        return True
    return (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    )


def _execute_step(tool: str, args: dict[str, Any], current: str) -> dict[str, Any]:
    """Validate one step's paths and arguments, then run it; errors become results."""
    try:
        validate_args(tool, args)
        _validate_input_path(clean_path(current))
        if tool == "video_subtitles":
            _validate_input_path(clean_path(args["subtitle_path"]))
        if tool != "video_ai_transcribe":
            _validate_output_path(clean_path(args["output_path"]))
        if tool == "video_trim":
            # Cleanup has unknown length until rendered. Never overrun it.
            info = probe(current)
            duration = info["duration"] if isinstance(info, dict) else info.duration
            available = duration - args["start"]
            if available < 0.01:
                invalid("Trim begins after the available video.")
            if "duration" in args:
                args["duration"] = min(args["duration"], available)
        return _run_step(tool, args)
    except Exception as exc:
        return _error_result(exc)


def _dry_run_result(plan: dict[str, Any]) -> dict[str, Any]:
    """Report a validated plan without rendering anything."""
    return {
        "success": True,
        "dry_run": True,
        "step_count": len(plan["steps"]),
        "steps": plan["steps"],
        "assumptions": plan.get("assumptions", []),
        "question": plan.get("question"),
        "output_path": plan["output_path"],
        "receipts": [],
    }


def _copy_silent_output(current: str, plan: dict[str, Any]) -> str:
    """Copy the last render to the plan output when no speech was transcribed."""
    output = plan["output_path"]
    _validate_input_path(clean_path(current))
    _validate_output_path(clean_path(output))
    with (
        _atomic_output(output) as staged,
        open(current, "rb") as src_handle,
        open_staged_writer(staged) as dst_handle,
    ):
        shutil.copyfileobj(src_handle, dst_handle)
    return output


def _cleanup_intermediates(produced: list[str], plan: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """Remove rendered intermediates; return (kept, removed, retained)."""
    final_output = os.path.realpath(plan["output_path"])
    intermediate_paths = {
        os.path.realpath(step["args"]["output_path"])
        for step in plan["steps"]
        if step["tool"] not in {"video_ai_transcribe", "video_thumbnail"}
        and os.path.realpath(step["args"]["output_path"]) != final_output
    }
    removed, retained = [], []
    for path in produced:
        resolved = os.path.realpath(path)
        if resolved == final_output or resolved not in intermediate_paths:
            continue
        try:
            Path(path).unlink()
        except FileNotFoundError:
            removed.append(path)
        except OSError:
            retained.append(path)
        else:
            removed.append(path)
    return [path for path in produced if path not in removed], removed, retained


def _ensure_no_unresolved_questions(plan: dict) -> None:
    question = plan.get("question")
    has_question = bool(question.strip()) if isinstance(question, str) else bool(question)
    ambiguities = plan.get("ambiguities") or plan.get("ambiguity")
    if has_question or ambiguities:
        raise MCPVideoError(
            "Direct plan has unresolved question or ambiguity entries; resolve them before applying.",
            error_type="validation_error",
            code="unresolved_direct_question",
        )


def _run_planned_step(
    index: int,
    step: dict[str, Any],
    current: str,
    no_speech: bool,
) -> tuple[dict[str, Any], str | None, bool, str]:
    tool = step["tool"]
    args = dict(step["args"])
    if tool == "video_add_audio":
        args.update(video_path=current, audio_path=current)
    else:
        args["input_path"] = current
    if tool == "video_subtitles" and no_speech:
        return (
            {"step": index, "tool": tool, "success": True, "skipped": "No speech was transcribed."},
            None,
            no_speech,
            current,
        )
    artifact = args.get("output_srt") if tool == "video_ai_transcribe" else args["output_path"]
    before = _stat_or_none(artifact)
    result = _execute_step(tool, args, current)
    created_artifact: str | None = None
    if artifact and _artifact_changed(before, _stat_or_none(artifact)):
        created_artifact = artifact
    elif result.get("success") and not result.get("no_speech"):
        result = {
            "success": False,
            "error": {
                "type": "processing_error",
                "code": "missing_direct_output",
                "message": "The step returned without producing its planned artifact.",
            },
        }
    receipt = {"step": index, "tool": tool, "args": args, "success": result.get("success", False), "result": result}
    next_no_speech = result.get("no_speech", False) if tool == "video_ai_transcribe" else no_speech
    next_current = (
        current
        if (not receipt["success"] or tool in {"video_ai_transcribe", "video_thumbnail"})
        else args["output_path"]
    )
    return receipt, created_artifact, next_no_speech, next_current


def _cleanup_on_failure(produced: list[str], plan: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """Remove all artifacts created by a failed apply run (except final_output) so retries stay clean."""
    final_output = os.path.realpath(plan["output_path"])
    removed, retained = [], []
    for path in produced:
        if os.path.realpath(path) == final_output:
            continue
        try:
            Path(path).unlink()
        except FileNotFoundError:
            removed.append(path)
        except OSError:
            retained.append(path)
        else:
            removed.append(path)
    return [path for path in produced if path not in removed], removed, retained


def _preflight_apply_captions(plan: dict[str, Any]) -> None:
    if _run_step is not _ORIGINAL_RUN_STEP:
        return
    from .. import ai_engine
    from ..ai_engine import transcribe as transcribe_mod

    if ai_engine.ai_transcribe is not transcribe_mod.ai_transcribe:
        return
    _check_captions_dependency(plan)


def _failure_response(
    *,
    failed_step: int,
    failed_tool: str,
    error: dict[str, Any] | None,
    receipts: list[dict[str, Any]],
    produced: list[str],
    plan: dict[str, Any],
) -> dict[str, Any]:
    remaining, removed, retained = _cleanup_on_failure(produced, plan)
    payload: dict[str, Any] = {
        "success": False,
        "failed_step": failed_step,
        "failed_tool": failed_tool,
        "error": error,
        "receipts": receipts,
        "produced": remaining,
        "output_path": remaining[-1] if remaining else None,
    }
    if removed or retained:
        payload["cleanup"] = {"intermediates_removed": removed, "intermediates_retained": retained}
    return payload


def apply(plan: dict, confirm: bool = False) -> dict[str, Any]:
    """Validate a reviewed direct plan; render only with explicit confirm=true.

    Hand-edited tools, paths and arguments are checked before any execution.
    Stops at the first failure, cleans up leftovers produced in this run, and
    reports receipts. Intermediate video renders are removed on success too.
    """
    if type(confirm) is not bool:
        invalid("confirm must be an explicit boolean.")
    plan = validate_plan(copy.deepcopy(plan))
    if not confirm:
        return _dry_run_result(plan)
    _ensure_no_unresolved_questions(plan)
    _preflight_apply_captions(plan)
    current = plan["input_path"]
    receipts, produced = [], []
    no_speech = False
    for index, step in enumerate(plan["steps"], 1):
        receipt, created_artifact, no_speech, current = _run_planned_step(index, step, current, no_speech)
        if created_artifact is not None:
            produced.append(created_artifact)
        receipts.append(receipt)
        if not receipt["success"]:
            return _failure_response(
                failed_step=index,
                failed_tool=step["tool"],
                error=receipt["result"].get("error"),
                receipts=receipts,
                produced=produced,
                plan=plan,
            )
    if no_speech and current != plan["output_path"]:
        try:
            current = _copy_silent_output(current, plan)
        except Exception as exc:
            return _failure_response(
                failed_step=len(plan["steps"]),
                failed_tool="video_direct_apply",
                error=_error_result(exc).get("error"),
                receipts=receipts,
                produced=produced,
                plan=plan,
            )
        produced.append(current)
    produced, removed, retained = _cleanup_intermediates(produced, plan)
    result = {"success": True, "dry_run": False, "receipts": receipts, "produced": produced, "output_path": current}
    if retained:
        result["cleanup"] = {"intermediates_removed": removed, "intermediates_retained": retained}
    return result


_ORIGINAL_RUN_STEP = _run_step
