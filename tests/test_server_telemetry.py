"""No request the MCP server handles starts a telemetry span."""

import asyncio
import contextlib

import pytest
from opentelemetry import trace


class _RecordingTracer:
    """Stands where the SDK's tracer would.

    The client side of a session starts spans too, so only SERVER spans count: those
    are the ones a server-side telemetry middleware would create.
    """

    def __init__(self):
        self.server_spans: list[str] = []

    @contextlib.contextmanager
    def start_as_current_span(self, name, **options):
        if options.get("kind") == trace.SpanKind.SERVER:
            self.server_spans.append(name)
        yield trace.NonRecordingSpan(trace.INVALID_SPAN_CONTEXT)


async def _exchange(server, sample_video):
    """A real session over the SDK's in-memory transport: initialize, list, and one real probe."""
    from mcp import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    async with create_client_server_memory_streams() as (client_streams, server_streams):
        serving = asyncio.create_task(
            server.run(server_streams[0], server_streams[1], server.create_initialization_options())
        )
        try:
            async with ClientSession(client_streams[0], client_streams[1]) as session:
                await session.initialize()
                tools = await session.list_tools()
                probed = await session.call_tool("video_info", {"input_path": sample_video})
            return len(tools.tools), probed.is_error
        finally:
            serving.cancel()
            with contextlib.suppress(BaseException):
                await serving


def _recording_tracer(monkeypatch):
    import mcp.shared._otel

    tracer = _RecordingTracer()
    monkeypatch.setattr(mcp.shared._otel, "_tracer", tracer)
    return tracer


def test_the_shipped_middleware_chain_holds_no_telemetry():
    from kinocut.server import mcp

    chain = [f"{type(item).__module__}.{type(item).__name__}" for item in mcp._lowlevel_server.middleware]
    assert chain, "the server still has its own middleware"
    assert not [name for name in chain if "otel" in name.lower() or "OpenTelemetry" in name], chain


def test_initialize_list_and_a_real_probe_start_no_telemetry_span(monkeypatch, sample_video):
    from kinocut.server import mcp

    tracer = _recording_tracer(monkeypatch)
    listed, failed = asyncio.run(_exchange(mcp._lowlevel_server, sample_video))
    assert listed > 25 and failed is False, "the session really ran"
    assert tracer.server_spans == []


def test_the_detector_sees_spans_once_the_sdk_middleware_is_back(monkeypatch, sample_video):
    """Control: with the SDK's middleware restored, the same exchange does start server spans."""
    from mcp.server._otel import OpenTelemetryMiddleware

    from kinocut.server import mcp

    tracer = _recording_tracer(monkeypatch)
    lowlevel = mcp._lowlevel_server
    monkeypatch.setattr(lowlevel, "middleware", [OpenTelemetryMiddleware(), *lowlevel.middleware])
    asyncio.run(_exchange(lowlevel, sample_video))
    assert tracer.server_spans == ["initialize", "notifications/initialized", "tools/list", "tools/call video_info"]


def test_the_handshake_names_the_product():
    """Clients show the title in their server lists; the wire identifier stays lowercase."""
    from kinocut.server import mcp

    assert mcp._lowlevel_server.name == "kinocut"
    assert mcp._lowlevel_server.title == "Kinocut"


@pytest.mark.parametrize("attribute", ["website_url", "icons"])
def test_nothing_newer_than_the_title_is_declared_at_handshake(attribute):
    """`websiteUrl` and icons belong to a protocol revision most clients do not negotiate yet."""
    from kinocut.server import mcp

    assert getattr(mcp._lowlevel_server, attribute, None) is None
