"""Audio evidence, private-data hashing, and topology preservation for body swaps."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .errors import ProcessingError
from .ffmpeg_helpers import (
    _parse_stream_hashes,
    _run_command,
    _run_ffmpeg,
    _run_ffprobe_json,
    _sanitize_ffmpeg_number,
    _validate_input_path,
)
from .limits import DEFAULT_FFMPEG_TIMEOUT, FFPROBE_TIMEOUT
from .rescue.verifier import _av_end_delta, _packets, _stream_counts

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


def _fingerprint(payload: Any) -> str:
    return _sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())


def _evidence_fingerprint(hashes: list[str]) -> str:
    """Stable sha256 over a list of per-stream hashes for proof records."""
    return _sha256("|".join(hashes).encode())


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
    cmd = ["ffmpeg", "-v", "error", "-i", path, "-map", "0:a", "-t", bound]
    cmd += ["-c:a", "pcm_s16le", "-f", "streamhash", "-hash", "sha256", "-"]
    result = _run_command(cmd, timeout=DEFAULT_FFMPEG_TIMEOUT, pass_fds=pass_fds)
    hashes = _parse_stream_hashes(result.stdout)
    if len(hashes) != expected_streams:
        raise ProcessingError("ffmpeg bounded audio PCM hash", 0, "", reason="incomplete stream hashes")
    return hashes


def _supplemental_evidence(raw: dict[str, Any], packets: list[dict[str, Any]]) -> dict[str, Any]:
    audio_indices = {
        int(stream.get("index", -1)): position
        for position, stream in enumerate(raw.get("streams", []))
        if stream.get("codec_type") == "audio"
    }
    audio_packets = [
        {
            "stream": audio_indices[int(packet.get("stream_index", -1))],
            **{field: packet.get(field) for field in ("pts_time", "dts_time", "duration_time")},
        }
        for packet in packets
        if int(packet.get("stream_index", -1)) in audio_indices
    ]
    return {
        "bounded_audio_packets": audio_packets,
        "stream_counts": _stream_counts(raw),
        "av_end_delta": _av_end_delta(raw, packets),
    }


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
    error_fn: Any,
) -> None:
    """Reject stream-count or per-stream topology drift under trim_audio."""
    source_count = source_identity.get("audio_stream_count")
    output_count = output_identity.get("audio_stream_count")
    if source_count != output_count:
        raise error_fn("audio stream count changed under trim_audio", "protected_element_change")
    source_streams = source_identity.get("streams", [])
    output_streams = output_identity.get("streams", [])
    if len(source_streams) != len(output_streams):
        raise error_fn("audio stream metadata changed under trim_audio", "protected_element_change")
    for source_stream, output_stream in zip(source_streams, output_streams, strict=True):
        topology_changed = any(source_stream.get(field) != output_stream.get(field) for field in _AUDIO_TOPOLOGY_FIELDS)
        if topology_changed or _assumed_layout(source_stream) != _assumed_layout(output_stream):
            raise error_fn("audio stream topology changed under trim_audio", "protected_element_change")
