"""The task benchmark counts what it claims to count, without a model or a server."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.types import CallToolResult, TextContent

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("task_benchmark", ROOT / "scripts" / "task_benchmark.py")
bench = importlib.util.module_from_spec(_spec)
sys.modules["task_benchmark"] = bench
_spec.loader.exec_module(bench)


def _text_result(payload: object, is_error: bool = False) -> CallToolResult:
    # The SDK's own result type, so the stand-in keeps the field names the installed SDK has.
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(payload))], is_error=is_error)


class FakeSession:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def call_tool(self, name: str, arguments: dict) -> SimpleNamespace:
        self.calls.append(name)
        if name == "boom":
            raise RuntimeError("server went away")
        if name == "bad":
            return _text_result({"success": False, "error": {"code": "invalid_parameter"}})
        return _text_result({"success": True, "output_path": "out.mp4"})


def _run(script: list[tuple[str, dict]]) -> tuple[object, FakeSession]:
    row = bench.TaskResult("local", "scripted", "trim", False)
    session = FakeSession()
    asyncio.run(bench.run_task(session, bench.ScriptedModel(script), [], "trim it", row))
    return row, session


def test_counts_calls_and_retries() -> None:
    row, session = _run([("bad", {}), ("boom", {}), ("good", {})])
    assert session.calls == ["bad", "boom", "good"]
    assert (row.calls, row.retries, row.turns) == (3, 2, 4)
    assert row.first_call_ok is False
    assert row.input_tokens > 0 and row.error is None


def test_gives_up_after_max_turns() -> None:
    row, _ = _run([("good", {})] * (bench.MAX_TURNS + 3))
    assert row.calls == bench.MAX_TURNS
    assert row.error == f"gave up after {bench.MAX_TURNS} turns"
    assert row.first_call_ok is True


@pytest.mark.parametrize(
    ("result", "failed"),
    [
        (_text_result({"success": True}), False),
        (_text_result({"success": False}), True),
        (_text_result({"success": True}, is_error=True), True),
        (CallToolResult(content=[TextContent(type="text", text="plain words")]), False),
    ],
)
def test_result_text_reads_failures_like_an_agent(result: SimpleNamespace, failed: bool) -> None:
    assert bench.result_text(result)[1] is failed


def test_checks_judge_probes() -> None:
    source = {
        "format": {"duration": "10.0", "size": "1000"},
        "streams": [
            {"codec_type": "video", "width": 1280, "height": 720, "avg_frame_rate": "30/1"},
            {"codec_type": "audio"},
        ],
    }
    trimmed = {"format": {"duration": "3.04", "size": "300"}, "streams": source["streams"]}
    tasks = {t.id: t for t in bench.TASKS}
    assert tasks["trim"].check(trimmed, source)
    assert not tasks["trim"].check(source, source)
    assert tasks["compress"].check(trimmed, source)
    assert not tasks["mute"].check(source, source)


@pytest.fixture(scope="module")
def benchmark_media(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict]:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("benchmark media checks require FFmpeg and FFprobe")
    source = bench.make_source(tmp_path_factory.mktemp("bench-media"))
    return source, bench.ffprobe(source)


@pytest.mark.parametrize("malformed", ["{", "[]"])
def test_openai_malformed_arguments_count_as_failed_calls_with_usage(monkeypatch, malformed: str) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "example-key")
    completions = iter([malformed, "{}", None])

    def post(url, headers, body):
        arguments = next(completions)
        if arguments == "{}":
            assert body["messages"][-1] == {
                "role": "tool",
                "tool_call_id": "fixture-call",
                "content": "Tool call failed: send the arguments as a valid JSON object.",
            }
        message = {"role": "assistant", "content": "Done."}
        if arguments is not None:
            message["tool_calls"] = [{"id": "fixture-call", "function": {"name": "good", "arguments": arguments}}]
        return {"choices": [{"message": message}], "usage": {"prompt_tokens": 200, "completion_tokens": 10}}

    monkeypatch.setattr(bench, "_post", post)
    session = FakeSession()
    row = bench.TaskResult("local", "openai:fixture", "trim", False)
    asyncio.run(bench.run_task(session, bench.build_model("openai:fixture"), [], "trim it", row))

    assert session.calls == ["good"]
    assert (row.calls, row.retries, row.turns) == (2, 1, 3)
    assert (row.input_tokens, row.output_tokens) == (600, 30)
    assert row.first_call_ok is False
    assert row.error is None


def test_anthropic_input_tokens_include_cache_reads_and_writes(monkeypatch):
    """Cached prompt tokens are input; leaving them out understates a cached run."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    usage = {
        "input_tokens": 10,
        "cache_read_input_tokens": 700,
        "cache_creation_input_tokens": 90,
        "output_tokens": 5,
    }
    monkeypatch.setattr(bench, "_post", lambda url, headers, body: {"content": [], "usage": usage})
    model = bench.AnthropicModel("test-model")
    model.start("p", [])
    turn = asyncio.run(model.step())
    assert (turn.input_tokens, turn.output_tokens) == (800, 5)


def test_anthropic_null_usage_fields_count_as_zero(monkeypatch):
    """A null cache field (not just a missing one) must not raise TypeError."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    usage = {
        "input_tokens": 10,
        "cache_read_input_tokens": None,
        "cache_creation_input_tokens": None,
        "output_tokens": None,
    }
    monkeypatch.setattr(bench, "_post", lambda url, headers, body: {"content": [], "usage": usage})
    model = bench.AnthropicModel("test-model")
    model.start("p", [])
    turn = asyncio.run(model.step())
    assert (turn.input_tokens, turn.output_tokens) == (10, 0)
