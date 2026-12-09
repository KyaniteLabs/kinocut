"""The task benchmark counts what it claims to count, without a model or a server."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("task_benchmark", ROOT / "scripts" / "task_benchmark.py")
bench = importlib.util.module_from_spec(_spec)
sys.modules["task_benchmark"] = bench
_spec.loader.exec_module(bench)


def _text_result(payload: object, is_error: bool = False) -> SimpleNamespace:
    return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(payload))], isError=is_error)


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


def test_models_that_make_no_call_do_not_pass_first_call() -> None:
    row, _ = _run([])
    assert row.first_call_ok is None
    assert bench.summarize([row])[0].first_calls_passed == 0


def test_first_call_only_stops_before_retries() -> None:
    row = bench.TaskResult("local", "scripted", "trim", False)
    session = FakeSession()
    model = bench.ScriptedModel([("bad", {}), ("good", {})])
    asyncio.run(bench.run_task(session, model, [], "trim it", row, first_call_only=True))

    assert session.calls == ["bad"]
    assert (row.calls, row.retries, row.turns) == (1, 1, 1)
    assert row.first_call_ok is False
    assert row.error is None


@pytest.mark.parametrize(
    ("result", "failed"),
    [
        (_text_result({"success": True}), False),
        (_text_result({"success": False}), True),
        (_text_result({"error": "x"}), True),
        (_text_result({"ok": 1}, is_error=True), True),
        (SimpleNamespace(content=[SimpleNamespace(text="plain words")], isError=False), False),
    ],
)
def test_result_text_reads_failures_like_an_agent(result: SimpleNamespace, failed: bool) -> None:
    assert bench.result_text(result)[1] is failed


def test_result_text_counts_long_structured_errors_before_truncating() -> None:
    result = _text_result({"message": "x" * bench.RESULT_CHARS, "success": False})
    text, failed = bench.result_text(result)
    assert len(text) == bench.RESULT_CHARS
    assert failed


def test_catalogue_has_twenty_distinct_edits() -> None:
    assert len(bench.TASKS) == 20
    assert len({t.id for t in bench.TASKS}) == 20
    assert len({t.output for t in bench.TASKS}) == 20
    assert all("{src}" in t.prompt for t in bench.TASKS)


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


def test_task_passed_is_false_for_a_missing_file(tmp_path: Path) -> None:
    missing = tmp_path / "nope.mp4"
    assert bench.task_passed(bench.TASKS[0], missing, {}, missing) is False


@pytest.fixture(scope="module")
def benchmark_media(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict]:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("benchmark media checks require FFmpeg and FFprobe")
    source = bench.make_source(tmp_path_factory.mktemp("bench-media"))
    return source, bench.ffprobe(source)


@pytest.mark.parametrize(
    ("task_id", "filters"),
    [
        ("reverse", ["-vf", "reverse"]),
        ("text", ["-vf", "drawtext=text=Hello:fontsize=72:fontcolor=white:x=200:y=150"]),
        ("fade", ["-vf", "fade=in:st=0:d=1,fade=out:st=9:d=1"]),
        ("volume", ["-af", "volume=0.5"]),
        ("grayscale", ["-vf", "hue=s=0"]),
    ],
)
def test_media_checks_reject_passthrough_and_accept_edits(
    benchmark_media: tuple[Path, dict], tmp_path: Path, task_id: str, filters: list[str]
) -> None:
    source, probe = benchmark_media
    task = next(task for task in bench.TASKS if task.id == task_id)
    assert not bench.task_passed(task, source, probe, source)
    output = tmp_path / task.output
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(source), *filters, "-c:v", "libx264", "-preset", "ultrafast", str(output)],
        capture_output=True,
        check=True,
        timeout=60,
    )
    assert bench.task_passed(task, output, probe, source)


@pytest.mark.parametrize("max_tokens", [None, 4096])
def test_openai_request_uses_optional_token_limit(monkeypatch, max_tokens: int | None) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "example-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://example.test/api/v1")

    def post(url, headers, body):
        assert url == "https://example.test/api/v1/chat/completions"
        assert headers == {"Authorization": "Bearer example-key"}
        if max_tokens is None:
            assert "max_tokens" not in body
        else:
            assert body["max_tokens"] == max_tokens
        return {"choices": [{"message": {"content": "done"}}]}

    monkeypatch.setattr(bench, "_post", post)
    client = bench.build_model("openai:example-model", max_tokens)
    client.start("trim it", [])
    asyncio.run(client.step())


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


def test_report_table() -> None:
    rows = [
        bench.TaskResult("2.0", "m", "trim", True, 100, 20, 2, 0, 3, first_call_ok=True),
        bench.TaskResult("2.0", "m", "resize", False, 300, 40, 4, 2, 5, first_call_ok=False),
        bench.TaskResult("1.16.5", "m", "trim", True, 900, 50, 3, 1, 4, first_call_ok=True),
    ]
    table = bench.markdown_table(bench.summarize(rows))
    assert "| 2.0 | m | 1/2 | 230 | 3.0 | 2 | 1/2 |" in table
    assert "| 1.16.5 | m | 1/1 | 950 | 3.0 | 1 | 1/1 |" in table


def test_cli_rejects_bad_specs() -> None:
    with pytest.raises(SystemExit):
        bench.parse_server("no-equals-sign")
    with pytest.raises(SystemExit):
        bench.build_model("gemini:x")
    with pytest.raises(SystemExit):
        bench.main([])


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
