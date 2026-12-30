"""A sound-only patch must execute hosted validation and packaging checks."""

import importlib.util
from pathlib import Path
import shlex

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _workflow(name):
    return (ROOT / ".github" / "workflows" / name).read_text()


def _load_ci_scope():
    spec = importlib.util.spec_from_file_location("ci_scope_for_sound", ROOT / "scripts" / "ci_scope.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("workflow", ["ci.yml"])
def test_sound_package_is_in_every_existing_lint_and_format_gate(workflow):
    inspected = 0
    for command in _workflow(workflow).splitlines():
        if "ruff check " in command or "ruff format " in command:
            inspected += 1
            assert "kinocut_sound/" in shlex.split(command), command
    assert inspected >= 2


def test_sound_source_changes_trigger_integration_prs():
    workflow = _workflow("integration-smoke.yml")
    trigger = workflow.split("  pull_request:", 1)[1].split("\nconcurrency:", 1)[0]
    # No trigger-level paths filter (required checks must always report); the
    # `changes` job delegates relevance classification to scripts/ci_scope.py.
    assert "paths:" not in trigger
    assert "scripts/ci_scope.py" in workflow
    assert "--profile integration-smoke" in workflow
    ci_scope = _load_ci_scope()
    assert ci_scope.classify_integration_smoke(["kinocut_sound/public/dub_job.py"]) is True
