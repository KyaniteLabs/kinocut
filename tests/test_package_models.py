from __future__ import annotations


import pytest
from pydantic import ValidationError

from kinocut.errors import MCPVideoError
from kinocut.product import (
    PackageAsset,
    PackageLineage,
    ShortsPackageManifest,
    ThumbnailSpec,
    canonical_manifest_bytes,
    manifest_artifact_digest,
    parse_package_manifest,
)
from kinocut.product.captions import CaptionArtifact, build_caption_artifact
from kinocut.product.models import CandidateMoment, canonical_dedup_key


def _candidate(**overrides) -> CandidateMoment:
    base = {
        "candidate_id": "cand_pkg_01",
        "start": 10.0,
        "end": 20.0,
        "transcript_excerpt": "Hello world this is a test of the package",
        "suggested_title": "A test clip",
        "suggested_hook": "Watch this short",
        "rationale": "ends on a complete thought",
        "confidence": 0.85,
        "sensitivity": "none",
    }
    base.update(overrides)
    base["dedup_key"] = canonical_dedup_key(
        start=base["start"],
        end=base["end"],
        excerpt=base["transcript_excerpt"],
        sensitivity=base["sensitivity"],
    )
    return CandidateMoment.model_validate(base)


def _caption_artifact() -> CaptionArtifact:
    return build_caption_artifact(
        [
            {"word": "Hello", "start": 0.0, "end": 0.4, "probability": 0.9},
            {"word": "world", "start": 0.45, "end": 0.9, "probability": 0.95},
            {"word": "this", "start": 1.0, "end": 1.3, "probability": 0.95},
            {"word": "is", "start": 1.35, "end": 1.55, "probability": 0.95},
            {"word": "a", "start": 1.6, "end": 1.75, "probability": 0.95},
            {"word": "test", "start": 1.8, "end": 2.2, "probability": 0.95},
        ]
    )


def _manifest_inputs(**overrides) -> dict:
    inputs = {
        "package_id": "pkg_test",
        "package_root": "/tmp/pkg_test",
        "candidate": _candidate().model_dump(mode="json"),
        "caption_artifact": _caption_artifact().model_dump(mode="json"),
        "thumbnail": ThumbnailSpec(image_path="/tmp/t.jpg", timestamp=12.5).model_dump(mode="json"),
        "lineage": PackageLineage(candidate_id="cand_pkg_01").model_dump(mode="json"),
        "assets": (PackageAsset(role="vertical_video", relative_path="v.mp4", bytes=10).model_dump(mode="json"),),
        "review_warnings": (),
    }
    inputs.update(overrides)
    return inputs


def _manifest(**overrides) -> ShortsPackageManifest:
    return ShortsPackageManifest.model_validate(_manifest_inputs(**overrides))


@pytest.mark.parametrize(
    "path",
    ("../escape.mp4", "/etc/passwd", "bad\nname"),
)
def test_pkg_asset_rejects_paths_that_escape_or_corrupt_package(path):
    with pytest.raises(ValidationError):
        PackageAsset(role="vertical_video", relative_path=path)


@pytest.mark.parametrize("version", (True, "1"))
def test_pkg_manifest_rejects_coerced_schema_version(version):
    with pytest.raises(ValidationError):
        _manifest(schema_version=version)


def test_pkg_roundtrip_parse_bytes_payload_matches_structural_copy():
    assert parse_package_manifest(canonical_manifest_bytes(_manifest())) == _manifest()


def test_pkg_digest_is_stable_and_16_hex():
    d = manifest_artifact_digest(_manifest())
    assert d == manifest_artifact_digest(_manifest()) and len(d) == 16 and int(d, 16) >= 0


def test_pkg_digest_changes_when_semantic_content_changes():
    assert manifest_artifact_digest(_manifest(review_warnings=("alpha",))) != manifest_artifact_digest(
        _manifest(review_warnings=("beta",))
    )


def test_pkg_parse_rejects_invalid_json():
    with pytest.raises(MCPVideoError) as exc:
        parse_package_manifest("{this is not json")
    assert exc.value.code == "invalid_manifest_json"


def test_pkg_parse_rejects_invalid_utf8():
    with pytest.raises(MCPVideoError) as exc:
        parse_package_manifest(b"\xff\xfe\xfd")
    assert exc.value.code == "invalid_manifest_encoding"
