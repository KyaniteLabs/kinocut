"""Focused public-surface tests for the local Revideo bridge."""

from __future__ import annotations

import json
import subprocess
import sys
from argparse import Namespace
from pathlib import Path

import pytest

from kinocut.errors import ValidationError
from kinocut.revideo_models import RevideoRenderResult

ROOT = Path(__file__).resolve().parents[1]
_NAMES = {"revideo_materialize", "revideo_install", "revideo_render", "revideo_render_job"}

_FACADE_OWNERS = {
    "server_tools_rescue": ("video_rescue_inspect", "video_rescue_plan", "video_rescue_render"),
    "server_tools_postrescue": (
        "video_composition_plan",
        "video_creative_autopilot_plan",
        "video_remote_egress_plan",
        "video_restoration_plan",
        "video_semantic_query",
        "video_semantic_timeline",
        "video_timeline_edit_plan",
        "video_visual_transform_plan",
    ),
    "server_tools_release": (
        "video_benchmark_run",
        "video_capabilities",
        "video_cost_ledger",
        "video_learning_report",
        "video_publish_gate",
        "video_recipe_capture",
        "video_review_decision",
        "video_review_package",
    ),
    "server_tools_revideo": ("revideo_install", "revideo_materialize", "revideo_render", "revideo_render_job"),
}


def _receipt() -> RevideoRenderResult:
    return RevideoRenderResult(
        project_dir="/work/bridge",
        output_path="/work/video.mp4",
        output_sha256="a" * 64,
        job_sha256="b" * 64,
        width=640,
        height=360,
        fps=10.0,
        frames=10,
        duration_seconds=1.0,
        render_seconds=2.5,
    )


def test_cli_rejects_non_object_before_engine(monkeypatch) -> None:
    from kinocut import revideo_engine
    from kinocut.cli.handlers_revideo import handle_revideo_commands

    monkeypatch.setattr(revideo_engine, "render_job", lambda *_a, **_k: pytest.fail("engine invoked"))
    args = Namespace(
        command="revideo-render-job",
        output_path="out.mp4",
        job_json="[]",
        work_dir=None,
        scene_source=None,
        install_timeout=1,
        render_timeout=1,
    )
    with pytest.raises(ValidationError, match="JSON object"):
        handle_revideo_commands(args, use_json=False)


@pytest.mark.parametrize("value", ["{", '"' + ("x" * 1_048_577) + '"'])
def test_cli_rejects_malformed_or_oversized_job_json(value, capsys) -> None:
    from kinocut.cli.handlers_revideo import _job

    with pytest.raises(SystemExit):
        _job(value, True)
    payload = json.loads(capsys.readouterr().out)
    assert payload["success"] is False
    assert payload["error"]["code"] == "invalid_json"


@pytest.mark.parametrize(
    "code",
    ["import kinocut", "import kinocut.server"],
)
def test_revideo_engine_stays_lazy_during_discovery(code: str) -> None:
    script = f"{code}; import sys; print('kinocut.revideo_engine' in sys.modules)"
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert result.stdout.strip() == "False"
