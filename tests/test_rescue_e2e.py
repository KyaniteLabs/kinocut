"""Release-level end-to-end tests for the dedicated rescue pipeline."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from mcp_video.errors import MCPVideoError
from mcp_video.rescue import inspect_rescue, plan_rescue, render_rescue
from tests.rescue_fixtures import (
    make_corrupt_fixture,
    make_long_unicode_fixture,
    make_rescue_fixture,
    make_unsupported_codec_fixture,
)

pytestmark = pytest.mark.usefixtures("overwrite_consent")


def _sha256(path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _optional_max_rss() -> int | None:
    """Return platform RSS telemetry when the stdlib resource module exists."""
    try:
        import resource
    except ModuleNotFoundError:
        return None
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss


def _stream_contract(path: Path) -> dict:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    payload = json.loads(result.stdout)
    return {
        "types": [stream.get("codec_type") for stream in payload.get("streams", [])],
        "codecs": [stream.get("codec_name") for stream in payload.get("streams", [])],
        "format": payload.get("format", {}).get("format_name"),
        "duration": float(payload.get("format", {}).get("duration", 0)),
    }


def _render_public(source: Path, output: Path, *, approvals=None):
    plan_path = output / "plan.json"
    plan = plan_rescue(str(source), str(output), str(plan_path))
    receipt = render_rescue(str(plan_path), approved_repair_ids=approvals)
    return plan, receipt, output / receipt["package"]["path"]


@pytest.mark.slow
def test_fix_this_clip_end_to_end(tmp_path):
    source = make_rescue_fixture(
        tmp_path,
        rotation=90,
        brightness=-0.18,
        volume_db=-18,
        noise=True,
    )
    source_hash = _sha256(source)
    output = tmp_path / "diagnosis"
    plan_path = output / "plan.json"

    plan = plan_rescue(str(source), str(output), str(plan_path))
    receipt = render_rescue(str(plan_path))
    package = output / receipt["package"]["path"]
    inspection = inspect_rescue(str(package / "rescue-receipt.json"))

    assert _sha256(source) == source_hash
    assert plan["status"] == "planned"
    assert receipt["status"] == "completed"
    assert {"master", "sharing_copy"} <= {
        artifact["kind"] for artifact in receipt["package"]["artifacts"] if artifact["status"] == "available"
    }
    assert inspection["integrity"]["all_matching"] is True
    assert all(check["passed"] for check in receipt["verification"] if check["gating"])


@pytest.mark.slow
@pytest.mark.parametrize("container", ["mov", "webm"])
def test_container_inputs_produce_verified_universal_package(tmp_path, container):
    source = make_rescue_fixture(tmp_path, container=container)

    _, receipt, package = _render_public(source, tmp_path / f"out-{container}", approvals=[])

    artifacts = {item["kind"]: item for item in receipt["package"]["artifacts"]}
    sharing = _stream_contract(package / artifacts["sharing_copy"]["path"])
    assert receipt["status"] == "completed"
    assert "h264" in sharing["codecs"]
    assert "mp4" in sharing["format"]


@pytest.mark.slow
def test_unicode_long_name_remains_confined_and_inspectable(tmp_path):
    source = make_long_unicode_fixture(tmp_path)
    source_hash = _sha256(source)

    _, _, package = _render_public(source, tmp_path / "unicode-output", approvals=[])
    inspection = inspect_rescue(str(package / "rescue-receipt.json"))

    assert _sha256(source) == source_hash
    assert inspection["integrity"]["all_matching"] is True
    assert package.parent == tmp_path / "unicode-output"


@pytest.mark.slow
@pytest.mark.parametrize(
    "defects",
    [{"vfr": True}, {"noise": True}],
)
def test_timeline_and_quality_defects_never_escape_policy(tmp_path, defects):
    source = make_rescue_fixture(tmp_path, **defects)
    source_hash = _sha256(source)

    plan, receipt, _ = _render_public(source, tmp_path / "policy-output", approvals=[])

    safe_types = {repair["type"] for repair in plan["safe_repairs"]}
    assert not safe_types.intersection(
        {"stabilization", "reframe", "timeline_edit", "synthetic_content", "cloud_processing"}
    )
    assert receipt["applied_repair_ids"] == []
    assert receipt["status"] == "completed"
    assert _sha256(source) == source_hash


@pytest.mark.parametrize("builder", [make_corrupt_fixture, make_unsupported_codec_fixture])
def test_invalid_media_fails_closed_without_promoted_package(tmp_path, builder):
    source = builder(tmp_path)
    output = tmp_path / "invalid-output"

    with pytest.raises(MCPVideoError) as caught:
        plan_rescue(str(source), str(output), str(output / "plan.json"))

    assert caught.value.code == "invalid_rescue_input"
    assert not output.exists() or not list(output.glob("*-rescue-*"))
