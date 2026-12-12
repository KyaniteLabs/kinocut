#!/usr/bin/env python3
"""Opt-in SHA-256 and license-pinned zero-shoot benchmark corpus fetcher.

Aborts immediately when ``KINOCUT_OFFLINE=1`` (fail-closed) and verifies exact
SHA-256 digests before materializing any asset into a local cache directory.
Never executed automatically by pytest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kinocut.bounded_process import run_bounded  # noqa: E402
from kinocut.offline import is_loopback_url, is_offline_mode  # noqa: E402

DEFAULT_MANIFEST = ROOT / "benchmarks" / "zero_shoot_manifest.json"
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_ASSET_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_VALID_SPLITS = frozenset({"dev", "heldout"})
_VALID_TIERS = frozenset({1, 2})
_FORBIDDEN_LICENSES = frozenset({"", "unknown", "proprietary", "none", "tbd"})


def _default_cache_dir() -> Path:
    data_dir = os.environ.get("KINOCUT_DATA_DIR", "").strip()
    base = Path(data_dir).expanduser() if data_dir else (Path.home() / ".cache" / "kinocut")
    return base / "benchmarks"


def validate_manifest(data: Any) -> list[dict[str, Any]]:
    """Validate ``benchmarks/zero_shoot_manifest.json`` against ZeroShootAsset rules."""
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("Manifest must be a JSON object with schema_version == 1")
    corpus_version = data.get("corpus_version")
    if not isinstance(corpus_version, str) or not corpus_version.strip():
        raise ValueError("Manifest missing non-empty corpus_version")
    assets = data.get("assets")
    if not isinstance(assets, list) or not assets:
        raise ValueError("Manifest must contain a non-empty assets list")

    seen_ids: set[str] = set()
    validated: list[dict[str, Any]] = []
    for idx, asset in enumerate(assets):
        if not isinstance(asset, dict):
            raise ValueError(f"Asset at index {idx} must be an object")
        asset_id = asset.get("asset_id")
        if not isinstance(asset_id, str) or not _SAFE_ASSET_ID_RE.match(asset_id):
            raise ValueError(f"Asset {idx} has invalid asset_id: {asset_id!r}")
        if asset_id in seen_ids:
            raise ValueError(f"Duplicate asset_id: {asset_id!r}")
        seen_ids.add(asset_id)

        if asset.get("corpus_version") != corpus_version:
            raise ValueError(f"{asset_id}: corpus_version mismatch")
        tier = asset.get("tier")
        if isinstance(tier, bool) or tier not in _VALID_TIERS:
            raise ValueError(f"{asset_id}: tier must be 1 or 2")
        split = asset.get("split")
        if split not in _VALID_SPLITS:
            raise ValueError(f"{asset_id}: split must be 'dev' or 'heldout'")

        source_url = asset.get("source_url")
        if not isinstance(source_url, str) or not source_url.strip():
            raise ValueError(f"{asset_id}: missing source_url")
        parsed = urllib.parse.urlsplit(source_url)
        if parsed.scheme != "https" and not is_loopback_url(source_url):
            raise ValueError(f"{asset_id}: source_url must use https or loopback http: {source_url!r}")

        license_id = asset.get("license_id")
        if not isinstance(license_id, str) or license_id.strip().lower() in _FORBIDDEN_LICENSES:
            raise ValueError(f"{asset_id}: missing explicit license_id")
        license_evidence = asset.get("license_evidence_url")
        if not isinstance(license_evidence, str) or not license_evidence.startswith("https://"):
            raise ValueError(f"{asset_id}: license_evidence_url must be https://")
        attribution = asset.get("attribution")
        if not isinstance(attribution, str) or not attribution.strip():
            raise ValueError(f"{asset_id}: missing attribution")

        sha256 = asset.get("sha256")
        if not isinstance(sha256, str) or not _HEX64_RE.match(sha256):
            raise ValueError(f"{asset_id}: sha256 must be 64 lowercase hex characters")

        source_range = asset.get("source_range")
        if source_range is not None and (
            not isinstance(source_range, list)
            or len(source_range) != 2
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in source_range)
            or source_range[0] < 0
            or source_range[1] <= source_range[0]
        ):
            raise ValueError(f"{asset_id}: invalid source_range {source_range!r}")

        stress_tags = asset.get("stress_tags")
        if (
            not isinstance(stress_tags, list)
            or not stress_tags
            or not all(isinstance(t, str) and t for t in stress_tags)
        ):
            raise ValueError(f"{asset_id}: stress_tags must be a non-empty list of strings")

        recipe = asset.get("generation_recipe")
        if tier == 2 and (not isinstance(recipe, dict) or not recipe):
            raise ValueError(f"{asset_id}: Tier 2 assets require a non-empty generation_recipe object")
        if tier == 1 and recipe is not None and not isinstance(recipe, dict):
            raise ValueError(f"{asset_id}: generation_recipe must be null or object")

        validated.append(asset)
    return validated


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject HTTP redirects to non-HTTPS / non-loopback destinations."""

    def redirect_request(self, req: urllib.request.Request, fp, code: int, msg: str, headers, newurl: str):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        parsed = urllib.parse.urlsplit(resolved)
        if parsed.scheme != "https" and not is_loopback_url(resolved):
            raise urllib.error.HTTPError(
                resolved,
                code,
                f"Blocked unsafe redirect target (must be https or loopback http): {resolved!r}",
                headers,
                fp,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download_verified(url: str, dest: Path, expected_sha256: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" and not is_loopback_url(url):
        raise ValueError(f"Unsafe benchmark URL (must be https or loopback http): {url!r}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(dest.parent), prefix=f".{dest.name}.", suffix=".part")
    tmp_path = Path(tmp_name)
    digest = hashlib.sha256()
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    try:
        with os.fdopen(fd, "wb") as out, opener.open(url, timeout=60) as resp:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
        actual = digest.hexdigest()
        if actual != expected_sha256:
            raise ValueError(f"SHA-256 mismatch for {dest.name}: expected {expected_sha256}, got {actual}")
        os.replace(tmp_path, dest)
        return actual
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _generate_tier2_asset(asset: dict[str, Any], dest: Path, *, duration_override: float | None = None) -> str:
    """Deterministically materialize a Tier-2 synthetic benchmark clip locally via FFmpeg lavfi."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required for --generate-tier2")
    recipe = asset.get("generation_recipe") or {}
    seed = int(recipe.get("seed") or 0)
    resolution = str(recipe.get("resolution") or "1920x1080")
    if not re.fullmatch(r"\d{2,4}x\d{2,4}", resolution):
        raise ValueError(f"Invalid Tier-2 resolution: {resolution!r}")
    fps = int(recipe.get("fps") or 30)
    if fps <= 0 or fps > 120:
        raise ValueError(f"Invalid Tier-2 fps: {fps!r}")
    source_range = asset.get("source_range") or [0.0, 5.0]
    duration = (
        float(duration_override)
        if duration_override is not None
        else max(1.0, float(source_range[1]) - float(source_range[0]))
    )
    freq = 220 + (seed % 440)
    kind = str(recipe.get("kind") or "lavfi")
    vf = (
        "drawbox=x='(iw-180)/2':y='ih*0.2':w=180:h=260:color=white@0.85:t=fill"
        if kind == "tts_and_lavfi_composite"
        else "drawbox=x=40:y='ih*0.75':w='iw-80':h=120:color=yellow@0.6:t=fill"
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(dest.parent), prefix=f".{dest.name}.", suffix=".mp4")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        proc = run_bounded(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-fflags",
                "+bitexact",
                "-f",
                "lavfi",
                "-i",
                f"testsrc2=size={resolution}:rate={fps}:duration={duration:.3f}",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={freq}:sample_rate=48000:duration={duration:.3f}",
                "-vf",
                vf,
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-flags:v",
                "+bitexact",
                "-flags:a",
                "+bitexact",
                "-movflags",
                "+faststart",
                "-shortest",
                str(tmp_path),
            ],
            timeout=120,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg Tier-2 generation failed: {proc.stderr or proc.stdout}")
        os.replace(tmp_path, dest)
        return _sha256_file(dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST, help="Path to zero_shoot_manifest.json")
    parser.add_argument("--cache-dir", type=Path, default=_default_cache_dir(), help="Local gitignored cache directory")
    parser.add_argument("--verify-sha256", action="store_true", help="Enforce SHA-256 verification (always enforced)")
    parser.add_argument("--tier", type=int, choices=[1, 2], default=None, help="Filter by tier")
    parser.add_argument("--split", choices=["dev", "heldout"], default=None, help="Filter by split")
    parser.add_argument("--asset-id", default=None, help="Fetch only a single asset_id")
    parser.add_argument("--validate-only", action="store_true", help="Validate manifest schema only without network")
    parser.add_argument(
        "--generate-tier2",
        action="store_true",
        help="Deterministically generate Tier-2 synthetic lavfi assets locally without network access",
    )
    parser.add_argument(
        "--tier2-duration",
        type=float,
        default=None,
        help="Optional duration override in seconds for --generate-tier2",
    )
    args = parser.parse_args(argv)

    manifest_data = json.loads(args.manifest.read_text(encoding="utf-8"))
    assets = validate_manifest(manifest_data)
    if args.validate_only:
        print(f"Manifest valid: {len(assets)} assets (corpus_version={manifest_data['corpus_version']})")
        return 0

    if not args.generate_tier2 and is_offline_mode():
        print(
            "ERROR: KINOCUT_OFFLINE is enabled; refusing network benchmark corpus fetch.",
            file=sys.stderr,
        )
        return 2

    selected = [
        asset
        for asset in assets
        if (args.tier is None or asset["tier"] == args.tier)
        and (args.split is None or asset["split"] == args.split)
        and (args.asset_id is None or asset["asset_id"] == args.asset_id)
        and (not args.generate_tier2 or asset["tier"] == 2)
    ]
    if not selected:
        print("ERROR: No matching assets found in manifest.", file=sys.stderr)
        return 1

    cache_dir = args.cache_dir.expanduser().resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    receipts: list[dict[str, Any]] = []
    for asset in selected:
        if args.generate_tier2:
            dest = cache_dir / f"{asset['asset_id']}.mp4"
            try:
                actual_sha = _generate_tier2_asset(asset, dest, duration_override=args.tier2_duration)
            except Exception as exc:
                print(f"ERROR: Failed generating Tier-2 {asset['asset_id']}: {exc}", file=sys.stderr)
                return 1
            receipts.append(
                {
                    "asset_id": asset["asset_id"],
                    "tier": asset["tier"],
                    "split": asset["split"],
                    "license_id": asset["license_id"],
                    "sha256": actual_sha,
                    "path": str(dest),
                    "status": "generated_local",
                }
            )
            continue

        dest = cache_dir / asset["asset_id"]
        expected = asset["sha256"]
        if dest.is_file():
            actual = _sha256_file(dest)
            if actual != expected:
                print(
                    f"ERROR: Cached asset {asset['asset_id']} failed SHA-256 check "
                    f"(expected {expected}, got {actual}).",
                    file=sys.stderr,
                )
                return 1
            status = "cached_verified"
        else:
            try:
                _download_verified(asset["source_url"], dest, expected)
            except Exception as exc:
                print(f"ERROR: Failed fetching {asset['asset_id']}: {exc}", file=sys.stderr)
                return 1
            status = "downloaded_verified"
        receipts.append(
            {
                "asset_id": asset["asset_id"],
                "tier": asset["tier"],
                "split": asset["split"],
                "license_id": asset["license_id"],
                "sha256": expected,
                "path": str(dest),
                "status": status,
            }
        )

    receipt_path = cache_dir / "corpus_receipt.json"
    receipt_path.write_text(
        json.dumps({"corpus_version": manifest_data["corpus_version"], "assets": receipts}, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Materialized {len(receipts)} verified benchmark asset(s) into {cache_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
