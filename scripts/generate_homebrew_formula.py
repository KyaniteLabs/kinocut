#!/usr/bin/env python3
"""Generate the KyaniteLabs Homebrew tap formula (Formula/kinocut.rb)."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _project_version(root: Path) -> str:
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def _sha256_from_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_from_pypi(version: str) -> tuple[str, str]:
    url = f"https://pypi.org/pypi/kinocut/{version}/json"
    req = urllib.request.Request(url, headers={"User-Agent": "kinocut-homebrew-formula"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    for entry in payload.get("urls", []):
        if entry.get("packagetype") == "sdist":
            return str(entry["url"]), str(entry["digests"]["sha256"])
    raise ValueError(f"PyPI has no sdist for kinocut=={version}")


def render_formula(*, version: str, sha256: str, url: str | None = None) -> str:
    if not VERSION_RE.fullmatch(version):
        raise ValueError(f"invalid version {version!r}; expected X.Y.Z")
    if not SHA256_RE.fullmatch(sha256):
        raise ValueError(f"invalid sha256 {sha256!r}; expected 64 lowercase hex chars")
    sdist_url = url or f"https://files.pythonhosted.org/packages/source/k/kinocut/kinocut-{version}.tar.gz"
    return f"""class Kinocut < Formula
  desc "Guardrailed local video editing CLI and MCP server for AI agents"
  homepage "https://kinocut.dev/"
  url "{sdist_url}"
  sha256 "{sha256}"
  license "Apache-2.0"

  depends_on "ffmpeg"
  depends_on "uv"

  def install
    libexec.install "pyproject.toml", "README.md", "LICENSE"

    %w[kino kinocut mcp-video].each do |cmd|
      (bin/cmd).write <<~EOS
        #!/bin/sh
        exec "#{{formula_opt_bin("uv")}}/uvx" --from "kinocut==#{{version}}" #{{cmd}} "$@"
      EOS
      chmod 0755, bin/cmd
    end
  end

  test do
    %w[kino kinocut mcp-video].each do |cmd|
      content = (bin/cmd).read
      assert_match "kinocut==#{{version}}", content
    end
    assert_match %Q(version = "#{{version}}"), (libexec/"pyproject.toml").read
    assert_match "uv", shell_output("#{{formula_opt_bin("uv")}}/uv --version")
    assert_match "ffmpeg version", shell_output("#{{formula_opt_bin("ffmpeg")}}/ffmpeg -version")
  end
end
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT, help="Repository root")
    parser.add_argument("--version", help="Override version (defaults to pyproject.toml)")
    parser.add_argument("--url", help="Explicit sdist URL (overrides default PyPI source URL)")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--sdist", type=Path, help="Compute SHA-256 from a local sdist archive")
    source.add_argument("--sha256", help="Explicit 64-hex lowercase sdist SHA-256")
    source.add_argument("--from-pypi", action="store_true", help="Fetch sdist URL and SHA-256 from PyPI")
    parser.add_argument("--output", type=Path, required=True, help="Output Ruby formula path")
    args = parser.parse_args(argv)

    try:
        version = args.version or _project_version(args.root.resolve())
        url: str | None = args.url
        if args.sdist is not None:
            sha256 = _sha256_from_file(args.sdist.resolve())
        elif args.sha256 is not None:
            sha256 = args.sha256.strip().lower()
        else:
            url, sha256 = _sha256_from_pypi(version)
        formula = render_formula(version=version, sha256=sha256, url=url)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(formula, encoding="utf-8")
    print(f"Wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
