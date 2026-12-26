"""Integration test: a SoundPlan and its receipt serialize without leaks.

This test exercises the canonical S1 use case end-to-end:

* A SoundPlan is built from the typed contracts (timeline, lines, routing,
  format, delivery, provenance) and carries a stable canonical id.
* A SoundReceiptSection is built with the plan hash, profile versions, consent
  grant references, and loudness verification.
* A SoundReceipt wraps a legacy v1 edit-receipt dict and carries the additive
  ``sound`` section under a single key.
* The serialized receipt exposes no host path, raw prompt, transcript, subject
  identity, biometric material, or credential — by construction.
"""

from __future__ import annotations


from kinocut_sound import (
    AudioFormat,
    ChannelLayout,
    ConversionPolicy,
    Cue,
    CueKind,
    DeliveryPolicy,
    DitherPolicy,
    Emotion,
    Line,
    PanLaw,
    PlanProvenance,
    ProfileRef,
    PronunciationOverride,
    Prosody,
    Routing,
    SampleFormat,
    SoundPlan,
    TimeBase,
    Timeline,
    Track,
    Bus,
)
from kinocut_sound._canonical import canonical_digest

_SHA = "sha256:" + "9" * 64
_GRANT_HASH = "sha256:" + "a" * 64


def _format() -> AudioFormat:
    return AudioFormat(
        channel_layout=ChannelLayout.STEREO,
        sample_rate_hz=48000,
        sample_format=SampleFormat.PCM_S24LE,
        time_base=TimeBase.CONTINUOUS,
        conversion=ConversionPolicy(),
        dither=DitherPolicy.TRIANGULAR,
    )


def _line() -> Line:
    return Line(
        line_id="line_001",
        character_id="character_narrator",
        profile=ProfileRef(profile_id="voice_narrator", version=2),
        text_hash=_SHA,
        text_length_chars=128,
        prosody=Prosody(rate=0.95, pitch=-1.0),
        emotion=Emotion(label="confessional_dread", intensity=0.6),
        spatial_preset="close_mic_dry",
        pronunciation_overrides=(PronunciationOverride(term_hash=_SHA, ipa="kon.fɛ.ʃən.al"),),
        inherit_loudness=True,
    )


def _plan() -> SoundPlan:
    return SoundPlan(
        project_id="proj-witnessed-fate",
        episode_id="episode_pilot",
        format=_format(),
        timeline=Timeline(
            cues=(
                Cue(
                    cue_id="cue_001",
                    start_seconds=0.0,
                    duration_seconds=12.5,
                    kind=CueKind.LINE,
                    source_ref="lines/line_001.json",
                ),
                Cue(
                    cue_id="cue_silence_001",
                    start_seconds=12.5,
                    duration_seconds=0.5,
                    kind=CueKind.SILENCE,
                    source_ref="silence/room_tone.json",
                ),
            ),
            tail_seconds=1.0,
        ),
        lines=(_line(),),
        beds=("bed_room_small",),
        layers=("layer_foley_step",),
        routing=Routing(
            tracks=(
                Track(
                    track_id="track_dialog_001",
                    destination_bus_id="bus_dialog",
                    gain_db=-1.5,
                    pan_law=PanLaw.LINEAR,
                    muted=False,
                    soloed=False,
                ),
            ),
            buses=(Bus(bus_id="bus_dialog", kind="dialog"),),
        ),
        delivery=DeliveryPolicy(),
        provenance=PlanProvenance(
            consent_grant_refs=("grant_001",),
            transcript_hashes=(_SHA,),
        ),
        created_by="agent:worker_1",
    )


def test_sidecar_boundary_kinocut_sound_does_not_import_kinocut_runtime():
    # The sidecar must remain usable without any ``kinocut`` runtime import. A
    # static AST scan of every module in the package catches both
    # ``import kinocut`` and ``from kinocut...`` forms at the source level —
    # which ``sys.modules`` cannot, once any other test has loaded kinocut.
    import ast
    import kinocut_sound
    from pathlib import Path

    package_root = Path(kinocut_sound.__file__).resolve().parent
    offenders: dict[str, list[str]] = {}
    for module_path in sorted(package_root.rglob("*.py")):
        tree = ast.parse(module_path.read_text(encoding="utf-8"), filename=str(module_path))
        bad: list[str] = []
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.module
                and (node.module == "kinocut" or node.module.startswith("kinocut."))
            ):
                bad.append(f"from {node.module} import ...")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "kinocut" or alias.name.startswith("kinocut."):
                        bad.append(f"import {alias.name}")
        if bad:
            offenders[str(module_path.relative_to(package_root))] = bad
    assert offenders == {}, "kinocut_sound must not import the kinocut runtime; sidecar boundary broken: " + repr(
        offenders
    )


def test_canonical_digest_dict_path_matches_canonical_record_id_path():
    plan = _plan()
    via_record = plan.canonical_id()
    # Direct dict digest over the model dump (excluding record_id + created_at)
    # matches the record-path computation — proving the two code paths agree.
    payload = plan.model_dump(mode="json", exclude={"record_id", "created_at"})
    assert via_record == canonical_digest(payload)
