"""Guarded body replacement with approved-audio preservation evidence."""

from __future__ import annotations

import json
import os
import tempfile
import shutil
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .aivideo.protection import MutationIntent, assert_no_protected_collision
from .contracts import PreservationProof
from .defaults import DEFAULT_BODY_SWAP_DURATION_TOLERANCE_SECONDS
from .engine_body_swap_audio import (
    _AUDIO_STREAM_FIELDS as _AUDIO_STREAM_FIELDS,
    _AUDIO_TOPOLOGY_FIELDS as _AUDIO_TOPOLOGY_FIELDS,
    _CHANNELS_ONLY as _CHANNELS_ONLY,
    _CONTAINER_AUDIO_FIELDS as _CONTAINER_AUDIO_FIELDS,
    _DEFAULT_LAYOUTS as _DEFAULT_LAYOUTS,
    _FIXED_ORDER_CODECS as _FIXED_ORDER_CODECS,
    _HEX_DUMP_BYTES as _HEX_DUMP_BYTES,
    _UNSTATED_LAYOUTS as _UNSTATED_LAYOUTS,
    _assumed_layout as _assumed_layout,
    _audio_evidence as _audio_evidence,
    _audio_fingerprint as _audio_fingerprint,
    _audio_streams_with_counts as _audio_streams_with_counts,
    _bounded_audio_pcm_hashes as _bounded_audio_pcm_hashes,
    _canonical_audio_evidence as _canonical_audio_evidence,
    _evidence_fingerprint as _evidence_fingerprint,
    _fingerprint as _fingerprint,
    _is_adts_audio as _is_adts_audio,
    _preserved_audio as _preserved_audio,
    _require_matching_audio_topology as _require_matching_audio_topology_impl,
    _sha256 as _sha256,
    _stream_extradata as _stream_extradata,
    _supplemental_evidence as _supplemental_evidence,
    _whole_audio_hashes as _whole_audio_hashes,
)
from .errors import InputFileError, MCPVideoError, ProcessingError
from .ffmpeg_helpers import (
    _atomic_output,
    _escape_ffmpeg_filter_value,
    _get_video_duration,
    _open_staged_writer,
    _run_ffmpeg,
    _sanitize_ffmpeg_number,
    _validate_input_path,
    _validate_output_path,
)
from .projectstore import Project
from .source_identity import (
    SourceIdentity,
    VerifiedSource,
    assert_source_identity,
    copy_verified_snapshot,
    stream_source_identity,
)
from .validation import BODY_SWAP_DURATION_POLICIES


def _require_matching_audio_topology(source_identity: dict[str, Any], output_identity: dict[str, Any]) -> None:
    _require_matching_audio_topology_impl(source_identity, output_identity, _validation_error)


def _source_fingerprint(path: str) -> str:
    try:
        return stream_source_identity(path).asset_id
    except MCPVideoError:
        raise InputFileError(path, "Cannot read input while fingerprinting") from None


def _body_swap_parameters_fingerprint(duration_policy: str | None) -> str:
    """Bind authorization to the exact declared duration behavior."""
    return _sha256(
        json.dumps(
            {"duration_policy": duration_policy or "reject_mismatch"}, sort_keys=True, separators=(",", ":")
        ).encode()
    )


def _assert_bound_identity(path: str, expected: SourceIdentity) -> None:
    """Fail privately if current bytes no longer equal a verified identity."""
    try:
        assert_source_identity(path, expected)
    except MCPVideoError as exc:
        raise _validation_error("verified source identity is unavailable", "wave3_asset_integrity_failed") from exc


def _assert_bound_identities(paths: tuple[str, str], identities: tuple[SourceIdentity, SourceIdentity] | None) -> None:
    if identities is None:
        return
    for path, expected in zip(paths, identities, strict=True):
        _assert_bound_identity(path, expected)


def _validation_error(message: str, code: str = "validation_error") -> MCPVideoError:
    return MCPVideoError(message, error_type="validation_error", code=code)


def _reject_output_alias(output_path: str, inputs: tuple[str, str]) -> None:
    output_resolved = os.path.realpath(output_path)
    for input_path in inputs:
        if output_resolved == os.path.realpath(input_path):
            raise _validation_error("output path aliases an input", "invalid_output_path")
        if not os.path.exists(output_path):
            continue
        try:
            if os.path.samefile(output_path, input_path):
                raise _validation_error("output path aliases an input", "invalid_output_path")
        except OSError:
            raise _validation_error("cannot safely verify output identity", "invalid_output_path") from None


def _precheck(
    project: Project | None,
    video_source: str,
    audio_source: str,
    authorization_decision_ids: tuple[str, ...],
    duration_policy: str | None,
    *,
    source_identity: SourceIdentity | None = None,
    pass_fds: tuple[int, ...] = (),
) -> None:
    if project is None:
        return
    assert_no_protected_collision(
        project,
        MutationIntent(
            operation="body_swap",
            source_asset=(
                source_identity.asset_id if source_identity is not None else _source_fingerprint(video_source)
            ),
            audio_stream=(
                _audio_fingerprint(audio_source, pass_fds=pass_fds) if pass_fds else _audio_fingerprint(audio_source)
            ),
            operation_parameters=_body_swap_parameters_fingerprint(duration_policy),
            authorization_decision_ids=authorization_decision_ids,
        ),
    )


@dataclass(frozen=True)
class _ApprovedAudio:
    """The approved audio as it was before the render, which is what the proof compares the output with."""

    evidence: dict[str, Any]
    # Under trim_audio, the hash of the prefix the render may keep. Empty under every other policy.
    prefix_hashes: list[str]
    bound_seconds: float


def _approved_audio(
    path: str, duration_policy: str | None, bound_seconds: float, *, workspace: Path, pass_fds: tuple[int, ...] = ()
) -> _ApprovedAudio:
    """Read the approved audio before the render, so the proof speaks about the bytes that were rendered."""
    evidence = _canonical_audio_evidence(path, workspace, private_data=True, pass_fds=pass_fds)
    if duration_policy != "trim_audio":
        return _ApprovedAudio(evidence, [], bound_seconds)
    stream_count = int(evidence["identity"]["audio_stream_count"])
    prefix_hashes = _bounded_audio_pcm_hashes(path, bound_seconds, stream_count, pass_fds=pass_fds)
    return _ApprovedAudio(evidence, prefix_hashes, bound_seconds)


def _proof(source: _ApprovedAudio, output_path: str, *, preservation_required: bool) -> PreservationProof:
    """Compare the rendered output's audio with the approved audio as it was before the render.

    Both sides are read as ``_preserved_audio``, so the approved audio may be a standalone file:
    the same encoded stream in another container is the same audio, where that container gives
    the stream the same channel layout or states none.
    """
    output = _audio_evidence(output_path, private_data=True)
    source_fingerprint = _fingerprint(_preserved_audio(source.evidence))
    output_fingerprint = _fingerprint(_preserved_audio(output))
    proof = PreservationProof(
        expected="approved_audio_identical",
        method="whole_stream_and_packet_fingerprint",
        source_fingerprint=source_fingerprint,
        output_fingerprint=output_fingerprint,
        verdict="preserved" if source_fingerprint == output_fingerprint else "changed",
    )
    if preservation_required and proof.verdict != "preserved":
        raise _validation_error("approved audio preservation gate failed", "protected_element_change")
    return proof


def _trim_audio_proof(source: _ApprovedAudio, output_path: str) -> PreservationProof:
    """Prove the rendered output is a real bounded prefix of the approved audio.

    Under ``trim_audio`` the whole-stream hash cannot match, because the output is
    intentionally shorter. So the proof decodes the first ``bound_seconds`` of every
    audio stream in the output to canonical PCM and requires it to equal the same
    prefix of the approved audio, which was read before the render. Topology fields
    (codec, sample rate, channels) and the layout FFmpeg gives the stream are gated
    independently, so a stream swap that preserves samples but mutates the layout
    cannot slip through. So is each stream's configuration short of the encoded
    bytes: a render that decodes to the same samples from other codec private data
    is refused.
    """
    if not source.prefix_hashes:
        raise ProcessingError("approved audio trim prefix", 0, "", reason="prefix not read before the render")
    output = _audio_evidence(output_path, private_data=True)
    _require_matching_audio_topology(source.evidence["identity"], output["identity"])
    if _preserved_audio(source.evidence)["streams"] != _preserved_audio(output)["streams"]:
        raise _validation_error(
            "approved audio stream configuration changed under trim_audio", "protected_element_change"
        )
    stream_count = int(source.evidence["identity"]["audio_stream_count"])
    source_hashes = source.prefix_hashes
    output_hashes = _bounded_audio_pcm_hashes(output_path, source.bound_seconds, stream_count)
    source_fingerprint = _evidence_fingerprint(source_hashes)
    output_fingerprint = _evidence_fingerprint(output_hashes)
    if source_hashes != output_hashes:
        raise _validation_error(
            "approved audio trim prefix changed",
            "protected_element_change",
        )
    return PreservationProof(
        expected="approved_audio_prefix_preserved",
        method="bounded_decoded_pcm_and_topology",
        source_fingerprint=source_fingerprint,
        output_fingerprint=output_fingerprint,
        verdict="preserved",
    )


def _duration_policy_error(policy: str) -> MCPVideoError:
    return _validation_error(f"{policy} cannot resolve the supplied duration direction")


def _render_args(
    video_source: str,
    audio_source: str,
    output_path: str,
    policy: str | None,
    video_duration: float,
    audio_duration: float,
) -> list[str]:
    inputs = ["-i", video_source, "-i", audio_source]
    if policy == "pad_video":
        if video_duration > audio_duration:
            raise _duration_policy_error(policy)
        delta = _sanitize_ffmpeg_number(audio_duration - video_duration, "pad duration")
        safe_delta = _escape_ffmpeg_filter_value(str(delta))
        return [
            *inputs,
            "-filter_complex",
            f"[0:v:0]tpad=stop_mode=clone:stop_duration={safe_delta}[v]",
            "-map",
            "[v]",
            "-map",
            "1:a",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            output_path,
        ]
    if policy == "trim_video":
        if video_duration < audio_duration:
            raise _duration_policy_error(policy)
        return [
            *inputs,
            "-map",
            "0:v:0",
            "-map",
            "1:a",
            "-c:v",
            "copy",
            "-c:a",
            "copy",
            "-shortest",
            output_path,
        ]
    args = [*inputs, "-map", "0:v:0", "-map", "1:a", "-c:v", "copy", "-c:a", "copy"]
    if policy == "trim_audio":
        if audio_duration < video_duration:
            raise _duration_policy_error(policy)
        args.extend(["-t", str(_sanitize_ffmpeg_number(video_duration, "trim duration"))])
    return [*args, output_path]


def _probe_pass_fds(path: str, pass_fds: tuple[int, ...]) -> tuple[int, ...]:
    """Only pass descriptor numbers when probing an anonymous fd path."""
    return pass_fds if path.startswith(("/dev/fd/", "/proc/self/fd/")) else ()


def _render_from_descriptors(
    sources: tuple[VerifiedSource, VerifiedSource],
    rendered: Path,
    originals: tuple[str, str],
    duration_policy: str | None,
    project: Project | None,
    authorization_decision_ids: tuple[str, ...],
) -> PreservationProof:
    video, audio = sources
    video_fds = _probe_pass_fds(video.path, video.pass_fds)
    audio_fds = _probe_pass_fds(audio.path, audio.pass_fds)
    pass_fds = video_fds + audio_fds
    video_duration = _get_video_duration(video.path, pass_fds=video_fds)
    audio_duration = _get_video_duration(audio.path, pass_fds=audio_fds)
    mismatch = abs(video_duration - audio_duration) > DEFAULT_BODY_SWAP_DURATION_TOLERANCE_SECONDS
    if mismatch and duration_policy is None:
        raise _validation_error("body-swap durations differ; choose an explicit policy")
    _precheck(
        project,
        video.path,
        audio.path,
        authorization_decision_ids,
        duration_policy,
        source_identity=video.identity,
        pass_fds=pass_fds,
    )
    # Read the approved audio before the render, so the proof speaks about the bytes that were
    # rendered. The workspace holds the lossless remux the proof reads for a raw ADTS mix.
    approved = _approved_audio(
        audio.path, duration_policy, video_duration, workspace=rendered.parent, pass_fds=audio_fds
    )
    _run_ffmpeg(
        _render_args(
            video.path,
            audio.path,
            str(rendered),
            duration_policy,
            video_duration,
            audio_duration,
        ),
        pass_fds=pass_fds,
    )
    _assert_bound_identities(originals, (video.identity, audio.identity))
    if duration_policy == "trim_audio":
        return _trim_audio_proof(approved, str(rendered))
    return _proof(approved, str(rendered), preservation_required=True)


def _guarded_render(
    video_source: str,
    audio_source: str,
    output_path: str,
    duration_policy: str | None,
    project: Project | None,
    authorization_decision_ids: tuple[str, ...],
    identities: tuple[SourceIdentity, SourceIdentity],
) -> PreservationProof:
    """Publish only after anonymous inputs and private workspace are cleaned."""
    with _atomic_output(output_path) as staging:
        primary: BaseException | None = None
        tmp = tempfile.TemporaryDirectory(dir=Path(output_path).parent, prefix=".body-swap.")
        try:
            workspace = tmp.__enter__()
            try:
                root = Path(workspace)
                with ExitStack() as source_stack:
                    video = copy_verified_snapshot(
                        video_source, root / f"video{Path(video_source).suffix}", identities[0]
                    )
                    source_stack.callback(video.close)
                    audio = copy_verified_snapshot(
                        audio_source, root / f"audio{Path(audio_source).suffix}", identities[1]
                    )
                    source_stack.callback(audio.close)
                    rendered = root / f"rendered{Path(output_path).suffix}"
                    proof = _render_from_descriptors(
                        (video, audio),
                        rendered,
                        (video_source, audio_source),
                        duration_policy,
                        project,
                        authorization_decision_ids,
                    )
                    with open(rendered, "rb") as source, _open_staged_writer(staging) as writer:
                        shutil.copyfileobj(source, writer)
            except BaseException as exc:
                primary = exc
                raise
            finally:
                try:
                    tmp.__exit__(type(primary), primary, primary.__traceback__ if primary else None)
                except OSError:
                    if primary is None:
                        raise
        except OSError:
            raise ProcessingError("body-swap guarded transaction", 0, "", reason="private transaction failed") from None
    return proof


def _direct_render(
    output_path: str,
    video_source: str,
    audio_source: str,
    duration_policy: str | None,
    video_duration: float,
    audio_duration: float,
) -> PreservationProof:
    """Render the swap into a workspace beside the output and publish it once the proof passes.

    The approved audio is read before the render, so the proof speaks about the bytes that were rendered.
    The staged output goes through the guarded path's anchored publication, only after the proof passes:
    a file that appears at the destination after the consent check refuses the swap, a render that fails
    leaves nothing where there was nothing, and a cleanup that fails leaves the destination as it was,
    unless the render had already failed, in which case that failure is the one reported.
    """
    with _atomic_output(output_path) as staged:
        workspace = tempfile.mkdtemp(dir=Path(output_path).parent, prefix=".body-swap.")
        copied = False  # this render's own outcome, not what the caller happens to be handling
        try:
            approved = _approved_audio(audio_source, duration_policy, video_duration, workspace=Path(workspace))
            rendered = Path(workspace) / f"rendered{Path(output_path).suffix}"
            _run_ffmpeg(
                _render_args(video_source, audio_source, str(rendered), duration_policy, video_duration, audio_duration)
            )
            if duration_policy == "trim_audio":
                proof = _trim_audio_proof(approved, str(rendered))
            else:
                proof = _proof(approved, str(rendered), preservation_required=True)
            with open(rendered, "rb") as source, _open_staged_writer(staged) as writer:
                shutil.copyfileobj(source, writer)
            copied = True
            return proof
        finally:
            try:
                shutil.rmtree(workspace)
            except OSError as exc:  # nothing was published: the staged render goes with the publication
                if copied:  # a render that already failed is the failure reported; sys.exc_info is not ours to read
                    raise MCPVideoError(
                        "The render's workspace could not be removed; the output was left as it was",
                        error_type="processing_error",
                        code="workspace_cleanup_failed",
                    ) from exc


def body_swap(
    video_source: str,
    audio_source: str,
    output_path: str,
    *,
    duration_policy: str | None = None,
    project: Project | None = None,
    authorization_decision_ids: tuple[str, ...] = (),
    verified_source_identities: tuple[SourceIdentity, SourceIdentity] | None = None,
) -> dict[str, Any]:
    """Replace a clip's body while preserving every approved audio stream."""
    video_source = _validate_input_path(video_source)
    audio_source = _validate_input_path(audio_source)
    _validate_output_path(output_path)
    _reject_output_alias(output_path, (video_source, audio_source))
    _assert_bound_identities((video_source, audio_source), verified_source_identities)
    if duration_policy is not None and duration_policy not in BODY_SWAP_DURATION_POLICIES:
        raise _validation_error("unsupported body-swap duration policy")
    if verified_source_identities is not None:
        proof = _guarded_render(
            video_source,
            audio_source,
            output_path,
            duration_policy,
            project,
            authorization_decision_ids,
            verified_source_identities,
        )
    else:
        video_duration = _get_video_duration(video_source)
        audio_duration = _get_video_duration(audio_source)
        mismatch = abs(video_duration - audio_duration) > DEFAULT_BODY_SWAP_DURATION_TOLERANCE_SECONDS
        if mismatch and duration_policy is None:
            raise _validation_error("body-swap durations differ; choose an explicit policy")
        _precheck(project, video_source, audio_source, authorization_decision_ids, duration_policy)
        proof = _direct_render(output_path, video_source, audio_source, duration_policy, video_duration, audio_duration)
    return {
        "output_path": output_path,
        "duration_policy": duration_policy or "reject_mismatch",
        "preservation_proofs": [proof.model_dump(mode="json")],
    }
