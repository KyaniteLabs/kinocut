"""S11 QA and metadata leaf tests."""

from __future__ import annotations
import pytest
from kinocut_sound.delivery import DeliveryPolicy
from kinocut_sound.mix._wav import synthesize_tone
from kinocut_sound.qa import (
    EpisodeQaSummary,
    QaError,
    measure_loudness,
    detect_artifacts,
    rollup_season,
)


def test_loudness_report_fields():
    from kinocut_sound.qa.loudness import evaluate_loudness

    wav = synthesize_tone(duration_seconds=3, amplitude=0.2, seed=1)
    report = evaluate_loudness(measure_loudness(wav), DeliveryPolicy())
    assert report.within_tolerance is False
    assert report.integrated_lufs < 0
    assert report.true_peak_dbtp < 0


def test_artifact_clean_tone_ok():
    wav = synthesize_tone(duration_seconds=0.3, amplitude=0.2, seed=2)
    rep = detect_artifacts(wav)
    assert rep.ok is True
    assert rep.click_count == 0


def test_artifact_detects_injected_click():
    from kinocut_sound.mix._wav import parse_wav, pcm_to_wav
    from array import array

    wav = synthesize_tone(duration_seconds=0.2, amplitude=0.1, seed=3)
    samples, rate = parse_wav(wav)
    samples = array("h", samples)
    samples[50] = 32000
    samples[51] = -32000
    bad = pcm_to_wav(samples, sample_rate_hz=rate)
    with pytest.raises(QaError) as exc:
        detect_artifacts(bad, jump_threshold=10000)
    assert exc.value.code == "qa_artifact_detected"


def test_season_rollup():
    report = rollup_season(
        (
            EpisodeQaSummary(episode_id="ep1", loudness_ok=True, artifacts_ok=True),
            EpisodeQaSummary(episode_id="ep2", loudness_ok=False, artifacts_ok=True),
        )
    )
    assert report.episode_count == 2
    assert report.pass_count == 1
    assert report.fail_count == 1
