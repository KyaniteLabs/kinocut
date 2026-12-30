"""Lock AGENTS.md counts, bare-version prose ratchet, and CI job-name parity."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_agents_md_matches_public_claims_and_mcpb_budgets() -> None:
    claims = json.loads((ROOT / "docs" / "public_claims.json").read_text(encoding="utf-8"))
    baseline = json.loads((ROOT / "tests" / "fixtures" / "mcp_tool_surface_baseline.json").read_text(encoding="utf-8"))
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")

    assert f"{claims['development_default_mcp_tools']}-tool curated default" in agents
    assert f"({claims['published_mcp_tools']} tools)" in agents
    assert f"({baseline['modes']['profile:editor']['tool_count']} tools)" in agents
    assert f"exposes {claims['published_cli_commands']} commands" in agents

    mcpb = yaml.safe_load((ROOT / ".github" / "workflows" / "mcpb.yml").read_text(encoding="utf-8"))
    budgets = {
        entry["os"]: entry["max_skipped"] for entry in mcpb["jobs"]["clean-runtime"]["strategy"]["matrix"]["include"]
    }
    assert f"`{budgets['linux']}` Linux / `{budgets['macos']}` macOS / `{budgets['windows']}` Windows" in agents


def test_bare_version_prose_count_does_not_grow() -> None:
    sweep = _load("sweep_for_ratchet", ROOT / "tests" / "test_install_pin_sweep.py")
    ver = re.escape(sweep.EXPECTED_PINS["kinocut"])
    pat = re.compile(rf"(?<![\d.]){ver}(?![\d.])")
    count = sum(
        1
        for path in dict.fromkeys(sweep._current_files())
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
        if pat.search(line) and "==" not in line
    )
    assert count <= 58, f"bare-version prose lines grew to {count} (ratchet max 58)"


def test_ci_verdict_job_names_exist_in_ci_workflow() -> None:
    verdict = _load("require_ci_verdict_names", ROOT / ".github" / "scripts" / "require_ci_verdict.py")
    merged = _load("merged_tree_tested_names", ROOT / ".github" / "scripts" / "merged_tree_tested.py")
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))

    declared: set[str] = set()
    for job in ci["jobs"].values():
        name = job.get("name")
        if isinstance(name, str) and "${{" not in name:
            declared.add(name)
        for entry in (job.get("strategy") or {}).get("matrix", {}).get("include") or ():
            if isinstance(entry, dict) and isinstance(entry.get("check"), str):
                declared.add(entry["check"])
        if isinstance(name, str) and "${{ matrix.shard }}" in name:
            matrix = (job.get("strategy") or {}).get("matrix") or {}
            for shard in matrix.get("shard") or ():
                if "python-version" in matrix:
                    for py in matrix["python-version"]:
                        declared.add(
                            name.replace("${{ matrix.shard }}", shard).replace("${{ matrix.python-version }}", py)
                        )
                else:
                    declared.add(name.replace("${{ matrix.shard }}", shard))

    for expected in (*verdict.REQUIRED_CI_JOBS, *merged.DEFAULT_SHARD_JOBS):
        assert expected in declared, f"{expected!r} missing from .github/workflows/ci.yml"
