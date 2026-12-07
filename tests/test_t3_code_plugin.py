"""Offline contracts for the standalone T3 Code integration directory."""

import json
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "kinocut" / "t3-code"


def test_t3_code_plugin_directory_has_a_local_provider_manifest_and_mcp_config():
    manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
    assert manifest["name"] == "kinocut"
    assert manifest["mcpServers"] == "./.mcp.json"
    assert (PLUGIN / manifest["mcpServers"]).is_file()
    assert (PLUGIN / "README.md").is_file()


def test_t3_code_mcp_starts_the_pinned_public_cli_in_server_mode():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    published = json.loads((ROOT / "docs" / "public_claims.json").read_text())["published_version"]
    config = json.loads((PLUGIN / ".mcp.json").read_text())
    assert project["name"] == "kinocut"
    assert project["scripts"]["kino"] == "kinocut.__main__:main"
    assert config == {
        "mcpServers": {"kinocut": {"command": "uvx", "args": ["--from", f"kinocut=={published}", "kino", "--mcp"]}}
    }
