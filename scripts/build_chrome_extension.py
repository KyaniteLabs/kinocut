#!/usr/bin/env python3
"""Build a deterministic, unpacked- and CWS-ready ZIP for Kinocut Chrome Companion.

Only runtime extension files are packaged; unit tests, READMEs, dotfiles, and
temporary artifacts are excluded. The manifest version must match pyproject.toml.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHROME_DIR = ROOT / "extensions" / "chrome"
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)

RUNTIME_FILES = (
    "manifest.json",
    "background.js",
    "popup.html",
    "popup.css",
    "popup.js",
    "popup_logic.js",
    "fonts/OFL-NOTICES.txt",
)


def _runtime_members(chrome_dir: Path) -> list[Path]:
    members: list[Path] = []
    for rel in RUNTIME_FILES:
        path = chrome_dir / rel
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"missing or invalid runtime file: {rel}")
        members.append(path)
    for pattern in ("icons/*.png", "fonts/*.woff2"):
        found = sorted(p for p in chrome_dir.glob(pattern) if p.is_file() and not p.is_symlink())
        if not found:
            raise ValueError(f"no runtime assets matched {pattern}")
        members.extend(found)
    return sorted(members, key=lambda p: p.relative_to(chrome_dir).as_posix())


def _project_version(root: Path) -> str:
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    version = str(data["project"]["version"])
    if not version:
        raise ValueError("pyproject.toml missing project.version")
    return version


def build_extension(
    *,
    root: Path = ROOT,
    output_dir: Path,
    expect_version: str | None = None,
    latest_alias: bool = False,
) -> tuple[Path, Path]:
    chrome_dir = root / "extensions" / "chrome"
    project_version = _project_version(root)
    manifest = json.loads((chrome_dir / "manifest.json").read_text(encoding="utf-8"))
    manifest_version = str(manifest.get("version", ""))
    if manifest_version != project_version:
        raise ValueError(
            f"extensions/chrome/manifest.json version {manifest_version!r} "
            f"does not match pyproject.toml version {project_version!r}"
        )
    if expect_version is not None and manifest_version != expect_version:
        raise ValueError(f"expected Chrome extension version {expect_version!r}, got {manifest_version!r}")

    output_dir.mkdir(parents=True, exist_ok=True)
    archive = output_dir / f"kinocut-chrome-companion-{manifest_version}.zip"
    digest_file = output_dir / f"kinocut-chrome-companion-{manifest_version}.zip.sha256"

    members = _runtime_members(chrome_dir)
    with zipfile.ZipFile(archive, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in members:
            arcname = path.relative_to(chrome_dir).as_posix()
            info = zipfile.ZipInfo(filename=arcname, date_time=FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, path.read_bytes())

    sha256 = hashlib.sha256(archive.read_bytes()).hexdigest()
    digest_file.write_text(f"{sha256}  {archive.name}\n", encoding="utf-8")
    if latest_alias:
        latest_archive = output_dir / "kinocut-chrome-companion-latest.zip"
        latest_digest = output_dir / "kinocut-chrome-companion-latest.zip.sha256"
        latest_meta = output_dir / "latest.json"
        shutil.copy2(archive, latest_archive)
        latest_digest.write_text(f"{sha256}  {latest_archive.name}\n", encoding="utf-8")
        latest_meta.write_text(
            json.dumps({"version": manifest_version, "sha256": sha256}, indent=2) + "\n", encoding="utf-8"
        )
    return archive, digest_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT, help="Repository root")
    parser.add_argument("--output-dir", type=Path, required=True, help="Output directory")
    parser.add_argument("--expect-version", help="Assert exact manifest/project version")
    parser.add_argument(
        "--latest-alias",
        action="store_true",
        help="Also write kinocut-chrome-companion-latest.zip and its .sha256 file",
    )
    args = parser.parse_args(argv)
    try:
        archive, digest_file = build_extension(
            root=args.root.resolve(),
            output_dir=args.output_dir.resolve(),
            expect_version=args.expect_version,
            latest_alias=args.latest_alias,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Built {archive}")
    print(f"Digest {digest_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
