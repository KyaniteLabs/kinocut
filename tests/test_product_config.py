from __future__ import annotations

import pytest
from pydantic import ValidationError

from kinocut.product.config import (
    IntakeConfig,
    RenderConfig,
    ShortsConfig,
    config_from_mapping,
    externalise_platform,
    normalise_platform,
)


@pytest.mark.parametrize(
    ("raw", "internal", "external"),
    [("youtube-shorts", "youtube_shorts", "youtube-shorts"), ("instagram-reel", "instagram_reels", "instagram-reel")],
)
def test_platform_round_trip(raw: str, internal: str, external: str) -> None:
    assert normalise_platform(raw) == internal
    assert externalise_platform(internal) == external


@pytest.mark.parametrize("value", ["tiktok", "youtube_short"])
def test_normalise_platform_rejects_unknown(value: str) -> None:
    with pytest.raises(ValueError, match="unknown platform"):
        normalise_platform(value)
    with pytest.raises(ValueError, match="unknown platform"):
        externalise_platform(value)


def test_shorts_config_defaults_normalisation_and_unknown_rejection() -> None:
    cfg = ShortsConfig()
    assert cfg.platforms == ("youtube_shorts", "instagram_reels")
    assert cfg.intake.resolution_policy == "warn"
    assert cfg.render.audio.fade_seconds == 0.05
    normalised = ShortsConfig(platforms=("youtube-shorts", "youtube_shorts", "instagram-reel"))
    assert normalised.platforms == ("youtube_shorts", "instagram_reels")
    with pytest.raises(ValidationError, match="unknown platform"):
        ShortsConfig(platforms=("tiktok",))
    with pytest.raises(ValidationError, match="at least one platform"):
        ShortsConfig(platforms=())
    for unsafe in ("/tmp/output", "../output", "safe/../../output", "bad\x00path"):
        with pytest.raises(ValidationError, match="project-relative"):
            ShortsConfig(output_dir=unsafe)


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"min_clip_seconds": 0}, "greater than 0"),
        ({"min_clip_seconds": 30, "max_clip_seconds": 30}, "strictly greater"),
    ],
)
def test_window_validation(kwargs: dict[str, float], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        ShortsConfig(**kwargs)
    with pytest.raises(ValidationError, match=match):
        IntakeConfig(**{k.replace("clip", "duration"): v for k, v in kwargs.items()})


def test_config_from_mapping_none_nested_and_unknown_keys() -> None:
    assert config_from_mapping(None) == ShortsConfig()
    existing = ShortsConfig(platforms=("instagram-reel",))
    assert config_from_mapping(existing) is existing
    cfg = config_from_mapping(
        {
            "platforms": ["youtube-shorts"],
            "intake": {"resolution_policy": "reject"},
            "render": {"burned_captions": True, "audio": {"lufs": -12.0}},
        }
    )
    assert cfg.platforms == ("youtube_shorts",)
    assert cfg.intake.resolution_policy == "reject"
    assert cfg.render.audio.lufs == -12.0
    with pytest.raises(ValidationError):
        config_from_mapping({"platforms": ["youtube-shorts"], "rogue_field": True})
    with pytest.raises(ValidationError):
        RenderConfig.model_validate({"subject_reframe": True})
