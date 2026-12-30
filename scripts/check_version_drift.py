#!/usr/bin/env python3
"""Fail-closed version drift check across Kinocut's shipped version surfaces.

A release carries its version in more than one place, and the places do not
all move together. The public release is cut in two phases because PyPI is
the gate between them (see ``scripts/apply_public_release_cutover.py``):

``candidate`` surfaces name the release being cut. They move before the tag,
so the tree that is tagged already carries the new version.
``published`` surfaces name the release a reader can install today. They move
only after PyPI serves the new release, because telling a reader to install
an unpublished release breaks the install.
``artifact`` surfaces ship *inside* the release they describe -- the wheel's
own recovery hints, its long description. A wheel that names a different
release than its own version tells a reader to downgrade, so these follow the
release being cut.

Each class is checked against its own anchor:

* ``candidate`` and ``artifact`` against the candidate version
  (``pyproject.toml``),
* ``published`` against ``docs/public_claims.json``'s ``published_version``.

That distinction is what lets the check run at every point in the release
window instead of only on a quiet master. It is also what catches the defect
this check exists for: a wheel built from a tagged tree whose runtime pins
still named the previous release. Measured on the real release tags, the
tagged trees of ``v2.0.0``, ``v2.0.1``, ``v2.1.0`` and ``v2.2.0`` each
shipped pins naming an earlier release, and the published ``2.2.0`` wheel on
PyPI still carries ``kinocut[object-matte]==2.0.1``.

The check is fail-closed: a surface that cannot be read, cannot be parsed,
or cannot be found is a failure, never a skip. A checker that skips what it
cannot read is a checker that passes while the release is broken.

Prose install instructions in ``README.md``, ``docs/`` and ``skills/`` are
not checked here: ``tests/test_install_pin_sweep.py`` owns those, with the
dated-record rules that prose needs. That test reads the packaged source too
and holds it to the same release this check does (``pyproject.toml``'s
version), so the two agree at every point of the release window.

Usage::

    python scripts/check_version_drift.py                    # the tree as it is
    python scripts/check_version_drift.py --root /path/tree  # another tree
    python scripts/check_version_drift.py --expect-version 2.3.0
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import sys
import tomllib
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: A distribution pin: ``kinocut==2.2.0`` or ``kinocut[object-matte]==2.2.0``.
#: The version token is captured so a file carrying two different pins is
#: caught rather than silently accepted.
KINOCUT_PIN = re.compile(r"(?<![A-Za-z0-9_.-])kinocut(?:\[[a-z0-9,-]+\])?==([0-9][0-9A-Za-z]*(?:\.[0-9A-Za-z]+)*)")

#: Source roots whose Python files are packaged into the wheel and the sdist.
#: A literal pin in any of them ships to whoever installs the release.
ARTIFACT_SOURCE_ROOTS = ("kinocut", "kinocut_sound")

CANDIDATE = "candidate"
PUBLISHED = "published"
ARTIFACT = "artifact"


@dataclass(frozen=True)
class Surface:
    """One place a shipped surface names a version.

    ``kind`` selects the reader and ``detail`` narrows it further, so an
    inventory entry says exactly which field of which file is checked.
    """

    path: str
    kind: str
    expected_class: str
    detail: str = ""

    def label(self) -> str:
        return f"{self.path}:{self.detail}" if self.detail else self.path


@dataclass(frozen=True)
class Drift:
    """One surface naming a version other than the one it must name."""

    surface: str
    found: str
    expected: str
    reason: str = ""

    def __str__(self) -> str:
        message = f"{self.surface} names {self.found}, expected {self.expected}"
        return f"{message} ({self.reason})" if self.reason else message


class CheckError(Exception):
    """A surface could not be read or parsed. The check cannot continue."""


#: Every supported shipped surface, and the class it belongs to.
SURFACES: tuple[Surface, ...] = (
    # -- candidate: the release being cut -------------------------------
    Surface("pyproject.toml", "toml_version", CANDIDATE, "project.version"),
    Surface("kinocut/__init__.py", "py_version", CANDIDATE, "__version__"),
    Surface("server.json", "json_versions", CANDIDATE, "version"),
    Surface("npm/package.json", "json_version", CANDIDATE, "version"),
    Surface("mcpb/manifest.json", "json_version", CANDIDATE, "version"),
    Surface("extensions/chrome/manifest.json", "json_version", CANDIDATE, "version"),
    Surface("uv.lock", "lock_version", CANDIDATE, "kinocut"),
    Surface("docs/public_claims.json", "claims_version", CANDIDATE, "release_candidate_version"),
    # Pins that describe the release being cut.
    Surface("mcpb/manifest.json", "pins", CANDIDATE, "kinocut=="),
    Surface("npm/bin/kinocut.js", "pins", CANDIDATE, "kinocut=="),
    Surface("compat/mcp-video-shim/pyproject.toml", "toml_pin", CANDIDATE, "kinocut=="),
    Surface("compat/mcp-video-shim/README.md", "pins", CANDIDATE, "kinocut=="),
    Surface("README-PYPI.md", "pins", CANDIDATE, "kinocut=="),
    Surface("skills/kinocut/SKILL.md", "pins", CANDIDATE, "kinocut=="),
    # -- published: the release a reader can install today --------------
    Surface("docs/public_claims.json", "claims_version", PUBLISHED, "published_version"),
    Surface("plugins/kinocut/plugin.json", "json_version", PUBLISHED, "version"),
    Surface("plugins/kinocut/.claude-plugin/plugin.json", "json_version", PUBLISHED, "version"),
    Surface("plugins/kinocut/.cursor-plugin/plugin.json", "json_version", PUBLISHED, "version"),
    Surface("plugins/kinocut/.minimax-plugin/plugin.json", "json_version", PUBLISHED, "version"),
    Surface("plugins/kinocut/kimi.plugin.json", "json_version", PUBLISHED, "version"),
    Surface("plugins/kinocut/mcp.json", "pins", PUBLISHED, "kinocut=="),
    Surface("plugins/kinocut/.mcp.json", "pins", PUBLISHED, "kinocut=="),
    Surface("plugins/kinocut/kinocut.mcp.json", "pins", PUBLISHED, "kinocut=="),
    # A host manifest that landed after this inventory was first written
    # (#891). tests/test_version_drift.py holds the inventory to the tree:
    # it fails until a new pin-carrying config file is listed here.
    Surface("plugins/kinocut/t3-code/.mcp.json", "pins", PUBLISHED, "kinocut=="),
    Surface("plugins/kinocut/opencode-plugin/opencode.json", "pins", PUBLISHED, "kinocut=="),
    Surface("plugins/kinocut/opencode-plugin/index.js", "js_const", PUBLISHED, "RUNTIME_VERSION"),
    Surface("gemini-extension.json", "json_version", PUBLISHED, "version"),
    Surface("gemini-extension.json", "pins", PUBLISHED, "kinocut=="),
    Surface("smithery.yaml", "pins", PUBLISHED, "kinocut=="),
    Surface("packaging/claude-plugin/pyproject.toml", "toml_version", PUBLISHED, "project.version"),
    Surface("packaging/claude-plugin/pyproject.toml", "toml_pin", PUBLISHED, "kinocut=="),
    Surface("packaging/claude-plugin/uv.lock", "lock_version", PUBLISHED, "kinocut"),
    Surface(".github/actions/kinocut-video-ci/action.yml", "pins", PUBLISHED, "kinocut=="),
    Surface("examples/claude_mcp_config.json", "pins", PUBLISHED, "kinocut=="),
    Surface("examples/codex_config.toml", "pins", PUBLISHED, "kinocut=="),
    Surface("examples/vscode_mcp.json", "pins", PUBLISHED, "kinocut=="),
)


def _read(root: Path, relative: str) -> str:
    path = root / relative
    if not path.is_file():
        raise CheckError(f"{relative} is missing: a supported shipped surface cannot be skipped")
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CheckError(f"{relative} could not be read: {exc}") from exc


def _json(root: Path, relative: str) -> dict:
    text = _read(root, relative)
    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise CheckError(f"{relative} is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise CheckError(f"{relative} is not a JSON object")
    return payload


def _toml(root: Path, relative: str) -> dict:
    text = _read(root, relative)
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise CheckError(f"{relative} is not valid TOML: {exc}") from exc


def _pins(text: str) -> list[str]:
    return [match.group(1) for match in KINOCUT_PIN.finditer(text)]


def _surface_versions(root: Path, surface: Surface) -> list[str]:
    """Every version the named surface declares."""
    if surface.kind == "json_version":
        payload = _json(root, surface.path)
        value = payload.get("version")
        if not isinstance(value, str) or not value:
            raise CheckError(f"{surface.label()} has no version string")
        return [value]
    if surface.kind == "json_versions":
        payload = _json(root, surface.path)
        version = payload.get("version")
        if not isinstance(version, str) or not version:
            raise CheckError(f"{surface.label()} has no version string")
        found = [version]
        packages = payload.get("packages", [])
        if not isinstance(packages, list):
            raise CheckError(f"{surface.label()} packages is not a list")
        for package in packages:
            if not isinstance(package, dict):
                raise CheckError(f"{surface.label()} has a malformed package entry")
            value = package.get("version")
            if value is None and package.get("registryType") == "oci":
                ident = package.get("identifier")
                if isinstance(ident, str) and ":" in ident:
                    tag = ident.rsplit(":", 1)[1]
                    if tag and tag != "latest":
                        value = tag
            if not isinstance(value, str) or not value:
                raise CheckError(f"{surface.label()} has a package without a version")
            found.append(value)
        return found
    if surface.kind == "toml_version":
        project = _toml(root, surface.path).get("project")
        if not isinstance(project, dict):
            raise CheckError(f"{surface.label()} has no project table")
        value = project.get("version")
        if not isinstance(value, str) or not value:
            raise CheckError(f"{surface.label()} has no version string")
        return [value]
    if surface.kind == "toml_pin":
        project = _toml(root, surface.path).get("project")
        dependencies = project.get("dependencies") if isinstance(project, dict) else None
        if not isinstance(dependencies, list):
            raise CheckError(f"{surface.label()} has no dependencies list")
        pins = [dep for dep in dependencies if isinstance(dep, str) and dep.startswith("kinocut==")]
        if not pins:
            raise CheckError(f"{surface.label()} does not pin kinocut")
        return [pin.split("==", 1)[1] for pin in pins]
    if surface.kind == "py_version":
        match = re.search(r"^__version__\s*=\s*[\"']([^\"']+)[\"']", _read(root, surface.path), re.MULTILINE)
        if not match:
            raise CheckError(f"{surface.label()} has no version constant")
        return [match.group(1)]
    if surface.kind == "js_const":
        match = re.search(r"RUNTIME_VERSION\s*=\s*[\"']([^\"']+)[\"']", _read(root, surface.path))
        if not match:
            raise CheckError(f"{surface.label()} has no runtime version constant")
        return [match.group(1)]
    if surface.kind == "pins":
        found = _pins(_read(root, surface.path))
        if not found:
            raise CheckError(f"{surface.label()} carries no kinocut pin")
        return found
    if surface.kind == "claims_version":
        value = _json(root, surface.path).get(surface.detail)
        if not isinstance(value, str) or not value:
            raise CheckError(f"{surface.label()} has no version string")
        return [value]
    if surface.kind == "lock_version":
        payload = _toml(root, surface.path)
        packages = payload.get("package")
        if not isinstance(packages, list):
            raise CheckError(f"{surface.label()} has no package list")
        for package in packages:
            if not isinstance(package, dict):
                continue
            if package.get("name") == surface.detail:
                value = package.get("version")
                if not isinstance(value, str) or not value:
                    raise CheckError(f"{surface.label()} has no version string")
                return [value]
        raise CheckError(f"{surface.label()} has no {surface.detail} package")
    raise CheckError(f"{surface.label()} has an unknown reader kind {surface.kind!r}")


def artifact_surfaces(root: Path) -> list[Surface]:
    """The literal pins inside the packaged source.

    Every ``.py`` file under the packaged roots that carries a pin is a
    surface, so a pin added to a new module is covered without editing the
    inventory. A file with no pin is not a surface: there is nothing there to
    drift.
    """
    found: list[Surface] = []
    for name in ARTIFACT_SOURCE_ROOTS:
        base = root / name
        if not base.is_dir():
            raise CheckError(f"{name} is missing: the packaged source cannot be skipped")
        for path in sorted(base.rglob("*.py")):
            text = path.read_text(encoding="utf-8", errors="replace")
            if not _pins(text):
                continue
            found.append(Surface(path.relative_to(root).as_posix(), "pins", ARTIFACT, "kinocut=="))
    return found


def surfaces_for(root: Path) -> list[Surface]:
    """Every surface the check reads in ``root``."""
    return [*SURFACES, *artifact_surfaces(root)]


def _anchor(root: Path, expected_class: str) -> str:
    if expected_class == PUBLISHED:
        value = _json(root, "docs/public_claims.json").get("published_version")
        if not isinstance(value, str) or not value:
            raise CheckError("docs/public_claims.json:published_version has no version string")
        return value
    project = _toml(root, "pyproject.toml").get("project")
    value = project.get("version") if isinstance(project, dict) else None
    if not isinstance(value, str) or not value:
        raise CheckError("pyproject.toml:project.version has no version string")
    return value


def check_tree(root: Path, expect_version: str | None = None) -> list[Drift]:
    """Return every drift in ``root``.

    ``expect_version`` pins the release being cut. It is what a release gate
    passes, so the tagged tree is checked against the release it claims to
    be rather than against whatever its own manifests happen to say.
    """
    drifts: list[Drift] = []
    anchors = {
        CANDIDATE: _anchor(root, CANDIDATE),
        PUBLISHED: _anchor(root, PUBLISHED),
        # An artifact surface ships inside the release it describes, so it
        # names the release being cut, exactly like a candidate surface.
        ARTIFACT: _anchor(root, CANDIDATE),
    }

    if expect_version is not None and anchors[CANDIDATE] != expect_version:
        drifts.append(
            Drift(
                "pyproject.toml:project.version",
                anchors[CANDIDATE],
                expect_version,
                "the tree is not the release being cut",
            )
        )

    for surface in surfaces_for(root):
        expected = anchors[surface.expected_class]
        if expect_version is not None and surface.expected_class in (CANDIDATE, ARTIFACT):
            expected = expect_version
        for found in _surface_versions(root, surface):
            if found != expected:
                drifts.append(Drift(surface.label(), found, expected))
    return drifts


def _changelog_heading_problems(root: Path, version: str) -> list[str]:
    changelog = root / "CHANGELOG.md"
    if not changelog.is_file():
        return ["CHANGELOG.md is missing"]
    pattern = re.compile(rf"^##\s+{re.escape(version)}\b(.*)$", re.MULTILINE)
    matches = list(pattern.finditer(changelog.read_text(encoding="utf-8")))
    if not matches:
        return [f"CHANGELOG.md has no ## {version} heading"]
    problems = []
    for match in matches:
        tail = match.group(1).lower()
        if "release candidate" in tail or "not published" in tail:
            problems.append(f"CHANGELOG.md heading '## {version}{match.group(1)}' still marks it unpublished")
    return problems


def _install_link_problems(root: Path, expected_version: str) -> list[str]:
    problems: list[str] = []
    vscode_re = re.compile(r"vscode:mcp/install\?([^\"'\s<>]+)")
    cursor_re = re.compile(r"cursor://anysphere\.cursor-deeplink/mcp/install\?([^\"'\s<>]+)")
    for rel in ("README.md", "docs/INSTALL_PLATFORMS.md"):
        path = root / rel
        if not path.is_file():
            problems.append(f"{rel} is missing")
            continue
        text = path.read_text(encoding="utf-8")
        for match in vscode_re.finditer(text):
            try:
                payload = json.loads(urllib.parse.unquote(match.group(1)))
                args = payload.get("args") or []
            except Exception as exc:
                problems.append(f"{rel} has invalid VS Code install link ({exc})")
                continue
            pins = _pins(" ".join(str(a) for a in args))
            if pins != [expected_version]:
                problems.append(f"{rel} VS Code install link pins {pins}, expected [{expected_version!r}]")
        for match in cursor_re.finditer(text):
            try:
                qs = urllib.parse.parse_qs(match.group(1))
                raw_cfg = base64.b64decode(qs["config"][0]).decode("utf-8")
                payload = json.loads(raw_cfg)
                args = payload.get("args") or []
            except Exception as exc:
                problems.append(f"{rel} has invalid Cursor install link ({exc})")
                continue
            pins = _pins(" ".join(str(a) for a in args))
            if pins != [expected_version]:
                problems.append(f"{rel} Cursor install link pins {pins}, expected [{expected_version!r}]")
    return problems


def check_release_phase(root: Path, phase: str) -> list[str]:
    """Verify invariant completeness for a release phase ('prepared' or 'cutover-complete')."""
    errors: list[str] = []
    candidate = _anchor(root, CANDIDATE)
    published = _anchor(root, PUBLISHED)
    claims = _json(root, "docs/public_claims.json")
    if claims.get("release_candidate_version") != candidate:
        errors.append(
            f"docs/public_claims.json:release_candidate_version is {claims.get('release_candidate_version')}, expected {candidate}"
        )
    if phase == "prepared":
        errors.extend(str(d) for d in check_tree(root, expect_version=candidate))
        return errors
    if published != candidate:
        errors.append(f"cutover incomplete: published_version={published} != candidate={candidate}")
    errors.extend(str(d) for d in check_tree(root))
    errors.extend(_changelog_heading_problems(root, published))
    errors.extend(_install_link_problems(root, published))
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=str(ROOT), help="the tree to check (default: this repository)")
    parser.add_argument(
        "--expect-version",
        help="the release being cut; every candidate and artifact surface must name it",
    )
    parser.add_argument(
        "--phase",
        choices=("prepared", "cutover-complete"),
        help="verify release-phase invariants (changelog, published claims, install links, and drift)",
    )
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()

    if args.phase:
        try:
            errors = check_release_phase(root, args.phase)
        except CheckError as exc:
            print(f"version drift check could not complete: {exc}", file=sys.stderr)
            return 2
        if errors:
            print(f"release phase {args.phase} incomplete: {len(errors)} issue(s)", file=sys.stderr)
            for err in errors:
                print(f"  {err}", file=sys.stderr)
            return 1
        print(f"release phase {args.phase}: ok")
        return 0

    try:
        drifts = check_tree(root, args.expect_version)
    except CheckError as exc:
        print(f"version drift check could not complete: {exc}", file=sys.stderr)
        return 2

    if drifts:
        print(f"version drift: {len(drifts)} surface(s) name the wrong release", file=sys.stderr)
        for drift in drifts:
            print(f"  {drift}", file=sys.stderr)
        return 1

    print("no version drift: every shipped surface names its release")
    return 0


if __name__ == "__main__":
    sys.exit(main())
