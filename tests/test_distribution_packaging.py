"""Tests for Chrome Companion ZIP builder, Homebrew formula generator, and publish.yml wiring."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import zipfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    path = ROOT / rel
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


CHROME_MOD = _load("build_chrome_extension", "scripts/build_chrome_extension.py")
BREW_MOD = _load("generate_homebrew_formula", "scripts/generate_homebrew_formula.py")
PINS_MOD = _load("check_catalog_pins", "scripts/check_catalog_pins.py")


def test_build_chrome_extension_is_deterministic_and_excludes_dev_files(tmp_path: Path) -> None:
    out1 = tmp_path / "run1"
    out2 = tmp_path / "run2"
    zip1, sha1 = CHROME_MOD.build_extension(root=ROOT, output_dir=out1)
    zip2, sha2 = CHROME_MOD.build_extension(root=ROOT, output_dir=out2)

    assert zip1.read_bytes() == zip2.read_bytes()
    assert sha1.read_text(encoding="utf-8") == sha2.read_text(encoding="utf-8")
    expected_digest = hashlib.sha256(zip1.read_bytes()).hexdigest()
    assert sha1.read_text(encoding="utf-8").strip() == f"{expected_digest}  {zip1.name}"

    with zipfile.ZipFile(zip1) as zf:
        names = set(zf.namelist())
        manifest = json.loads(zf.read("manifest.json"))
    assert "manifest.json" in names
    assert "background.js" in names
    assert "popup.html" in names
    assert "icons/icon-128.png" in names
    assert "fonts/OFL-NOTICES.txt" in names
    assert "extension.test.mjs" not in names
    assert "README.md" not in names
    assert manifest["version"] in zip1.name


def test_build_chrome_extension_latest_alias_matches_versioned_zip(tmp_path: Path) -> None:
    archive, digest_file = CHROME_MOD.build_extension(root=ROOT, output_dir=tmp_path, latest_alias=True)
    latest_zip = tmp_path / "kinocut-chrome-companion-latest.zip"
    latest_sha = tmp_path / "kinocut-chrome-companion-latest.zip.sha256"
    assert latest_zip.read_bytes() == archive.read_bytes()
    expected_digest = digest_file.read_text(encoding="utf-8").split()[0]
    assert latest_sha.read_text(encoding="utf-8") == f"{expected_digest}  {latest_zip.name}\n"


def test_generate_homebrew_formula_renders_valid_formula_and_validates_inputs(tmp_path: Path) -> None:
    sha = "d2fe69553429f08b8fdd18acce0682664cf8183a8c1a565c0f4e553b5aa7a097"
    out = tmp_path / "kinocut.rb"
    rc = BREW_MOD.main(["--version", "2.6.0", "--sha256", sha, "--output", str(out)])
    assert rc == 0
    formula = out.read_text(encoding="utf-8")
    assert "class Kinocut < Formula" in formula
    assert 'url "https://files.pythonhosted.org/packages/source/k/kinocut/kinocut-2.6.0.tar.gz"' in formula
    assert f'sha256 "{sha}"' in formula
    assert 'depends_on "ffmpeg"' in formula
    assert 'depends_on "uv"' in formula
    assert "kinocut==#{version}" in formula

    with pytest.raises(ValueError, match="invalid version"):
        BREW_MOD.render_formula(version="v2.6.0", sha256=sha)
    with pytest.raises(ValueError, match="invalid sha256"):
        BREW_MOD.render_formula(version="2.6.0", sha256="deadbeef")


def test_publish_distribution_assets_job_enforces_verdict_and_binding() -> None:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "publish.yml").read_text(encoding="utf-8"))
    build_steps = workflow["jobs"]["build"]["steps"]
    build_runs = "\n".join(str(s.get("run", "")) for s in build_steps)
    assert "build_chrome_extension.py" in build_runs
    assert "generate_homebrew_formula.py" in build_runs

    job = workflow["jobs"]["publish-distribution-assets"]
    assert job["needs"] == ["surface-audit", "build", "publish"]
    assert job["permissions"] == {"contents": "read", "actions": "read"}
    sync_steps = [s for s in job["steps"] if "(optional)" in str(s.get("name", ""))]
    assert len(sync_steps) == 2
    assert all("gh release upload" not in str(s.get("run", "")) for s in job["steps"])
    assert all(
        "require_ci_verdict.py" in str(s.get("run", "")) and "verify_release_binding.py" in str(s.get("run", ""))
        for s in sync_steps
    )

    pages_raw = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    assert "extensions/chrome/**" in pages_raw
    assert "scripts/build_chrome_extension.py --output-dir _site/downloads --latest-alias" in pages_raw
    assert "include-hidden-files: true" in pages_raw
    pages_cfg = yaml.safe_load(pages_raw)
    # PyYAML parses bare `on:` as boolean True.
    pages_paths = set(pages_cfg.get("on", pages_cfg.get(True, {}))["push"]["paths"])
    for expected_path in (
        "index.html",
        "robots.txt",
        "sitemap.xml",
        "llms.txt",
        "server.json",
        "docs/llms-full.txt",
        ".well-known/**",
        "extensions/chrome/**",
    ):
        assert expected_path in pages_paths


def test_api_catalog_links_use_live_pages_hosts() -> None:
    catalog = json.loads((ROOT / ".well-known" / "api-catalog").read_text(encoding="utf-8"))
    hrefs = [
        item["href"]
        for entry in catalog["linkset"]
        for rel in ("service-desc", "service-doc")
        for item in entry.get(rel, [])
    ]
    assert "https://kinocut.dev/server.json" not in hrefs
    assert "https://kinocut.dev/llms-full.txt" not in hrefs
    assert "https://kyanitelabs.github.io/kinocut/server.json" in hrefs
    assert "https://kyanitelabs.github.io/kinocut/llms-full.txt" in hrefs


def test_check_catalog_pins_keeps_homebrew_fail_closed_with_external_advisory(monkeypatch) -> None:
    sha = "d2fe69553429f08b8fdd18acce0682664cf8183a8c1a565c0f4e553b5aa7a097"
    stale_brew = BREW_MOD.render_formula(version="2.5.0", sha256=sha)
    fresh_brew = BREW_MOD.render_formula(version="2.6.0", sha256=sha)
    stale_hermes = "install: uvx kinocut==2.5.0\n"

    def _fake_get(url: str) -> str:
        if "homebrew-tap" in url:
            return stale_brew
        if "hermes-agent" in url:
            return stale_hermes
        raise AssertionError(url)

    monkeypatch.setattr(PINS_MOD, "_get", _fake_get)
    monkeypatch.setattr(
        PINS_MOD,
        "REPO_MCP",
        type("_Stub", (), {"read_text": lambda self, encoding="utf-8": '{"args": ["kinocut==2.6.0"]}'})(),
    )
    assert PINS_MOD.main(["--latest", "2.6.0", "--external-advisory"]) == 1

    monkeypatch.setattr(
        PINS_MOD,
        "_get",
        lambda url: fresh_brew if "homebrew-tap" in url else stale_hermes,
    )
    assert PINS_MOD.main(["--latest", "2.6.0", "--external-advisory"]) == 0


def test_check_catalog_pins_extracts_version_from_generated_homebrew_formula() -> None:
    sha = "d2fe69553429f08b8fdd18acce0682664cf8183a8c1a565c0f4e553b5aa7a097"
    assert PINS_MOD.pins_in(BREW_MOD.render_formula(version="2.6.0", sha256=sha)) == {"2.6.0"}
    canonical_url = (
        "https://files.pythonhosted.org/packages/4a/63/"
        "eb1ed11f6b2e6465031cdea4e73b58e77e1edc62faa3437160257511ac70/kinocut-2.6.0.tar.gz"
    )
    assert PINS_MOD.pins_in(BREW_MOD.render_formula(version="2.6.0", sha256=sha, url=canonical_url)) == {"2.6.0"}
