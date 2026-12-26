"""Python client tests for Client.workflow_validate."""

from __future__ import annotations

import json
from pathlib import Path


from mcp_video.client import Client


def _valid_spec() -> dict:
    return {
        "schema_version": 1,
        "name": "client-smoke",
        "sources": {"hero": {"path": "input/hero.mp4"}},
        "steps": [
            {
                "id": "trim-hero",
                "op": "trim",
                "inputs": {"src": "@sources.hero"},
                "params": {"start": 0, "duration": 3},
                "output": "@outputs.master",
            }
        ],
        "outputs": {"master": {"path": "output/final.mp4"}},
    }


def _write(tmp_path: Path, spec: dict) -> str:
    path = Path(tmp_path) / "job.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    return str(path)


def test_client_workflow_validate_path_returns_verdict(tmp_path):
    verdict = Client().workflow_validate(_write(tmp_path, _valid_spec()))

    assert verdict["valid"] is True
    assert verdict["name"] == "client-smoke"
