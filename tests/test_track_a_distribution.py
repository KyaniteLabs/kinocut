"""Regression tests for Track A pre-launch distribution, Pages discovery, Windows HKCU, and Nix/AUR packaging."""

from __future__ import annotations

import json
import re
import tarfile
import zipfile
from pathlib import Path
from typing import Any

import pytest

from kinocut.native_messaging_install import (
    NATIVE_HOST_NAME,
    _WINDOWS_REGISTRY_KEYS,
    install_native_host,
    uninstall_native_host,
)

ROOT = Path(__file__).resolve().parents[1]
VALID_EXT_ID = "abcdefghijklmnopabcdefghijklmnop"


class _FakeWinregKey:
    def __init__(self, store: dict[str, tuple[int, str]], subkey: str) -> None:
        self._store = store
        self._subkey = subkey

    def __enter__(self) -> _FakeWinregKey:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


class _FakeWinreg:
    HKEY_CURRENT_USER = object()
    KEY_WRITE = 2
    REG_SZ = 1

    def __init__(self) -> None:
        self.values: dict[str, tuple[int, str]] = {}

    def CreateKeyEx(self, root: Any, subkey: str, _reserved: int, _access: int) -> _FakeWinregKey:
        assert root is self.HKEY_CURRENT_USER
        return _FakeWinregKey(self.values, subkey)

    def SetValueEx(self, key: _FakeWinregKey, name: str, _reserved: int, typ: int, value: str) -> None:
        assert name == ""
        self.values[key._subkey] = (typ, value)

    def DeleteKey(self, root: Any, subkey: str) -> None:
        assert root is self.HKEY_CURRENT_USER
        if subkey not in self.values:
            raise FileNotFoundError(subkey)
        del self.values[subkey]


def test_server_npm_and_dockerfile_multi_package_mcp_identity() -> None:
    server = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    npm_pkg = json.loads((ROOT / "npm" / "package.json").read_text(encoding="utf-8"))
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert npm_pkg["mcpName"] == "tech.kyanitelabs/kinocut"
    assert 'io.modelcontextprotocol.server.name="tech.kyanitelabs/kinocut"' in dockerfile
    assert "org.opencontainers.image.source=" in dockerfile
    packages = {pkg["registryType"]: pkg for pkg in server["packages"]}
    assert set(packages) == {"pypi", "npm", "oci"}
    assert packages["pypi"]["version"] == server["version"]
    assert packages["npm"]["version"] == server["version"]
    assert packages["oci"]["identifier"] == f"ghcr.io/kyanitelabs/kinocut:{server['version']}"
    assert "version" not in packages["oci"]


def test_pages_agent_discovery_files_and_schema_json_ld() -> None:
    mcp_card = json.loads((ROOT / ".well-known" / "mcp.json").read_text(encoding="utf-8"))
    assert mcp_card["name"] == "tech.kyanitelabs/kinocut"
    assert mcp_card["websiteUrl"] == "https://kinocut.dev/"
    assert mcp_card["transport"] == {"type": "stdio"}

    catalog = json.loads((ROOT / ".well-known" / "api-catalog").read_text(encoding="utf-8"))
    assert catalog["linkset"][0]["anchor"] == "https://kinocut.dev/"
    assert any(item["href"].endswith("/llms.txt") for item in catalog["linkset"][0]["service-desc"])

    index_html = (ROOT / "index.html").read_text(encoding="utf-8")
    assert 'rel="api-catalog"' in index_html
    match = re.search(r'<script type="application/ld\+json">\s*(.*?)\s*</script>', index_html, re.DOTALL)
    assert match is not None
    ld = json.loads(match.group(1))
    types = {node["@type"] for node in ld["@graph"]}
    assert types == {"SoftwareApplication", "SoftwareSourceCode"}

    pages_yml = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    for required in ("llms.txt", "server.json", "docs/llms-full.txt", "mcp.json", "api-catalog", ".nojekyll"):
        assert required in pages_yml


@pytest.mark.parametrize("browser", ["chrome", "chromium", "brave", "edge"])
def test_windows_hkcu_registry_install_and_uninstall(tmp_path: Path, browser: str) -> None:
    fake_reg = _FakeWinreg()
    installed = install_native_host(
        VALID_EXT_ID,
        browser=browser,
        target_dir=tmp_path,
        platform_name="win32",
        register_windows_registry=True,
        _winreg_module=fake_reg,
    )
    expected_subkey = _WINDOWS_REGISTRY_KEYS[browser]
    assert installed["registry_key"] == f"HKCU\\{expected_subkey}"
    assert fake_reg.values[expected_subkey] == (_FakeWinreg.REG_SZ, installed["manifest_path"])

    removed = uninstall_native_host(
        browser=browser,
        target_dir=tmp_path,
        platform_name="win32",
        register_windows_registry=True,
        _winreg_module=fake_reg,
    )
    assert removed["registry_key"] == f"HKCU\\{expected_subkey}"
    assert removed["removed_registry_key"] is True
    assert expected_subkey not in fake_reg.values


def test_windows_target_dir_skips_registry_mutation_by_default(tmp_path: Path) -> None:
    fake_reg = _FakeWinreg()
    installed = install_native_host(
        VALID_EXT_ID,
        browser="chrome",
        target_dir=tmp_path,
        platform_name="win32",
        _winreg_module=fake_reg,
    )
    assert "registry_key" not in installed
    assert fake_reg.values == {}
    assert (tmp_path / f"{NATIVE_HOST_NAME}.json").is_file()


def test_nix_flake_and_aur_pkgbuild_present_and_excluded_from_python_artifacts(tmp_path: Path) -> None:
    flake = (ROOT / "flake.nix").read_text(encoding="utf-8")
    pkgbuild = (ROOT / "packaging" / "aur" / "PKGBUILD").read_text(encoding="utf-8")
    assert "pkgs.ffmpeg" in flake and "licenses.asl20" in flake and "builtins.fromTOML" in flake
    assert "license=('Apache-2.0')" in pkgbuild
    assert "'ffmpeg'" in pkgbuild
    published = json.loads((ROOT / "docs" / "public_claims.json").read_text(encoding="utf-8"))["published_version"]
    assert f"pkgver={published}" in pkgbuild
    assert re.search(r"(?m)^sha256sums=\('[0-9a-f]{64}'\)$", pkgbuild) is not None
    if published == "2.5.2":
        assert "sha256sums=('5db00e681d201b5949f2d65a01c462fe681ccc07068e11e4ddd847d3d452f92d')" in pkgbuild

    import importlib.util
    import subprocess
    import sys

    out_dir = tmp_path / "dist"
    cmd = [sys.executable, "-m", "build", "--sdist", "--wheel", "--outdir", str(out_dir)]
    if importlib.util.find_spec("hatchling") is not None:
        cmd.append("--no-isolation")
    res = subprocess.run(
        cmd,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    for whl in out_dir.glob("*.whl"):
        with zipfile.ZipFile(whl) as zf:
            names = zf.namelist()
        assert not any(n.endswith(("flake.nix", "PKGBUILD")) for n in names)
    for sdist in out_dir.glob("*.tar.gz"):
        with tarfile.open(sdist, "r:gz") as tf:
            names = tf.getnames()
        assert not any(n.endswith(("flake.nix", "PKGBUILD")) for n in names)
