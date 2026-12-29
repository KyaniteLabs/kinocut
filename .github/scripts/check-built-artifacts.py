#!/usr/bin/env python3
"""Fail if built release artifacts contain forbidden repo surface paths,
omit the license text Apache-2.0 §4(a) requires, omit PEP 561 ``py.typed``
markers, or ship stale ``kinocut==`` / ``mcp-video==`` pins."""

from __future__ import annotations

import argparse
import re
import tarfile
import zipfile
from pathlib import Path

FORBIDDEN_SUBSTRINGS = (
    "/.github/",
    "/.git/",
    "/.playwright-mcp/",
    "/.pytest_cache/",
    "/.ruff_cache/",
    "/.stitch/",
    "/__pycache__/",
    "/demo/",
    "/docs/",
    "/dogfood_artifacts/",
    "/explainer-video/",
    "/examples/",
    "/manual/",
    "/out/",
)

FORBIDDEN_SUFFIXES = (
    "/.coverage",
    "/.git",
    "/index.html",
    "/og-social-preview.png",
    "/uv.lock",
    ".mp3",
    ".mp4",
    ".mov",
    ".wav",
    ".webm",
    "/test_comprehensive.py",
    "/test_real_video.py",
)

_PIN_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])(?P<dist>kinocut|mcp-video)(?:\[[a-z0-9,-]+\])?==(?P<ver>\d+\.\d+\.\d+(?:[a-zA-Z0-9.+-]*)?)"
)
_TEXT_SUFFIXES = (".md", ".txt", ".json", ".toml", ".yaml", ".yml", ".cfg")
_HISTORICAL_LINE_RE = re.compile(
    r"first shipped|published \d{4}-\d{2}-\d{2}|older than|baseline|prior |previous |historical|before \d+\.\d+",
    re.IGNORECASE,
)


def _archive_members(artifact: Path) -> list[str]:
    if artifact.suffix == ".whl":
        with zipfile.ZipFile(artifact) as zf:
            return zf.namelist()
    if artifact.suffixes[-2:] == [".tar", ".gz"]:
        with tarfile.open(artifact, "r:gz") as tf:
            return [m.name for m in tf.getmembers() if m.isfile()]
    raise ValueError(f"Unsupported artifact type: {artifact}")


def _read_member(artifact: Path, name: str) -> str:
    if artifact.suffix == ".whl":
        with zipfile.ZipFile(artifact) as zf:
            return zf.read(name).decode("utf-8", errors="replace")
    if artifact.suffixes[-2:] == [".tar", ".gz"]:
        with tarfile.open(artifact, "r:gz") as tf:
            extracted = tf.extractfile(name)
            return extracted.read().decode("utf-8", errors="replace") if extracted else ""
    raise ValueError(f"Unsupported artifact type: {artifact}")


def _expected_versions(artifact: Path) -> dict[str, str]:
    """Derive the expected ``kinocut`` / ``mcp-video`` pins from the artifact itself."""
    name = artifact.name
    if name.startswith("kinocut-"):
        match = re.match(r"^kinocut-(\d+\.\d+\.\d+)", name)
        return {"kinocut": match.group(1)} if match else {}
    if name.startswith("mcp_video-"):
        match = re.match(r"^mcp_video-(\d+\.\d+\.\d+)", name)
        expected: dict[str, str] = {"mcp-video": match.group(1)} if match else {}
        for member in _archive_members(artifact):
            base = member.rsplit("/", 1)[-1]
            if base in ("METADATA", "PKG-INFO"):
                text = _read_member(artifact, member)
                req = re.search(r"(?m)^Requires-Dist:\s*kinocut(?:\[[^\]]+\])?==(\d+\.\d+\.\d+)", text)
                if req:
                    expected["kinocut"] = req.group(1)
                break
        return expected
    return {}


def find_offenders(artifact: Path) -> list[str]:
    offenders = []
    for name in _archive_members(artifact):
        normalized = f"/{name.lstrip('/')}"
        if any(fragment in normalized for fragment in FORBIDDEN_SUBSTRINGS) or any(
            normalized.endswith(suffix) for suffix in FORBIDDEN_SUFFIXES
        ):
            offenders.append(name)
    return offenders


def ships_license_text(artifact: Path) -> bool:
    """Apache-2.0 §4(a): wheels carry the license in <pkg>.dist-info/licenses/,
    sdists at the top level of the archive root."""
    names = _archive_members(artifact)
    if any(name.endswith(".dist-info/licenses/LICENSE") for name in names):
        return True
    return bool(names) and f"{names[0].split('/', 1)[0]}/LICENSE" in names


def find_missing_required(artifact: Path) -> list[str]:
    """Require PEP 561 ``py.typed`` markers inside ``kinocut`` wheels."""
    if not (artifact.name.startswith("kinocut-") and artifact.suffix == ".whl"):
        return []
    names = set(_archive_members(artifact))
    return [marker for marker in ("kinocut/py.typed", "kinocut_sound/py.typed") if marker not in names]


def find_stale_pins(
    artifact: Path,
    *,
    expected_version: dict[str, str] | None = None,
) -> list[str]:
    """Detect shipped markdown/METADATA/text files pinning an outdated version."""
    expected = expected_version if expected_version is not None else _expected_versions(artifact)
    if not expected:
        return []
    stale: list[str] = []
    for member in _archive_members(artifact):
        lower = member.lower()
        base = member.rsplit("/", 1)[-1]
        if base in ("CHANGELOG.md", "VERIFICATION.md") or "/docs/status/" in lower or "/release-notes" in lower:
            continue
        if not (base in ("METADATA", "PKG-INFO") or lower.endswith(_TEXT_SUFFIXES)):
            continue
        text = _read_member(artifact, member)
        for lineno, line in enumerate(text.splitlines(), 1):
            if _HISTORICAL_LINE_RE.search(line):
                continue
            for match in _PIN_RE.finditer(line):
                dist, found = match.group("dist"), match.group("ver")
                want = expected.get(dist)
                if want and found != want:
                    stale.append(f"{member}:{lineno}: pins {dist}=={found}, expected {want}")
    return stale


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("artifact_dir", nargs="?", default="dist")
    args = parser.parse_args()

    artifact_dir = Path(args.artifact_dir)
    artifacts = sorted(artifact_dir.glob("*.whl")) + sorted(artifact_dir.glob("*.tar.gz"))
    if not artifacts:
        raise SystemExit(f"No wheel or sdist artifacts found in {artifact_dir}")

    failed = False
    for artifact in artifacts:
        offenders = find_offenders(artifact)
        unlicensed = not ships_license_text(artifact)
        missing_req = find_missing_required(artifact)
        stale_pins = find_stale_pins(artifact)
        if offenders or unlicensed or missing_req or stale_pins:
            failed = True
            print(f"{artifact.name}: artifact checks failed")
            for offender in offenders:
                print(f"- forbidden: {offender}")
            if unlicensed:
                print("- LICENSE (Apache-2.0 §4(a) requires the license copy to accompany the distribution)")
            for req in missing_req:
                print(f"- missing required: {req}")
            for pin in stale_pins:
                print(f"- stale pin: {pin}")
        else:
            print(f"{artifact.name}: clean")

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
