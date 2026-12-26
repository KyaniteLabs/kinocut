"""Tests for the CommandRunner seam."""

from types import SimpleNamespace


from mcp_video.cli.runner import CommandRunner, _resolve_engine


class TestCommandRunner:
    def test_dispatch_runs_registered_handler(self, capsys):
        args = SimpleNamespace(command="hello")
        runner = CommandRunner(args, use_json=False)
        runner.register("hello", lambda a, j: print("world"))
        assert runner.dispatch() is True
        assert "world" in capsys.readouterr().out

    def test_dispatch_returns_false_for_unknown(self):
        args = SimpleNamespace(command="unknown")
        runner = CommandRunner(args, use_json=False)
        assert runner.dispatch() is False


class TestResolveEngine:
    def test_resolve_string(self):
        resolved = _resolve_engine("json:loads")
        import json

        assert resolved is json.loads
