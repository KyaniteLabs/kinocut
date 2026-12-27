"""Every tool Kinocut advertises answers a call with no arguments, in one of three shapes.

Most of the 210 tools are invoked by no other test. These call all of them, so a wrapper whose
registration, argument validation or error mapping broke cannot ship green. Called with no
arguments, a tool answers with a success, with Kinocut's validation envelope (a failure that is
flagged as one and names an error type and code), or, for the one tool named below, with a verdict.
A call with arguments can bring a fourth answer that no call here reaches: a tool that works
through a list reports ``success`` false with what failed counted in the payload and no error code.
"""

import asyncio
import json
import os
import sys

import pytest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# The one tool whose ``success`` reports an environment check instead of a failure: where FFmpeg's
# HyperFrames is missing, its report is the payload a caller needs and carries no error code.
_VERDICT_TOOLS = {"hyperframes_doctor"}


def _payload(result):
    payload = getattr(result, "structured_content", None)
    if payload is None:
        payload = json.loads(result.content[0].text)
    if isinstance(payload, dict) and set(payload) == {"result"}:
        payload = payload["result"]
    return payload


def _shape_problem(result, name):
    """What is wrong with one answer, measured against the shape every tool promises."""
    payload = _payload(result)
    if not isinstance(payload, dict) or "success" not in payload:
        return f"no result object with a success field: {str(payload)[:160]}"
    if payload["success"] is not False:
        return ""
    if not result.is_error:
        return "a failed result the host would show as a success"
    if name in _VERDICT_TOOLS:
        return ""
    error = payload.get("error")
    if not isinstance(error, dict) or not error.get("type") or not error.get("code"):
        return f"a failure with no error type and code: {str(error)[:160]}"
    return ""


class _Answer:
    """The two fields of a tool result the shape is read from."""

    def __init__(self, payload, is_error=False):
        self.structured_content = payload
        self.is_error = is_error
        self.content = []


_ENVELOPE = {"success": False, "error": {"type": "validation_error", "code": "invalid_parameter"}}


@pytest.mark.parametrize(
    ("answer", "name", "problem"),
    (
        (_Answer({"success": True, "info": {}}), "video_info", ""),
        (_Answer({"result": {"success": True}}), "video_info", ""),
        (_Answer(_ENVELOPE, is_error=True), "video_info", ""),
        (_Answer(_ENVELOPE, is_error=False), "video_info", "a failed result the host would show as a success"),
        (_Answer({"success": False, "checks": []}, is_error=True), "hyperframes_doctor", ""),
        (
            _Answer({"success": False, "checks": []}, is_error=True),
            "video_info",
            "a failure with no error type and code",
        ),
        (_Answer({"success": False}, is_error=True), "video_info", "a failure with no error type and code"),
        (_Answer([1, 2]), "video_info", "no result object with a success field"),
        (
            _Answer({"success": False, "error": "invalid_parameter"}, is_error=True),
            "video_info",
            "a failure with no error",
        ),
    ),
)
def test_the_shape_rule_tells_the_three_answers_apart(answer, name, problem):
    from tests.test_every_tool_answers import _shape_problem

    assert _shape_problem(answer, name).startswith(problem)


def _server(tmp_path, **environment):
    env = {**os.environ, "KINOCUT_DATA_DIR": str(tmp_path), "KINOCUT_STATE_DIR": str(tmp_path / "state"), **environment}
    params = StdioServerParameters(command=sys.executable, args=["-m", "kinocut", "--mcp"], env=env)
    return stdio_client(params)


async def _call(session, name, arguments):
    return await asyncio.wait_for(session.call_tool(name, arguments), 120)


def test_every_advertised_tool_answers_with_kinocuts_result_shape(tmp_path):
    async def check():
        async with _server(tmp_path, KINOCUT_TOOLS="all") as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            assert len(tools) >= 200, "the `all` surface advertises every tool"
            problems = []
            for tool in tools:
                result = await _call(session, tool.name, {})
                problem = _shape_problem(result, tool.name)
                if problem:
                    problems.append((tool.name, problem))
            assert not problems, problems

    asyncio.run(check())


def test_every_operation_is_reachable_through_the_family_that_lists_it(tmp_path):
    """On the default surface an operation is reached by name only through its family tool."""

    async def check():
        async with _server(tmp_path) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            operations = (await _call(session, "list_operations", {})).structured_content["operations"]
            assert len(operations) >= 200
            problems = []
            for operation in operations:
                name, family = operation["name"], operation["family"]
                result = await _call(session, family, {"operation": name, "params": {}})
                problem = _shape_problem(result, name)
                if problem:
                    problems.append((name, problem))
                if "unknown operation" in json.dumps(_payload(result)).lower():
                    problems.append((name, f"{family} does not know the operation list_operations gave it"))
            assert not problems, problems

    asyncio.run(check())
