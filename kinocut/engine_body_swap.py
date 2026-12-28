"""Guarded body replacement with approved-audio preservation evidence."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import shutil
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .aivideo.protection import MutationIntent, assert_no_protected_collision
from .contracts import PreservationProof
from .defaults import (
    DEFAULT_BODY_SWAP_DURATION_TOLERANCE_SECONDS,
    DEFAULT_FFMPEG_TIMEOUT,
)
from .errors import InputFileError, MCPVideoError, ProcessingError
from .ffmpeg_helpers import (
    _atomic_output,
    _open_staged_writer,
    _escape_ffmpeg_filter_value,
    _get_video_duration,
    _run_ffmpeg,
    _run_ffprobe_json,
    _run_command,
    _sanitize_ffmpeg_number,
    _validate_input_path,
    _validate_output_path,
)
from .projectstore import Project
from .rescue.verifier import _av_end_delta, _packets, _stream_counts
from .source_identity import (
    SourceIdentity,
    VerifiedSource,
    assert_source_identity,
    copy_verified_snapshot,
    stream_source_identity,
)
from .validation import BODY_SWAP_DURATION_POLICIES
from .limits import FFPROBE_TIMEOUT

# The audio of a stored file, as one hash. Projects keep this value in protection locks and in
# human decisions, so its shape does not change. It names the audio where it sits, container
# included; the preservation proof compares ``_preserved_audio`` instead.
_AUDIO_STREAM_FIELDS = (
    "codec_name",
    "codec_tag_string",
    "sample_fmt",
    "sample_rate",
    "channels",
    "channel_layout",
    "bits_per_sample",
    "time_base",
    "extradata_size",
    "nb_read_packets",
)


def _sha256(payload: bytes) -> str:
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _source_fingerprint(path: str) -> str:
    try:
        return stream_source_identity(path).asset_id
    except MCPVideoError:
        raise InputFileError(path, "Cannot read input while fingerprinting") from None


def _body_swap_parameters_fingerprint(duration_policy: str | None) -> str:
    """Bind authorization to the exact declared duration behavior."""

    payload = {"duration_policy": duration_policy or "reject_mismatch"}
    return _sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())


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


def _audio_streams_with_counts(path: str, *, pass_fds: tuple[int, ...] = ()) -> list[dict[str, Any]]:
    result = _run_command(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a",
            "-count_packets",
            "-show_entries",
            "stream=index,codec_name,codec_tag_string,sample_fmt,sample_rate,"
            "channels,channel_layout,bits_per_sample,time_base,extradata_size,nb_read_packets",
            "-of",
            "json",
            path,
        ],
        timeout=FFPROBE_TIMEOUT,
        pass_fds=pass_fds,
    )
    try:
        streams = json.loads(result.stdout).get("streams", [])
    except json.JSONDecodeError as exc:
        raise ProcessingError("ffprobe audio stream counts", 0, "", reason="invalid stream JSON") from exc
    if not streams or any(stream.get("nb_read_packets") is None for stream in streams):
        raise ProcessingError("ffprobe audio stream counts", 0, "", reason="missing exact packet count")
    return streams


def _hex64(value: str) -> bool:
    return len(value) == 64 and all(character in "0123456789abcdef" for character in value)


def _hex_digest(value: str) -> bool:
    """A hash in hex, in the length of the one Kinocut asks a hash muxer for: md5 or sha256."""
    return len(value) in (32, 64) and all(character in "0123456789abcdef" for character in value)


def _side_data_tail(tail: list[str]) -> bool:
    """Return whether the fields after a version 2 hash line are exactly the coded side data FFmpeg prints.

    FFmpeg 9 writes ``S=<count>`` and then a size and a hash per element when a packet carries coded
    side data, for example audio with ReplayGain tags or video packets copied out of an MPEG-TS.
    Each hash describes the side data, not the stream or the frame, and is the same on every line
    that carries the same values.
    """
    if not tail:
        return True
    count = tail[0].removeprefix("S=")
    if not tail[0].startswith("S=") or not _decimal(count) or len(tail) != 1 + 2 * int(count):
        return False
    return all(_decimal(size) and _hex_digest(digest) for size, digest in zip(tail[1::2], tail[2::2], strict=True))


def _decimal(value: str) -> bool:
    """Return whether a value is a number FFmpeg could have printed.

    ``str.isdigit`` alone also accepts characters such as ``²``, which ``int`` then refuses.
    """
    return value.isascii() and value.isdigit()


def _parse_stream_hashes(stdout: str) -> list[str]:
    """Normalize ffmpeg ``-f streamhash`` lines into ``sha256:`` tokens, in order.

    Version 1, the default up to FFmpeg 8, writes ``0,a,SHA256=<hex>`` per stream. Version 2, FFmpeg 9's
    default, names the algorithm once in a ``#hash: SHA256`` header and writes ``0, <size>, <hex>``, then
    appends the coded side data a stream carries. Both versions are read for the stream hash itself,
    which is never the last field of a line that has side data. A line of any other shape yields no
    hash, so the caller fails closed.
    """
    lines = stdout.splitlines()
    header_hash = next((line.split(":", 1)[1].strip().upper() for line in lines if line.startswith("#hash:")), "")
    hashes: list[str] = []
    for line in lines:
        if not line or line.startswith("#"):
            continue
        fields = [field.strip() for field in line.split(",")]
        if header_hash:
            if len(fields) < 3 or not fields[0].isdigit() or not fields[1].isdigit() or not _side_data_tail(fields[3:]):
                continue
            algorithm, value = header_hash, fields[2].lower()
        else:
            if len(fields) != 3 or not fields[0].isdigit():
                continue
            name, separator, value = fields[2].partition("=")
            if not separator:
                continue
            algorithm, value = name.upper(), value.strip().lower()
        if algorithm == "SHA256" and _hex64(value):
            hashes.append("sha256:" + value)
    return hashes


def _whole_audio_hashes(path: str, expected_streams: int, *, pass_fds: tuple[int, ...] = ()) -> list[str]:
    result = _run_command(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            path,
            "-map",
            "0:a",
            "-c",
            "copy",
            "-f",
            "streamhash",
            "-hash",
            "sha256",
            "-",
        ],
        timeout=DEFAULT_FFMPEG_TIMEOUT,
        pass_fds=pass_fds,
    )
    hashes = _parse_stream_hashes(result.stdout)
    if len(hashes) != expected_streams:
        raise ProcessingError("ffmpeg whole audio stream hash", 0, "", reason="incomplete stream hashes")
    return hashes


def _bounded_audio_pcm_hashes(
    path: str,
    bound_seconds: float,
    expected_streams: int,
    *,
    pass_fds: tuple[int, ...] = (),
) -> list[str]:
    """Hash the first ``bound_seconds`` of every audio stream as decoded PCM.

    Re-decoding to ``pcm_s16le`` is independent of muxer packet layout, so this
    catches sample-level substitution or re-encode corruption even when the
    container-level packet sequence and stream topology look plausible. The
    bound is shared between the approved source and the rendered output so a
    legitimate ``-c:a copy -t`` cut produces identical per-stream hashes.
    """
    bound = str(_sanitize_ffmpeg_number(bound_seconds, "audio bound"))
    result = _run_command(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            path,
            "-map",
            "0:a",
            "-t",
            bound,
            "-c:a",
            "pcm_s16le",
            "-f",
            "streamhash",
            "-hash",
            "sha256",
            "-",
        ],
        timeout=DEFAULT_FFMPEG_TIMEOUT,
        pass_fds=pass_fds,
    )
    hashes = _parse_stream_hashes(result.stdout)
    if len(hashes) != expected_streams:
        raise ProcessingError("ffmpeg bounded audio PCM hash", 0, "", reason="incomplete stream hashes")
    return hashes


def _supplemental_evidence(
    raw: dict[str, Any],
    packets: list[dict[str, Any]],
) -> dict[str, Any]:
    audio_indices = {
        int(stream.get("index", -1)): position
        for position, stream in enumerate(raw.get("streams", []))
        if stream.get("codec_type") == "audio"
    }
    audio_packets = []
    for packet in packets:
        index = int(packet.get("stream_index", -1))
        if index not in audio_indices:
            continue
        audio_packets.append(
            {
                "stream": audio_indices[index],
                **{field: packet.get(field) for field in ("pts_time", "dts_time", "duration_time")},
            }
        )
    return {
        "bounded_audio_packets": audio_packets,
        "stream_counts": _stream_counts(raw),
        "av_end_delta": _av_end_delta(raw, packets),
    }


def _audio_evidence(path: str, *, private_data: bool = False, pass_fds: tuple[int, ...] = ()) -> dict[str, Any]:
    if not pass_fds:
        path = _validate_input_path(path)
    raw = _run_ffprobe_json(path, pass_fds=pass_fds)
    streams = _audio_streams_with_counts(path, pass_fds=pass_fds)
    verifier_packets = _packets(path, pass_fds=pass_fds)
    stream_count = _stream_counts(raw).get("audio", 0)
    if stream_count != len(streams):
        raise ProcessingError("ffprobe audio stream counts", 0, "", reason="inconsistent stream counts")
    evidence: dict[str, Any] = {
        "identity": {
            "streams": [{field: stream.get(field) for field in _AUDIO_STREAM_FIELDS} for stream in streams],
            "audio_stream_count": stream_count,
            "whole_stream_hashes": _whole_audio_hashes(path, stream_count, pass_fds=pass_fds),
        },
        "supplemental": _supplemental_evidence(raw, verifier_packets),
    }
    if private_data:
        # Read apart from the identity: projects persist the identity, and its shape does not change.
        evidence["extradata"] = _stream_extradata(path, pass_fds=pass_fds)
    return evidence


_HEX_DUMP_BYTES = re.compile(r"^[0-9a-f]+: ((?:[0-9a-f]{2} ?)+)")


def _stream_extradata(path: str, *, pass_fds: tuple[int, ...] = ()) -> list[str]:
    """Return each audio stream's codec private data as hex, in stream order; empty for a stream with none."""
    result = _run_command(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_data",
            "-show_entries",
            "stream=extradata",
            "-of",
            "json",
            path,
        ],
        timeout=FFPROBE_TIMEOUT,
        pass_fds=pass_fds,
    )
    try:
        streams = json.loads(result.stdout).get("streams", [])
    except json.JSONDecodeError as exc:
        raise ProcessingError("ffprobe audio private data", 0, "", reason="invalid stream JSON") from exc
    # ffprobe prints the data as a hex dump: an offset, then the bytes, then ASCII.
    return [
        "".join(
            match.group(1).replace(" ", "")
            for line in stream.get("extradata", "").splitlines()
            if (match := _HEX_DUMP_BYTES.match(line))
        )
        for stream in streams
    ]


def _fingerprint(payload: Any) -> str:
    return _sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())


def _audio_fingerprint(path: str, *, pass_fds: tuple[int, ...] = ()) -> str:
    identity = _audio_evidence(path, pass_fds=pass_fds)["identity"]
    return _fingerprint(identity)


def _is_adts_audio(path: str, *, pass_fds: tuple[int, ...] = ()) -> bool:
    """Whether ffprobe reads this file with the raw ADTS demuxer, as a stream of AAC frames."""
    evidence = _run_ffprobe_json(path, pass_fds=pass_fds)
    formats = evidence.get("format", {}).get("format_name", "").split(",")
    return "aac" in formats and any(stream.get("codec_name") == "aac" for stream in evidence.get("streams", []))


def _canonical_audio_evidence(
    audio_path: str,
    workspace: Path,
    *,
    private_data: bool = False,
    pass_fds: tuple[int, ...] = (),
) -> dict[str, Any]:
    """Read the approved audio in the form a faithful container stores it.

    FFmpeg's raw ADTS demuxer hands out every frame with its seven-byte ADTS header on, and every
    container strips that header again when it stores the stream (FFmpeg inserts its own
    ``aac_adtstoasc`` filter on the way in), so a faithful copy of an ADTS file never hashes like
    the file itself. When ffprobe reads the approved audio as raw ADTS, the proof compares the
    output with the approved bytes after a lossless ``-c copy`` remux: the same packets with the
    headers off and the AudioSpecificConfig they state, decoding to the same audio. Every other
    input is read as itself, and a remux that cannot be produced fails the operation.
    """
    if not _is_adts_audio(audio_path, pass_fds=pass_fds):
        return _audio_evidence(audio_path, private_data=private_data, pass_fds=pass_fds)
    canonical = workspace / "approved-audio.mkv"
    _run_ffmpeg(["-i", audio_path, "-map", "0:a", "-c:a", "copy", str(canonical)], pass_fds=pass_fds)
    return _audio_evidence(str(canonical), private_data=private_data, pass_fds=pass_fds)


# What the container says about a stream, not what the stream is. The output container picks the
# codec tag and the time base, and it decides how PCM is cut into packets: a faithful re-mux into
# another container changes each of them without touching a byte of audio.
_CONTAINER_AUDIO_FIELDS = frozenset({"codec_tag_string", "time_base", "nb_read_packets"})
# Codecs whose own bitstream fixes the channel order, so no container label can change what a
# decoder produces. FLAC states a native channel order for one to eight channels in its format;
# the same FLAC bytes decode to the same channels in the same order whatever a container labels
# them, so the layout is read from the channel count alone.
_FIXED_ORDER_CODECS = frozenset({"flac"})
# The layout FFmpeg gives a stream whose container states none, by channel count.
_DEFAULT_LAYOUTS = {1: "mono", 2: "stereo", 3: "2.1", 4: "4.0", 5: "5.0", 6: "5.1", 7: "6.1", 8: "7.1"}
# How ffprobe spells "no layout stated": empty, ``unknown``, or a bare channel count.
_UNSTATED_LAYOUTS = frozenset({"", "unknown", None})
_CHANNELS_ONLY = re.compile(r"\d+ channels?")


def _assumed_layout(stream: dict[str, Any]) -> str | None:
    """Return the channel layout FFmpeg gives a stream: the one its container states, or the one it
    assumes.

    A codec whose bitstream fixes the channel order decodes the same whatever the container labels
    it, so its layout is read from the channel count alone. FLAC is one: its format states the
    native order for up to eight channels, so a 5.1 FLAC whose MP4 copy is labelled ``5.1(side)``
    decodes to byte-identical six-channel PCM.

    A container that states no layout does not leave the stream without one. When FFmpeg must name
    one, it takes the first layout it knows with that many channels, so an unstated stream with
    three channels becomes 2.1, with six 5.1, whatever it was mixed as. None when FFmpeg knows no
    layout with that many channels.
    """
    if stream.get("codec_name") in _FIXED_ORDER_CODECS:
        channels = stream.get("channels")
        return _DEFAULT_LAYOUTS.get(channels) if isinstance(channels, int) else None
    stated = stream.get("channel_layout")
    if stated is not None and stated not in _UNSTATED_LAYOUTS and not _CHANNELS_ONLY.fullmatch(stated):
        return stated
    channels = stream.get("channels")
    return _DEFAULT_LAYOUTS.get(channels) if isinstance(channels, int) else None


def _preserved_audio(evidence: dict[str, Any]) -> dict[str, Any]:
    """Return the part of a file's audio evidence that has to come through a render unchanged.

    Per stream: the codec, the sample format, the rate, the channel count, the layout FFmpeg gives
    it, the bit depth and the codec's private data. Then the stream count and the hash of every
    stream's encoded bytes. Two files that are equal here carry the same stream configuration and
    the same encoded bytes.
    """
    identity = evidence["identity"]
    private_data = evidence["extradata"]
    if len(private_data) != len(identity["streams"]):
        raise ProcessingError("audio private data", 0, "", reason="inconsistent stream counts")
    return {
        "streams": [
            {
                **{
                    field: value
                    for field, value in stream.items()
                    if field not in _CONTAINER_AUDIO_FIELDS and field not in ("channel_layout", "extradata_size")
                },
                "channel_layout": _assumed_layout(stream),
                "extradata": data,
            }
            for stream, data in zip(identity["streams"], private_data, strict=True)
        ],
        "audio_stream_count": identity["audio_stream_count"],
        "whole_stream_hashes": identity["whole_stream_hashes"],
    }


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


# Topology fields preserved by ``-c:a copy``: mutations here would let a
# hostile renderer swap codec or channel count while keeping samples
# superficially plausible, so they are gated independently of the PCM hash.
# The layout a decoder gives each stream follows.
_AUDIO_TOPOLOGY_FIELDS = (
    "codec_name",
    "sample_fmt",
    "sample_rate",
    "channels",
)


def _require_matching_audio_topology(
    source_identity: dict[str, Any],
    output_identity: dict[str, Any],
) -> None:
    """Reject stream-count or per-stream topology drift under trim_audio."""
    source_count = source_identity.get("audio_stream_count")
    output_count = output_identity.get("audio_stream_count")
    if source_count != output_count:
        raise _validation_error(
            "audio stream count changed under trim_audio",
            "protected_element_change",
        )
    source_streams = source_identity.get("streams", [])
    output_streams = output_identity.get("streams", [])
    if len(source_streams) != len(output_streams):
        raise _validation_error(
            "audio stream metadata changed under trim_audio",
            "protected_element_change",
        )
    for source_stream, output_stream in zip(source_streams, output_streams, strict=True):
        topology_changed = any(source_stream.get(field) != output_stream.get(field) for field in _AUDIO_TOPOLOGY_FIELDS)
        if topology_changed or _assumed_layout(source_stream) != _assumed_layout(output_stream):
            raise _validation_error("audio stream topology changed under trim_audio", "protected_element_change")


def _evidence_fingerprint(hashes: list[str]) -> str:
    """Stable sha256 over a list of per-stream hashes for proof records."""
    return _sha256("|".join(hashes).encode())


def _trim_audio_proof(source: _ApprovedAudio, output_path: str) -> PreservationProof:
    """Prove the rendered output is a real bounded prefix of the approved audio.

    Under ``trim_audio`` the whole-stream hash cannot match, because the output is
    intentionally shorter. So the proof decodes the first ``bound_seconds`` of every
    audio stream in the output to canonical PCM and requires it to equal the same
    prefix of the approved audio, which was read before the render. Topology fields
    (codec, sample rate, channels) and the layout FFmpeg gives the stream are gated
    independently, so a stream swap that preserves samples but mutates the layout
    cannot slip through.
    """
    if not source.prefix_hashes:
        raise ProcessingError("approved audio trim prefix", 0, "", reason="prefix not read before the render")
    output_identity = _audio_evidence(output_path)["identity"]
    _require_matching_audio_topology(source.evidence["identity"], output_identity)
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


def _render_from_descriptors(
    sources: tuple[VerifiedSource, VerifiedSource],
    rendered: Path,
    originals: tuple[str, str],
    duration_policy: str | None,
    project: Project | None,
    authorization_decision_ids: tuple[str, ...],
) -> PreservationProof:
    video, audio = sources
    pass_fds = video.pass_fds + audio.pass_fds
    video_duration = _get_video_duration(video.path, pass_fds=pass_fds)
    audio_duration = _get_video_duration(audio.path, pass_fds=pass_fds)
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
        audio.path, duration_policy, video_duration, workspace=rendered.parent, pass_fds=pass_fds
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
        try:
            # The workspace leaves last: on Windows a held copy cannot be removed while its handle is open.
            with (
                tempfile.TemporaryDirectory(dir=Path(output_path).parent, prefix=".body-swap.") as workspace,
                ExitStack() as source_stack,
            ):
                root = Path(workspace)
                video = copy_verified_snapshot(video_source, root / f"video{Path(video_source).suffix}", identities[0])
                source_stack.callback(video.close)
                audio = copy_verified_snapshot(audio_source, root / f"audio{Path(audio_source).suffix}", identities[1])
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
        except OSError:
            raise ProcessingError("body-swap guarded transaction", 0, "", reason="private transaction failed") from None
    return proof


def _discard_output(output_path: str) -> None:
    """Remove the file a failed or refused direct render left at the output path."""
    with suppress(OSError):
        os.remove(output_path)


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
    _assert_bound_identities(
        (video_source, audio_source),
        verified_source_identities,
    )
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
        # Read the approved audio before the render, so the proof speaks about the bytes that were
        # rendered. The workspace holds the lossless remux the proof reads for a raw ADTS mix.
        with tempfile.TemporaryDirectory(dir=Path(output_path).parent, prefix=".body-swap.") as workspace:
            approved = _approved_audio(audio_source, duration_policy, video_duration, workspace=Path(workspace))
        render_args = _render_args(
            video_source,
            audio_source,
            output_path,
            duration_policy,
            video_duration,
            audio_duration,
        )
        try:
            _run_ffmpeg(render_args)
            if duration_policy == "trim_audio":
                proof = _trim_audio_proof(approved, output_path)
            else:
                proof = _proof(approved, output_path, preservation_required=True)
        except BaseException:
            # The output path was free before the render, so what is there now is this call's:
            # unfinished, or refused by the proof.
            _discard_output(output_path)
            raise
    return {
        "output_path": output_path,
        "duration_policy": duration_policy or "reject_mismatch",
        "preservation_proofs": [proof.model_dump(mode="json")],
    }
