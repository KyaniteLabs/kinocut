"""Executable host-plugin launcher, deeplink, release-phase, and stdio MCP contracts."""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import re
import sys
import tomllib
import urllib.parse
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_ROOT = ROOT / "plugins" / "kinocut"


def _load_drift():
    path = ROOT / "scripts" / "check_version_drift.py"
    spec = importlib.util.spec_from_file_location("check_version_drift", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_version_drift"] = module
    spec.loader.exec_module(module)
    return module


def _published_version() -> str:
    return json.loads((ROOT / "docs" / "public_claims.json").read_text(encoding="utf-8"))["published_version"]


def test_every_host_plugin_launcher_resolves_pinned_runtime() -> None:
    expected = _published_version()
    pin = f"kinocut=={expected}"

    for rel in (".mcp.json", "mcp.json", "kinocut.mcp.json", "kimi.plugin.json"):
        payload = json.loads((PLUGIN_ROOT / rel).read_text(encoding="utf-8"))
        srv = payload["mcpServers"]["kinocut"]
        assert srv["command"] == "uvx", rel
        assert pin in " ".join(srv["args"]), (rel, srv)

    # T3 Code nested Claude plugin delegates to ./.mcp.json
    t3_plugin = json.loads((PLUGIN_ROOT / "t3-code" / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    t3_target = (PLUGIN_ROOT / "t3-code" / ".claude-plugin" / t3_plugin["mcpServers"]).resolve()
    if not t3_target.is_file():
        t3_target = (PLUGIN_ROOT / "t3-code" / t3_plugin["mcpServers"]).resolve()
    assert t3_target.is_file()
    t3_srv = json.loads(t3_target.read_text(encoding="utf-8"))["mcpServers"]["kinocut"]
    assert t3_srv == {"command": "uvx", "args": ["--from", pin, "kino", "--mcp"]}

    # OpenCode JSON manifest and JS launcher agree on RUNTIME_VERSION and uvx invocation
    oc_manifest = json.loads((PLUGIN_ROOT / "opencode-plugin" / "opencode.json").read_text(encoding="utf-8"))
    assert pin in " ".join(oc_manifest["mcp"]["kinocut"]["command"])
    oc_js = (PLUGIN_ROOT / "opencode-plugin" / "index.js").read_text(encoding="utf-8")
    m_rt = re.search(r'const\s+RUNTIME_VERSION\s*=\s*"([^"]+)"', oc_js)
    assert m_rt and m_rt.group(1) == expected

    # Desktop plugin helper carries zero hardcoded version pins
    desktop_js = (PLUGIN_ROOT / "desktop" / "plugin.js").read_text(encoding="utf-8")
    assert not re.search(r"kinocut==", desktop_js)
    assert "export const LOOKUP_TOOLS" in desktop_js


def test_pyproject_security_pillow_floor_is_consistent_across_extras() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    for extra, deps in project["optional-dependencies"].items():
        for dep in deps:
            if dep.lower().startswith("pillow"):
                assert dep.lower() == "pillow>=13.0.0", (extra, dep)


def test_release_phase_cutover_complete_passes_and_catches_regressions(tmp_path: Path) -> None:
    drift = _load_drift()
    claims = json.loads((ROOT / "docs" / "public_claims.json").read_text(encoding="utf-8"))
    active_phase = (
        "cutover-complete" if claims.get("published_version") == claims.get("release_candidate_version") else "prepared"
    )
    assert drift.check_release_phase(ROOT, active_phase) == []

    # Simulated unpublished heading in CHANGELOG.md must fail cutover-complete
    bad_changelog = tmp_path / "CHANGELOG.md"
    bad_changelog.write_text(
        f"# Changelog\n\n## {_published_version()} - 2026-12-11 (release candidate; not published)\n",
        encoding="utf-8",
    )
    fake_root = tmp_path / "repo"
    fake_root.mkdir()
    (fake_root / "CHANGELOG.md").write_text(bad_changelog.read_text(encoding="utf-8"), encoding="utf-8")
    problems = drift._changelog_heading_problems(fake_root, _published_version())
    assert problems and "unpublished" in problems[0]

    # Simulated stale Cursor deeplink must fail install-link validation
    stale_payload = base64.b64encode(
        json.dumps({"command": "uvx", "args": ["--from", "kinocut==0.0.1", "kino", "--mcp"]}).encode()
    ).decode()
    (fake_root / "README.md").write_text(
        f'<a href="cursor://anysphere.cursor-deeplink/mcp/install?name=kinocut&config={urllib.parse.quote(stale_payload)}">bad</a>\n',
        encoding="utf-8",
    )
    (fake_root / "docs").mkdir()
    (fake_root / "docs" / "INSTALL_PLATFORMS.md").write_text("", encoding="utf-8")
    link_problems = drift._install_link_problems(fake_root, _published_version())
    assert any("0.0.1" in p for p in link_problems), link_problems


def test_stdio_mcp_launcher_initialize_tools_list_and_read_only_call(tmp_path: Path) -> None:
    baseline = json.loads((ROOT / "tests" / "fixtures" / "mcp_tool_surface_baseline.json").read_text(encoding="utf-8"))

    async def _probe(mode: str, call_doctor: bool) -> int:
        env = get_default_environment() | {"KINOCUT_STATE_DIR": str(tmp_path / f"state-{mode}")}
        if mode != "default":
            env["KINOCUT_TOOLS"] = mode
        params = StdioServerParameters(command=sys.executable, args=["-m", "kinocut", "--mcp"], env=env, cwd=ROOT)
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            if call_doctor:
                result = await session.call_tool("video_doctor", {})
                assert not result.isError
                assert result.content
            return len(listed.tools)

    assert asyncio.run(_probe("default", True)) == baseline["modes"]["default"]["tool_count"]
    assert asyncio.run(_probe("all", False)) == baseline["modes"]["all"]["tool_count"]
