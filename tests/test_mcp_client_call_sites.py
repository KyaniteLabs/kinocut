"""Every place Kinocut talks to its own server as a client, run against the installed SDK.

mcp 2.x renamed the result and listing models (``is_error``, ``structured_content``, ``input_schema``,
``server_info``) and takes a session's timeout in seconds. None of that is exercised by the tests of
the server itself, and four client call-sites kept the 1.x names through the port. Each test here
runs the real server, or a real model of the installed SDK, through one call-site.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVER = [sys.executable, "-m", "kinocut", "--mcp"]


def _load(path: Path):
    name = "_kinocut_call_site_" + path.stem.replace("-", "_")
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses look their defining module up by name while the module body runs.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


needs_media = pytest.mark.skipif(not _has_ffmpeg(), reason="FFmpeg is not installed")


@needs_media
def test_the_smoke_workflows_own_python_calls_the_real_server(tmp_path, sample_video):
    """The step CI runs is Python inside YAML; here it runs unchanged, against this SDK and this tree."""
    workflow = (ROOT / ".github" / "workflows" / "integration-smoke.yml").read_text()
    match = re.search(r"Smoke MCP stdio path\n.*?\.venv/bin/python - <<'PY'\n(.*?)\n *PY\n", workflow, re.DOTALL)
    assert match, "the MCP smoke step's Python block was not found"
    shutil.copyfile(sample_video, tmp_path / "sample.mp4")
    script = tmp_path / "smoke.py"
    script.write_text(textwrap.dedent(match.group(1)) + "\n")

    completed = subprocess.run([sys.executable, str(script)], cwd=tmp_path, capture_output=True, text=True, timeout=120)

    assert completed.returncode == 0, completed.stderr[-1500:]


@needs_media
def test_the_surface_baseline_script_captures_the_default_surface(tmp_path):
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "mcp_surface_baseline.py"),
            "--mode",
            "default",
            "--out",
            "capture.json",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=300,
        env={**os.environ, "KINOCUT_DATA_DIR": str(tmp_path / "data")},
    )

    assert completed.returncode == 0, completed.stderr[-1500:]
    surface = json.loads((tmp_path / "capture.json").read_text())
    assert surface["server_info"]["name"] == "kinocut"
    assert surface["tool_count"] == len(surface["tools"]) > 0
    assert {"video_info", "list_operations"} <= {tool["name"] for tool in surface["tools"]}


def test_the_staged_artifact_script_reads_a_result_from_this_sdk():
    from mcp.types import CallToolResult, TextContent

    script = _load(ROOT / ".github" / "scripts" / "mcpb-ci.py")
    structured = CallToolResult(
        content=[TextContent(type="text", text='{"ok": true}')], structured_content={"ok": True}
    )
    text_only = CallToolResult(content=[TextContent(type="text", text='{"ok": false}')])

    assert script._payload(structured) == {"ok": True}
    assert script._payload(text_only) == {"ok": False}
    with pytest.raises(RuntimeError, match="empty_tool_response"):
        script._payload(CallToolResult(content=[]))


def test_the_benchmark_script_reads_a_listing_and_a_result_from_this_sdk():
    from mcp.types import CallToolResult, TextContent, Tool

    script = _load(ROOT / "scripts" / "task_benchmark.py")
    listing = SimpleNamespace(tools=[Tool(name="video_info", input_schema={"type": "object"})])

    assert script.tool_specs(listing) == [{"name": "video_info", "description": "", "schema": {"type": "object"}}]
    failed = CallToolResult(content=[TextContent(type="text", text="{'success': False}")], is_error=True)
    assert script.result_text(failed) == ("{'success': False}", True)


@needs_media
def test_the_operator_qa_runner_calls_a_tool_and_reads_its_result(tmp_path, sample_video):
    runner = _load(ROOT / "qa" / "runner.py")
    stand_in = SimpleNamespace(
        _base_env=lambda: dict(os.environ),
        _values=lambda: {"python": sys.executable},
        product_root=tmp_path,
        catalog={"mcp_protocol": {"client_info": {"name": "qa-fixture", "version": "1"}}},
    )

    code, structured, raw, failed = runner.OperatorRunner._mcp_call(
        stand_in, "default", ["{{python}}", *SERVER[1:]], "video_info", {"input_path": sample_video}
    )

    assert (code, failed, raw) == (0, False, "")
    assert structured["success"] is True


def test_no_client_code_keeps_the_names_of_mcp_1_x():
    """A dotted name the 2.x client models do not have fails only at runtime, so it must not get in."""

    def sources() -> list[Path]:
        found = [
            path
            for folder in ("kinocut", "kinocut_sound", "scripts", "tests", ".github", "qa")
            for path in (ROOT / folder).rglob("*")
            if path.suffix in {".py", ".yml", ".yaml"} and "__pycache__" not in path.parts
        ]
        return [path for path in found if path.name != Path(__file__).name] + [ROOT / "mcp_video.py"]

    old_names = re.compile(r"\.\s*(isError|structuredContent|inputSchema|outputSchema|protocolVersion|serverInfo)\b")
    old_timeout = re.compile(r"read_timeout_seconds\s*=\s*(?:cast\([^)]*\)\s*)?timedelta\b")
    offenders = [
        f"{path.relative_to(ROOT)}:{number}"
        for path in sources()
        for number, line in enumerate(path.read_text().splitlines(), start=1)
        if old_names.search(line) or old_timeout.search(line)
    ]
    assert offenders == []
