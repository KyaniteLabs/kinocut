"""Cross-surface contract tests for the dedicated rescue pipeline."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from mcp_video.rescue._errors import RESCUE_VERIFICATION_FAILED, rescue_error


ROOT = Path(__file__).resolve().parents[1]


def test_mcp_render_returns_structured_rescue_failure(monkeypatch):
    from mcp_video import server_tools_rescue

    def fail(*args, **kwargs):
        raise rescue_error("verification failed", RESCUE_VERIFICATION_FAILED)

    monkeypatch.setattr(server_tools_rescue, "render_rescue", fail)

    result = server_tools_rescue.video_rescue_render("plan.json")

    assert result["success"] is False
    assert result["error"]["code"] == "rescue_verification_failed"


def test_cli_verification_failure_exits_nonzero(monkeypatch, capsys):
    from mcp_video.__main__ import main

    def fail(*args, **kwargs):
        raise rescue_error("verification failed", RESCUE_VERIFICATION_FAILED)

    monkeypatch.setattr("mcp_video.rescue.render_rescue", fail)
    monkeypatch.setattr(
        sys,
        "argv",
        ["mcp-video", "--format", "json", "rescue-render", "--plan", "plan.json"],
    )

    with pytest.raises(SystemExit) as caught:
        main()

    assert caught.value.code == 1
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "rescue_verification_failed"


def test_cli_inspect_text_shows_integrity_privacy_and_resume(monkeypatch, capsys):
    from mcp_video.__main__ import main

    monkeypatch.setattr(
        "mcp_video.rescue.inspect_rescue",
        lambda *args, **kwargs: {
            "status": "completed",
            "integrity": {"all_matching": True},
            "verification": [{"passed": False, "name": "duration"}],
            "privacy": {"local_only": True},
            "resume": {"resumable": False},
            "cleanup": {"intermediates_retained": False},
        },
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["mcp-video", "rescue-inspect", "--receipt", "receipt.json"],
    )

    main()

    output = capsys.readouterr().out
    assert "Integrity" in output
    assert "Verification failures" in output
    assert "Local only" in output
    assert "Resumable" in output
