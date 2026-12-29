#!/usr/bin/env python3
"""Verify that the local test environment agrees with CI before running the full suite.

Catches the exact mistakes that wasted full-suite runs during the 2.5.1 release:
- Running pytest from a venv whose editable install points at another worktree or
  carries stale package metadata (e.g. ``2.5.0`` metadata while testing a ``2.5.1`` tree).
- Running a different ``ruff`` or ``pyright`` version than ``.github/workflows/ci.yml``.
- Missing dev extras (``pytest-xdist``, ``build``, ``httpx``) or missing ``ffmpeg``/``ffprobe``.
- Writing to the user's real home data directory instead of an isolated temp dir.

Exit codes:
  0  Environment matches CI contract.
  1  One or more hard mismatches found (fix before running a 6-minute full suite).
"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str
    advisory: bool = False


def parse_ci_tool_pins(ci_text: str) -> dict[str, str]:
    """Extract exact pinned tool versions (ruff, pyright) from ``.github/workflows/ci.yml``."""
    pins: dict[str, str] = {}
    ruff_matches = set(re.findall(r"ruff==(\d+\.\d+\.\d+)", ci_text))
    if len(ruff_matches) == 1:
        pins["ruff"] = next(iter(ruff_matches))
    elif len(ruff_matches) > 1:
        pins["ruff"] = f"CONFLICT:{sorted(ruff_matches)}"
    pyright_matches = set(re.findall(r"pyright==(\d+\.\d+\.\d+)", ci_text))
    if len(pyright_matches) == 1:
        pins["pyright"] = next(iter(pyright_matches))
    elif len(pyright_matches) > 1:
        pins["pyright"] = f"CONFLICT:{sorted(pyright_matches)}"
    return pins


def parse_pyproject_dev_pins(pyproject_text: str) -> dict[str, tuple[str, str]]:
    """Extract ``(operator, version)`` for ruff and pyright from ``pyproject.toml`` dev extras."""
    data = tomllib.loads(pyproject_text)
    dev = data.get("project", {}).get("optional-dependencies", {}).get("dev", [])
    pins: dict[str, tuple[str, str]] = {}
    for spec in dev:
        match = re.match(r"^\s*(ruff|pyright)\s*(==|>=)\s*(\d+\.\d+\.\d+)\s*$", spec)
        if match:
            pins[match.group(1)] = (match.group(2), match.group(3))
    return pins


def _tool_version(binary: str) -> str | None:
    exe = shutil.which(binary, path=str(Path(sys.executable).parent)) or shutil.which(binary)
    if not exe:
        return None
    result = subprocess.run([exe, "--version"], capture_output=True, text=True, check=False, timeout=15)
    if result.returncode != 0:
        return None
    match = re.search(r"(\d+\.\d+\.\d+)", result.stdout + result.stderr)
    return match.group(1) if match else None


def run_checks(root: Path = ROOT, *, require_isolated_home: bool = False) -> list[CheckResult]:
    results: list[CheckResult] = []
    pyproject_path = root / "pyproject.toml"
    ci_path = root / ".github" / "workflows" / "ci.yml"
    pyproject_text = pyproject_path.read_text(encoding="utf-8")
    expected_version = tomllib.loads(pyproject_text)["project"]["version"]

    # 1. Python version floor (3.11+ required; 3.14 is CI primary).
    py_ver = sys.version_info[:2]
    results.append(
        CheckResult(
            "python-floor",
            py_ver >= (3, 11),
            f"Python {py_ver[0]}.{py_ver[1]} (requires >=3.11; CI primary is 3.14)",
        )
    )

    # 2. `import kinocut` resolves inside this exact checkout root, not another worktree or site-packages.
    try:
        kinocut = importlib.import_module("kinocut")
        resolved_pkg = Path(kinocut.__file__ or "").resolve()
        resolved_root = root.resolve()
        inside_root = resolved_root in resolved_pkg.parents
        results.append(
            CheckResult(
                "kinocut-import-root",
                inside_root,
                f"kinocut imported from {resolved_pkg} (checkout root {resolved_root})",
            )
        )
        results.append(
            CheckResult(
                "kinocut-dunder-version",
                getattr(kinocut, "__version__", None) == expected_version,
                f"kinocut.__version__={getattr(kinocut, '__version__', None)!r}, pyproject={expected_version!r}",
            )
        )
    except Exception as exc:
        results.append(CheckResult("kinocut-import-root", False, f"import kinocut failed: {exc}"))

    # 3. Installed distribution metadata agrees with pyproject.toml (catches stale editable installs).
    try:
        dist_ver = importlib.metadata.version("kinocut")
        results.append(
            CheckResult(
                "installed-metadata-version",
                dist_ver == expected_version,
                f"importlib.metadata.version('kinocut')={dist_ver!r}, pyproject={expected_version!r} "
                "(re-run `pip install --no-deps -e .` if stale)",
            )
        )
    except importlib.metadata.PackageNotFoundError:
        results.append(
            CheckResult(
                "installed-metadata-version",
                False,
                "kinocut distribution metadata not installed in this venv (run `pip install -e '.[dev]'`)",
            )
        )

    # 4. Required dev test modules present (CI installs `.[dev]`).
    missing_mods = [
        mod
        for mod in ("pytest", "xdist", "pytest_asyncio", "yaml", "build", "httpx")
        if importlib.util.find_spec(mod) is None
    ]
    results.append(
        CheckResult(
            "dev-dependencies",
            not missing_mods,
            "all CI dev dependencies importable" if not missing_mods else f"missing: {', '.join(missing_mods)}",
        )
    )

    # 5. ruff and pyright installed versions agree with ci.yml pins.
    if ci_path.is_file():
        ci_pins = parse_ci_tool_pins(ci_path.read_text(encoding="utf-8"))
        for tool in ("ruff", "pyright"):
            pinned = ci_pins.get(tool)
            installed = _tool_version(tool)
            ok = bool(pinned and not pinned.startswith("CONFLICT:") and installed == pinned)
            results.append(
                CheckResult(
                    f"{tool}-version-matches-ci",
                    ok,
                    f"installed {tool}={installed!r}, ci.yml pins {pinned!r}",
                )
            )

    # 6. FFmpeg and ffprobe available on PATH.
    for tool in ("ffmpeg", "ffprobe"):
        path = shutil.which(tool)
        results.append(
            CheckResult(
                f"{tool}-on-path",
                path is not None,
                f"{tool} -> {path}" if path else f"{tool} not found on PATH",
            )
        )

    # 7. Isolated KINOCUT_DATA_DIR / KINOCUT_STATE_DIR check (advisory unless --require-isolated-home).
    home = Path.home().resolve()
    for var in ("KINOCUT_DATA_DIR", "KINOCUT_STATE_DIR"):
        raw = os.environ.get(var)
        isolated = bool(raw) and not str(Path(raw).resolve()).startswith(str(home))
        results.append(
            CheckResult(
                f"env-{var.lower()}",
                isolated or not require_isolated_home,
                f"{var}={raw!r}" if raw else f"{var} unset (tests/conftest isolates STATE_DIR only)",
                advisory=not require_isolated_home,
            )
        )

    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--require-isolated-home", action="store_true")
    args = parser.parse_args(argv)

    results = run_checks(args.root, require_isolated_home=args.require_isolated_home)
    hard_failures = [item for item in results if not item.ok and not item.advisory]
    for item in results:
        tag = "PASS" if item.ok else ("WARN" if item.advisory else "FAIL")
        print(f"{tag:4s} {item.name}: {item.detail}")
    if hard_failures:
        print(
            f"\nEnvironment mismatch ({len(hard_failures)} failure(s)): "
            "fix the venv before running the full suite (or pass --skip-env-check to override).",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
