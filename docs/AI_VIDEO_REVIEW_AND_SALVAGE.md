# AI-video review and salvage operating guide

This guide covers the current governed Wave 3 workflow. These operations create evidence and
derivatives; they do not publish media or replace human creative review.

## Safe operating sequence

1. **Ingest the exact source bytes.** `video_ingest` copies the original into the private
   content-addressed project store and returns the authoritative `asset_id`.
2. **Inspect before deciding.** Run `video_preflight` and `video_inspect_temporal`. Review the
   audible/muted previews, motion strip, late frames, declared-region crops, integrity findings,
   and optional-provider availability. The `motion_coherence` artifact preserves chronological
   low-resolution difference evidence and reports coverage/gaps/budget; its findings are
   advisory candidates and do not establish semantic motion quality or human acceptance.
   See [quality evidence](QUALITY_EVIDENCE.md#whole-film-temporal-motion-evidence).
3. **Create the acceptance contract.** Record objective requirements and the exact required human
   evidence. Do not manufacture acceptance evidence from analyzer output.
4. **Record the human decision.** The decision must be active, target the exact artifact, name the
   reviewer role, and bind the required evidence artifact.
5. **Persist a verdict.** `video_verdict` accepts analysis dispositions, but an approved
   disposition fails closed unless the exact active human evidence satisfies the acceptance spec.
6. **Declare protected elements.** Protect approved source assets, audio streams, clip ranges,
   subtitles, graphics, timing maps, mixes, and render parameters before mutation.
7. **Choose one bounded derivative.** Use `video_body_swap` to replace picture while preserving
   approved audio, or `video_salvage` for an allowlisted salvage recipe. There is no force or
   bypass flag.
8. **Inspect the derivative as new work.** Every salvage derivative has lineage and starts in a
   fresh non-approved review slot. Re-run preflight, temporal inspection, and human review.

## Body swap policies

- The default policy rejects a duration mismatch.
- `pad_video` may extend replacement picture while preserving approved audio.
- `trim_video` may shorten replacement picture while preserving approved audio.
- `trim_audio` is explicitly audio-changing and must never claim exact audio identity.

Exact-preservation policies prove complete encoded audio-stream identity and stream topology after
render. Inputs and outputs may not alias the same file, including hard links.

The approved audio may be a standalone audio file: WAV, MP3, FLAC, OGG, Opus, M4A or a raw ADTS
AAC file. The proof compares the audio itself: each stream's codec, sample format, sample rate,
channels, bit depth and codec private data, the channel layout FFmpeg gives it, and the hash of its
encoded bytes. It does not compare what the output container decides, such as the codec tag or the
time base, so the same audio passes in another container that carries its packets and its private
data unchanged and gives the stream the same channel layout, or none. The approved audio is read
before the render, and a render the proof refuses leaves no file at the output path.

A raw ADTS mix passes through a lossless canonical remux. FFmpeg's ADTS demuxer hands out every
frame with its seven-byte header on, and every container strips that header again when it stores
the stream, so the headered file never hashes like its own faithful copies. For an ADTS mix the
proof therefore compares the output with the approved bytes in the stored form: the same packets
after a `-c copy` remux, with the AudioSpecificConfig the headers state. Projects persist the
audio fingerprint of the headered file itself; that identity still names the container.

When a codec fixes the channel order in its own bitstream, its layout is read from the channel
count alone, because no container label can change what a decoder produces: a 5.1 FLAC and its
MP4 copy, which labels it `5.1(side)`, decode to byte-identical six-channel PCM. FLAC is the one
such codec today. A label still gates any codec that does not fix the order: a PCM mix stating
`5.1(side)` copied into MKV, which states no layout and is heard as 5.1, is refused.

An unstated layout is not a wildcard. When FFmpeg must name the layout of a stream whose container
states none, it takes the first layout it knows with that many channels: mono, stereo, 2.1, 4.0, 5.0,
5.1, 6.1 or 7.1 for one to eight channels. A 3.0 mix copied into MKV, which cannot state a PCM
stream's layout, comes back from a decoder labelled 2.1. The proof cannot vouch for the layout, so
the render is refused. The same mix into MP4 or MOV passes.

Three limits remain. FFmpeg 9.1 does not write FLAC or Opus into MOV, so those renders fail before
the proof runs. A container can add to a stream's private data, and then the copy does not pass
either: E-AC-3 into MP4 or MOV, and MP3 into AVI, measured on FFmpeg 9.1. And the proof does not
compare decoded samples or their timing: a container may keep what the codec's own padding decodes
to, before or after the sound. For MP3 into MKV that was 25 ms on FFmpeg 9.1; it is an example, not
a bound.

## Salvage recipes

Recipes are allowlisted and policy-bound. They operate on verified stored snapshots, never on an
ambient path supplied after authorization. Each result records source lineage, transformation,
output hash, preservation evidence, and the new review state.

Use the smallest recipe that addresses the evidenced defect. A crop or still-frame repair must not
be generalized into approval for unrelated timing, audio, subtitle, graphic, or mix changes.

## Failure means stop

Stop when an asset is missing or ambiguous, a stored source no longer matches its identity, a
protected dependency would change, human evidence is absent/stale, a preservation proof cannot be
computed, or an output fails post-render validation. Do not work around these failures with raw
FFmpeg and then label the result governed.

## Surface parity

The MCP tools, Python client, and flat CLI commands call the same adapters. See
[MCP tools](TOOLS.md), [Python client](PYTHON_CLIENT.md), and [CLI reference](CLI_REFERENCE.md).
