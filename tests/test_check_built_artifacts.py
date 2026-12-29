"""Unit tests for .github/scripts/check-built-artifacts.py."""

from __future__ import annotations

import importlib.util
import io
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "check_built_artifacts", ROOT / ".github" / "scripts" / "check-built-artifacts.py"
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def _write_wheel(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return path


def test_clean_kinocut_wheel_passes(tmp_path: Path) -> None:
    whl = _write_wheel(
        tmp_path / "kinocut-2.5.1-py3-none-any.whl",
        {
            "kinocut/__init__.py": '__version__ = "2.5.1"\n',
            "kinocut/py.typed": "",
            "kinocut_sound/py.typed": "",
            "kinocut/skills/kinocut/SKILL.md": 'pip install "kinocut[object-matte]"\n',
            "kinocut-2.5.1.dist-info/licenses/LICENSE": "Apache-2.0\n",
        },
    )
    assert MOD.find_offenders(whl) == []
    assert MOD.ships_license_text(whl) is True
    assert MOD.find_missing_required(whl) == []
    assert MOD.find_stale_pins(whl) == []


def test_missing_py_typed_and_stale_skill_pin_fail(tmp_path: Path) -> None:
    whl = _write_wheel(
        tmp_path / "kinocut-2.5.1-py3-none-any.whl",
        {
            "kinocut/__init__.py": '__version__ = "2.5.1"\n',
            "kinocut/skills/kinocut/SKILL.md": 'pip install "kinocut[object-matte]==2.5.0"\n',
            "kinocut-2.5.1.dist-info/licenses/LICENSE": "Apache-2.0\n",
        },
    )
    assert MOD.find_missing_required(whl) == ["kinocut/py.typed", "kinocut_sound/py.typed"]
    stale = MOD.find_stale_pins(whl)
    assert len(stale) == 1 and "2.5.0" in stale[0]


def test_mcp_video_shim_stale_metadata_pin_fails(tmp_path: Path) -> None:
    whl = _write_wheel(
        tmp_path / "mcp_video-1.6.29-py3-none-any.whl",
        {
            "mcp_video-1.6.29.dist-info/METADATA": (
                "Metadata-Version: 2.3\n"
                "Name: mcp-video\n"
                "Version: 1.6.29\n"
                "Requires-Dist: kinocut==2.5.1\n\n"
                "pip install kinocut==2.5.0\n"
                "pip install mcp-video==1.6.28\n"
            ),
            "mcp_video-1.6.29.dist-info/licenses/LICENSE": "Apache-2.0\n",
        },
    )
    stale = MOD.find_stale_pins(whl)
    assert any("kinocut==2.5.0" in item for item in stale)
    assert any("mcp-video==1.6.28" in item for item in stale)


def test_kinocut_sdist_allows_published_only_on_live_repo_surfaces(tmp_path: Path) -> None:
    sdist = tmp_path / "kinocut-2.5.2.tar.gz"
    members = {
        "kinocut-2.5.2/README.md": "pip install kinocut==2.5.1\npip install kinocut==2.5.0\n",
        "kinocut-2.5.2/plugins/kinocut/README.md": "pip install kinocut==2.5.1\n",
        "kinocut-2.5.2/skills/kinocut/SKILL.md": "pip install kinocut==2.5.1\n",
        "kinocut-2.5.2/PKG-INFO": "Name: kinocut\nVersion: 2.5.2\n\npip install kinocut==2.5.1\n",
        "kinocut-2.5.2/LICENSE": "Apache-2.0\n",
    }
    with tarfile.open(sdist, "w:gz") as tf:
        for name, content in members.items():
            raw = content.encode("utf-8")
            info = tarfile.TarInfo(name=name)
            info.size = len(raw)
            tf.addfile(info, io.BytesIO(raw))
    stale = MOD.find_stale_pins(sdist, published_version="2.5.1")
    assert any("README.md:2: pins kinocut==2.5.0" in item for item in stale)
    assert not any("README.md:1:" in item for item in stale)
    assert not any("plugins/kinocut/README.md" in item for item in stale)
    assert any("skills/kinocut/SKILL.md:1: pins kinocut==2.5.1" in item for item in stale)
    assert any("PKG-INFO:4: pins kinocut==2.5.1" in item for item in stale)
