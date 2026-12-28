"""Isolated stdio mode must not answer the client on a descriptor nobody reads."""

import subprocess
import sys
import textwrap

import pytest


class _SdkWithoutItsServer:
    """Stands for an mcp SDK that hides the low-level server Kinocut hands the protocol descriptor to."""

    ran = False

    def run(self):
        self.ran = True


def test_isolated_stdio_refuses_an_sdk_that_hides_its_server():
    from kinocut.__main__ import _run_mcp_stdio_isolated

    server = _SdkWithoutItsServer()
    with pytest.raises(RuntimeError, match="low-level server"):
        _run_mcp_stdio_isolated(server, 2)
    assert server.ran is False, "running on the inherited stdio would hang the client"


def test_without_isolation_the_server_takes_the_inherited_stdio():
    from kinocut.__main__ import _run_mcp_stdio_isolated

    server = _SdkWithoutItsServer()
    _run_mcp_stdio_isolated(server, None)
    assert server.ran is True


def test_mcp_mode_reports_the_unusable_sdk_and_exits():
    """In a real process, where stdout is a descriptor isolation can act on."""
    script = textwrap.dedent(
        """
        from kinocut.__main__ import _run_mcp_mode

        class Hidden:
            ran = False

            def run(self):
                self.ran = True
                print("RAN ON THE INHERITED STDOUT")

        _run_mcp_mode(import_server=lambda: Hidden())
        """
    )
    completed = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)

    assert completed.returncode == 1, completed.stderr
    assert "low-level server" in completed.stderr
    assert "RAN ON THE INHERITED STDOUT" not in completed.stdout


def test_the_protocol_stream_ends_a_line_with_one_newline_on_every_system(tmp_path):
    """Windows would otherwise turn every line ending into ``\\r\\n`` on the way to the client.

    This file rides the per-system runtime lane in CI, so the Windows runner runs it too.
    """
    from kinocut.__main__ import _protocol_text_stream

    wire = tmp_path / "wire.bin"
    with open(wire, "wb") as raw:
        stream = _protocol_text_stream(raw)
        stream.write('{"jsonrpc": "2.0"}\n')
        stream.flush()

    # On POSIX this holds either way; on Windows only a wrapper told to write ``\\n`` passes it.
    assert stream.encoding == "utf-8"
    assert wire.read_bytes() == b'{"jsonrpc": "2.0"}\n'
