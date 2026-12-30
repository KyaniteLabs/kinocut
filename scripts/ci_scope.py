"""Classify changed paths for the CI change-detection job.

The single source of truth for which pathnames count as ``code`` (run the test
matrix) and ``docker`` (rebuild the image). ``.github/workflows/ci.yml`` feeds
the ``git diff --name-only -z`` stream here instead of re-implementing the rules
in bash, so the two can no longer drift.

    git diff --name-only -z BASE HEAD | python3 scripts/ci_scope.py --github-output "$GITHUB_OUTPUT"

Anything unlisted classifies as code (fail open to testing). Empty input
classifies as code as well. ``is_docs_meta_only`` keeps the older stdin/boolean
contract used by ad-hoc checks: every path must match a docs/meta pattern.
"""

import argparse
import fnmatch
import sys

SAFE_SKIP = (
    "docs/*",
    "*.md",
    "LICENSE",
    "LICENSE.*",
    ".gitignore",
    ".editorconfig",
    ".gitattributes",
    "robots.txt",
    "sitemap.xml",
    "og-social-preview.png",
)

#: Pathnames whose change requires the Python/FFmpeg test matrix.
CODE_GLOBS = (
    "kinocut/*",
    "kinocut_sound/*",
    "plugins/*",
    "tests/*",
    "qa/*",
    "scripts/*",
    "workflows/05-confidence-baseline/*",
    "docs/public_claims.json",
    "README.md",
    "README-PYPI.md",
    "llms.txt",
    "server.json",
    "mcpb/*",
    "npm/*",
    "compat/*",
    "mcp_video.py",
    "pyproject.toml",
    "uv.lock",
    "Dockerfile",
    "Dockerfile.ci",
    ".github/workflows/*",
    ".github/scripts/*",
    ".github/actions/*",
    ".forgejo/*",
    # Tests read and pin these, so a change to one can break the suite without touching a .py file.
    "CHANGELOG.md",
    "ROADMAP.md",
    "index.html",
    "flake.nix",
    "gemini-extension.json",
    "smithery.yaml",
    "packaging/*",
    "skills/*",
    "extensions/*",
)
#: Pathnames whose change requires rebuilding the CI runner image.
DOCKER_GLOBS = (
    "Dockerfile",
    "Dockerfile.ci",
    "kinocut/*",
    "kinocut_sound/*",
    "mcp_video.py",
    "pyproject.toml",
    "uv.lock",
    ".dockerignore",
    ".github/workflows/ci.yml",
)


def is_docs_meta_only(paths: list[str]) -> bool:
    if not paths:
        return False
    for path in paths:
        if path.endswith(".py") or path.startswith(".forgejo/"):
            return False
        if not any(fnmatch.fnmatch(path, pattern) for pattern in SAFE_SKIP):
            return False
    return True


def classify(paths: list[str]) -> tuple[bool, bool]:
    """Return ``(code, docker)`` for a changed-path list.

    ``fnmatch`` treats ``*`` as matching across ``/``, exactly like the bash
    ``case`` patterns this replaces, so a nested path such as
    ``kinocut/cli/parser/x.py`` still matches ``kinocut/*``.
    """
    code = False
    docker = False
    for path in paths:
        if any(fnmatch.fnmatch(path, pattern) for pattern in CODE_GLOBS):
            code = True
        if any(fnmatch.fnmatch(path, pattern) for pattern in DOCKER_GLOBS):
            docker = True
    return code, docker


INTEGRATION_SMOKE_GLOBS = (
    "kinocut/*",
    "kinocut_sound/*",
    "mcp_video.py",
    "scripts/verify_onboarding_release.py",
    "tests/fixtures/onboarding-captions.srt",
    "tests/test_onboarding_release.py",
    "tests/test_kinocut_distribution.py",
    "pyproject.toml",
    "uv.lock",
    ".github/scripts/install-ffmpeg-ubuntu.sh",
    ".github/workflows/integration-smoke.yml",
    ".github/workflows/publish.yml",
)


def classify_integration_smoke(paths: list[str]) -> bool:
    """Return True when any path affects the integration-smoke matrix."""
    return any(fnmatch.fnmatch(path, pattern) for path in paths for pattern in INTEGRATION_SMOKE_GLOBS)


def _read_nul(stream) -> list[str]:
    """Split a NUL-delimited ``git diff -z`` stream; never splits a pathname."""
    data = stream.buffer.read()
    return [path.decode("utf-8", "surrogateescape") for path in data.split(b"\0") if path]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--github-output",
        help="append classification outputs to this file instead of printing a boolean",
    )
    parser.add_argument(
        "--profile",
        choices=("ci", "integration-smoke"),
        default="ci",
        help="classification profile to emit with --github-output",
    )
    args = parser.parse_args(argv)
    if args.github_output:
        paths = _read_nul(sys.stdin)
        for path in paths:
            print(f"changed: {path!r}")
        if args.profile == "integration-smoke":
            relevant = classify_integration_smoke(paths)
            with open(args.github_output, "a", encoding="utf-8") as handle:
                handle.write(f"relevant={'true' if relevant else 'false'}\n")
            return 0
        code, docker = classify(paths)
        with open(args.github_output, "a", encoding="utf-8") as handle:
            handle.write(f"code={'true' if code else 'false'}\n")
            handle.write(f"docker={'true' if docker else 'false'}\n")
        return 0
    changed = [line.strip() for line in sys.stdin if line.strip()]
    print("false" if is_docs_meta_only(changed) else "true")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
