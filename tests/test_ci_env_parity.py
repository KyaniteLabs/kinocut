"""CI and local development environment parity guards.

Catches tool-pin drift between ``pyproject.toml`` and ``.github/workflows/ci.yml``
(such as ``pyright==1.1.414`` in ``pyproject.toml`` vs ``pyright==1.1.408`` in ``ci.yml``),
ensures ``ffmpeg-matrix`` covers every frame-cut and stream-clock regression module, and
verifies that ``scripts/check_dev_env.py`` fails closed on stale editable metadata.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CI_YML = ROOT / ".github" / "workflows" / "ci.yml"
PYPROJECT = ROOT / "pyproject.toml"


def _load_env_checker():
    spec = importlib.util.spec_from_file_location("check_dev_env", ROOT / "scripts" / "check_dev_env.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_pyproject_and_ci_pin_the_same_pyright_and_ruff_versions() -> None:
    """`pip install -e '.[dev]'` must reproduce CI's exact lint and type-check versions."""
    checker = _load_env_checker()
    ci_pins = checker.parse_ci_tool_pins(CI_YML.read_text(encoding="utf-8"))
    dev_pins = checker.parse_pyproject_dev_pins(PYPROJECT.read_text(encoding="utf-8"))

    assert "pyright" in ci_pins and not ci_pins["pyright"].startswith("CONFLICT:"), ci_pins
    assert "pyright" in dev_pins, "pyproject.toml dev extras must pin pyright"
    op, pyproject_pyright = dev_pins["pyright"]
    assert op == "==", f"pyproject.toml must exact-pin pyright (found {op}{pyproject_pyright})"
    assert pyproject_pyright == ci_pins["pyright"], (
        f"pyright version drift: pyproject.toml pins {pyproject_pyright} but ci.yml pins {ci_pins['pyright']}"
    )

    assert "ruff" in ci_pins and not ci_pins["ruff"].startswith("CONFLICT:"), ci_pins
    assert "ruff" in dev_pins, "pyproject.toml dev extras must declare ruff"
    _, pyproject_ruff = dev_pins["ruff"]
    assert pyproject_ruff == ci_pins["ruff"], (
        f"ruff version drift: pyproject.toml floor is {pyproject_ruff} but ci.yml pins {ci_pins['ruff']}"
    )


def test_ffmpeg_matrix_runs_every_frame_cut_and_stream_clock_suite() -> None:
    """All frame-cut and stream-clock tests must execute across FFmpeg 6, 7, 8 and 9 on every code PR."""
    workflow = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))
    matrix_job = workflow["jobs"]["ffmpeg-matrix"]
    pytest_runs = [str(step.get("run", "")) for step in matrix_job["steps"] if "pytest" in str(step.get("run", ""))]
    assert len(pytest_runs) == 1, "expected one pytest command in ffmpeg-matrix"
    cmd = pytest_runs[0]
    required_files = (
        "tests/conversation/test_engine_frame_cut.py",
        "tests/conversation/test_engine_frame_cut_exactness.py",
        "tests/test_frame_cut_bounded_probe.py",
        "tests/test_frame_cut_bound_sweeps.py",
        "tests/test_frame_cut_preroll_origin.py",
        "tests/test_frame_cut_split_window.py",
        "tests/test_frame_cut_head_read_edges.py",
        "tests/test_frame_cut_leading_pictures.py",
        "tests/test_stream_clock_edges.py",
    )
    missing = [path for path in required_files if path not in cmd]
    assert missing == [], f"ci.yml ffmpeg-matrix is missing frame-cut suites: {missing}"


def test_check_dev_env_flags_stale_installed_metadata(monkeypatch) -> None:
    """A venv carrying 2.5.0 metadata while testing a 2.5.1 checkout must fail preflight."""
    checker = _load_env_checker()
    monkeypatch.setattr(importlib.metadata, "version", lambda pkg: "0.0.0-stale" if pkg == "kinocut" else "1.0.0")
    results = {item.name: item for item in checker.run_checks(ROOT)}
    assert results["installed-metadata-version"].ok is False
    assert "0.0.0-stale" in results["installed-metadata-version"].detail
