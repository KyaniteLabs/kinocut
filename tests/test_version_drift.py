"""The fail-closed version-drift check: inventory, green tree, red fixture.

``scripts/check_version_drift.py`` is the gate that stops a release whose
surfaces disagree. These tests pin three things about it:

* the inventory is complete -- every surface the release cutover writes is
  read by the check, so a surface cannot be moved by one script and missed
  by the other;
* the tree as it stands passes (the release on ``master`` is aligned);
* a deliberate mismatch in *any* surface fails, and a surface that cannot be
  read fails too -- a checker that skips what it cannot read passes while the
  release is broken.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "check_version_drift.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses resolve ``str | None`` annotations through sys.modules.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


drift = _load("check_version_drift", _SCRIPT)
cutover = _load("apply_public_release_cutover", _ROOT / "scripts" / "apply_public_release_cutover.py")

#: The packaged modules that still carry a literal ``kinocut==`` pin on
#: master. Security measured these as the residue PR #854 did not convert
#: (t_faf3ecdf, 2026-11-24); the other modules named there now interpolate
#: the running version. When one of these is converted too, drop it here.
RESIDUAL_PIN_MODULES = (
    "kinocut/cli/parser/hyperframes.py",
    "kinocut/client/hyperframes.py",
    "kinocut/hyperframes/ops.py",
    "kinocut/server_tools_hyperframes.py",
)

#: Any ``kinocut==`` or ``kinocut[extra]==`` pin, prefix kept for rewriting.
_ANY_PIN = re.compile(r"(kinocut(?:\[[a-z0-9,-]+\])?==)[0-9][0-9A-Za-z]*(?:\.[0-9A-Za-z]+)*")
WRONG = "0.0.0"


# -- fixtures ---------------------------------------------------------------


def _copy_surface_tree(destination: Path) -> None:
    """A minimal tree holding every file the check reads (and nothing else)."""
    for name in drift.ARTIFACT_SOURCE_ROOTS:
        (destination / name).mkdir(parents=True)
    for surface in drift.surfaces_for(_ROOT):
        target = destination / surface.path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(_ROOT / surface.path, target)


@pytest.fixture(scope="session")
def _pristine_tree(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One aligned copy of the surfaces per session, off the repository disk."""
    tree = tmp_path_factory.mktemp("pristine") / "tree"
    _copy_surface_tree(tree)
    # The mismatch fixture below is only a mismatch fixture if the untouched
    # copy is green.
    assert drift.check_tree(tree) == []
    return tree


@pytest.fixture
def surface_tree(_pristine_tree: Path, tmp_path: Path) -> Path:
    tree = tmp_path / "tree"
    shutil.copytree(_pristine_tree, tree)
    return tree


def _retarget(surface, text: str) -> str:
    """Rewrite every version ``surface`` declares to ``WRONG``."""
    if surface.kind in ("json_version", "json_versions"):
        payload = json.loads(text)
        payload["version"] = WRONG
        for package in payload.get("packages", []):
            if "version" in package:
                package["version"] = WRONG
            if package.get("registryType") == "oci" and ":" in str(package.get("identifier", "")):
                base = str(package["identifier"]).rsplit(":", 1)[0]
                package["identifier"] = f"{base}:{WRONG}"
        return json.dumps(payload, indent=2) + "\n"
    if surface.kind == "claims_version":
        payload = json.loads(text)
        payload[surface.detail] = WRONG
        return json.dumps(payload, indent=2) + "\n"
    if surface.kind == "toml_version":
        return re.sub(r'(^version\s*=\s*")[^"]+(")', rf"\g<1>{WRONG}\2", text, count=1, flags=re.MULTILINE)
    if surface.kind == "toml_pin":
        return _ANY_PIN.sub(rf"\g<1>{WRONG}", text)
    if surface.kind == "py_version":
        return re.sub(r'(^__version__\s*=\s*")[^"]+(")', rf"\g<1>{WRONG}\2", text, count=1, flags=re.MULTILINE)
    if surface.kind == "js_const":
        return re.sub(r'(RUNTIME_VERSION\s*=\s*")[^"]+(")', rf"\g<1>{WRONG}\2", text, count=1)
    if surface.kind == "pins":
        return _ANY_PIN.sub(rf"\g<1>{WRONG}", text)
    if surface.kind == "lock_version":
        return re.sub(
            rf'(name = "{re.escape(surface.detail)}"\s*\nversion = ")[^"]+(")',
            rf"\g<1>{WRONG}\2",
            text,
            count=1,
        )
    raise AssertionError(f"no retarget for reader kind {surface.kind!r}")


def _expected_for(surface: drift.Surface) -> str:
    if surface.expected_class == drift.PUBLISHED:
        return json.loads((_ROOT / "docs/public_claims.json").read_text())["published_version"]
    return drift._toml(_ROOT, "pyproject.toml")["project"]["version"]


# -- the tree as it stands ---------------------------------------------------


def test_master_tree_has_no_drift():
    assert drift.check_tree(_ROOT) == []


def test_the_release_being_cut_is_what_the_tag_will_name():
    """A tag cut here names the candidate release everywhere that ships with it.

    The published anchor moves only once PyPI serves the release
    (docs/RELEASE_PREPARATION.md), so between the prepare and post-publish
    phases the two anchors differ. In that window the candidate is the prepared
    ``release_candidate_version`` and is newer than what PyPI serves: a tag
    never names a release older than the published one.
    """
    candidate = drift._anchor(_ROOT, drift.CANDIDATE)
    published = drift._anchor(_ROOT, drift.PUBLISHED)
    claims = json.loads((_ROOT / "docs/public_claims.json").read_text(encoding="utf-8"))
    assert candidate == claims["release_candidate_version"]
    if candidate != published:
        assert tuple(map(int, candidate.split("."))) > tuple(map(int, published.split(".")))


# -- the inventory is complete ---------------------------------------------


def test_every_cutover_surface_is_read_by_the_check():
    """The cutover moves a fixed list of files; the check must read each one,
    or a release can be moved by the cutover and never verified."""
    written = {
        *cutover.PLUGIN_MANIFESTS,
        cutover.VIDEO_CI_ACTION,
        cutover.OPENCODE_MANIFEST,
        cutover.OPENCODE_HELPER,
        cutover.PACKAGING_LOCK,
    }
    read = {surface.path for surface in drift.SURFACES}
    assert written <= read, f"cutover writes surfaces the drift check does not read: {sorted(written - read)}"


#: Generated and dependency directories (the sdist's own exclude list). They
#: hold environments, caches and build output, never shipped config.
_UNSCANNED_DIRS = frozenset(
    {
        ".git",
        ".venv",
        ".venv-build",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".tox",
        ".claude",
        ".omx",
        ".codex",
        ".zcode",
        ".mimosa",
        ".scratch",
        ".t3",
        ".gemini",
        ".cursor",
        ".idea",
        ".vscode",
        "__pycache__",
        "node_modules",
        "dist",
        "build",
    }
)
_CONFIG_SUFFIXES = frozenset({".json", ".toml", ".yaml", ".yml"})

#: Config files that quote a pin without shipping it (a test fixture, say).
#: Empty today. An entry that stops existing or stops carrying a pin fails
#: the test below, so the list cannot outlive its reason.
_NON_SHIPPED_CONFIG: tuple[str, ...] = ()


def _config_files_that_pin_kinocut(root: Path = _ROOT) -> set[str]:
    """Every machine-readable config file in the tree that carries a pin.

    Dated records are left out: a record names the release it recorded, and
    ``tests/test_install_pin_sweep.py`` owns those with the same rule
    (``_is_dated``), so the two tests agree on what a record is.
    """
    sweep = _load("install_pin_sweep", _ROOT / "tests" / "test_install_pin_sweep.py")
    found: set[str] = set()
    for directory, subdirs, files in os.walk(root):
        subdirs[:] = [
            name for name in subdirs if name not in _UNSCANNED_DIRS and not (Path(directory) / name / ".git").exists()
        ]
        for name in files:
            if Path(name).suffix not in _CONFIG_SUFFIXES:
                continue
            path = Path(directory) / name
            relative = path.relative_to(root)
            if sweep._is_dated(relative):
                continue
            if drift._pins(path.read_text(encoding="utf-8", errors="replace")):
                found.add(relative.as_posix())
    return found


def test_every_config_file_that_pins_kinocut_is_read_by_the_check():
    """The inventory is a list, and a list does not grow by itself.

    #891 added a host manifest that pins kinocut to master; the parity test
    above caught it only because that change also registered the file with
    the cutover. A manifest added without registering it anywhere would have
    been invisible to both. So the tree is read by content: any config file
    that carries a pin must be a surface the check reads, or be named in
    ``_NON_SHIPPED_CONFIG`` with a reason. Dated records are not config; the
    pin sweep owns them.
    """
    read = {surface.path for surface in drift.SURFACES} | {surface.path for surface in drift.artifact_surfaces(_ROOT)}
    pinning = _config_files_that_pin_kinocut()
    assert read & pinning, "content discovery found none of the inventory's own config files"
    unread = pinning - read - set(_NON_SHIPPED_CONFIG)
    assert unread == set(), f"config files pin kinocut but the drift check does not read them: {sorted(unread)}"
    assert set(_NON_SHIPPED_CONFIG) <= pinning, "stale _NON_SHIPPED_CONFIG entries (no such file, or no pin)"


@pytest.mark.parametrize(
    "path",
    [
        "pyproject.toml",
        "kinocut/__init__.py",
        "mcpb/manifest.json",
        "npm/package.json",
        "plugins/kinocut/.mcp.json",
        "plugins/kinocut/mcp.json",
        "plugins/kinocut/kinocut.mcp.json",
        "gemini-extension.json",
        "smithery.yaml",
        "docs/public_claims.json",
    ],
)
def test_inventory_names_the_core_version_surfaces(path: str):
    assert path in {surface.path for surface in drift.SURFACES}


def test_inventory_labels_are_unique_and_every_file_exists():
    labels = [surface.label() for surface in drift.SURFACES]
    assert len(labels) == len(set(labels))
    missing = [surface.path for surface in drift.SURFACES if not (_ROOT / surface.path).is_file()]
    assert missing == []


def test_every_surface_declares_a_known_class():
    assert {surface.expected_class for surface in drift.SURFACES} <= {drift.CANDIDATE, drift.PUBLISHED}
    assert {surface.kind for surface in drift.SURFACES} <= {
        "json_version",
        "json_versions",
        "toml_version",
        "toml_pin",
        "py_version",
        "js_const",
        "pins",
        "claims_version",
        "lock_version",
    }


def test_pin_sweep_holds_packaged_source_to_the_release_being_cut():
    """``tests/test_install_pin_sweep.py`` also reads the packaged source. It
    must expect the release being cut there (as it does for README-PYPI.md),
    not the release PyPI serves today -- otherwise the two tests contradict
    each other between ``prepare`` and ``post-publish`` and no tree passes."""
    sweep = _load("install_pin_sweep", _ROOT / "tests" / "test_install_pin_sweep.py")
    packaged = [
        path for path in sweep._current_files() if path.relative_to(sweep.ROOT).parts[0] in drift.ARTIFACT_SOURCE_ROOTS
    ]
    assert packaged, "the pin sweep no longer reads the packaged source"
    for path in packaged:
        assert sweep._follows_the_release_being_cut(path.relative_to(sweep.ROOT)), path
    # And the sweep's rule is this check's rule: the packaged source names
    # pyproject.toml's version, whatever EXPECTED_PINS says.
    assert sweep._package_version() == drift._anchor(_ROOT, drift.CANDIDATE)


def test_packaged_source_pins_are_enumerated_without_an_inventory_entry():
    """A literal pin in any packaged module ships inside the wheel. The scan
    finds them by content, so a pin added to a new module is covered."""
    found = {surface.path for surface in drift.artifact_surfaces(_ROOT)}
    assert found == set(RESIDUAL_PIN_MODULES)
    for path in found:
        assert drift._pins((_ROOT / path).read_text(encoding="utf-8"))


# -- a deliberate mismatch fails, surface by surface ------------------------


@pytest.mark.parametrize("surface", drift.SURFACES + tuple(drift.artifact_surfaces(_ROOT)), ids=lambda s: s.label())
def test_deliberate_mismatch_fails(surface_tree: Path, surface):
    path = surface_tree / surface.path
    path.write_text(_retarget(surface, path.read_text(encoding="utf-8")), encoding="utf-8")

    found = drift.check_tree(surface_tree)

    assert found, f"{surface.label()} names {WRONG} and the check passed"
    if drift._anchor(surface_tree, surface.expected_class) == WRONG:
        # This surface is its class's anchor (pyproject.toml for the release
        # being cut, public_claims.json for the published release). Rewriting
        # it does not make it disagree with itself; it makes every other
        # surface of that class disagree with it.
        # test_moving_the_anchor_reports_every_surface pins that case.
        assert surface.label() not in {d.surface for d in found}
        return
    assert {d.found for d in found} == {WRONG}
    assert {d.expected for d in found} == {_expected_for(surface)}
    # A file is one surface; rewriting it may move more than one declared
    # version (server.json's packages), but nothing *else* may be reported.
    assert {d.surface for d in found} == {surface.label()}


def test_moving_the_anchor_reports_every_surface(surface_tree):
    """``pyproject.toml`` is the release the tree claims. If only it moves,
    the check reports every candidate and artifact surface that did not move
    with it -- the release is whatever the tree agrees on, and it does not."""
    path = surface_tree / "pyproject.toml"
    path.write_text(
        _retarget(
            drift.Surface("pyproject.toml", "toml_version", drift.CANDIDATE, "project.version"),
            path.read_text(encoding="utf-8"),
        ),
        encoding="utf-8",
    )

    found = drift.check_tree(surface_tree)

    labels = {d.surface for d in found}
    moving = {s.label() for s in drift.SURFACES if s.expected_class == drift.CANDIDATE}
    assert moving - {"pyproject.toml:project.version"} <= labels
    assert {d.expected for d in found} == {WRONG}
    assert {d.found for d in found} == {_expected_for(drift.SURFACES[0])}


def test_a_second_pin_in_one_file_is_caught(surface_tree: Path):
    """One file carrying two different pins is drift, not a tie."""
    path = surface_tree / "smithery.yaml"
    path.write_text(path.read_text(encoding="utf-8") + '\nprobe: "kinocut[object-matte]==0.0.1"\n', encoding="utf-8")

    found = drift.check_tree(surface_tree)

    assert [d.found for d in found if d.surface == "smithery.yaml:kinocut=="] == ["0.0.1"]


def test_a_stale_pin_in_a_new_module_is_caught(surface_tree: Path):
    (surface_tree / "kinocut" / "_probe_new_module.py").write_text(
        "HINT = 'pip install \"kinocut[probe]==0.0.1'\n", encoding="utf-8"
    )

    found = drift.check_tree(surface_tree)

    assert [(d.surface, d.found) for d in found] == [("kinocut/_probe_new_module.py:kinocut==", "0.0.1")]


# -- the check fails closed ---------------------------------------------------


@pytest.mark.parametrize("surface", drift.SURFACES, ids=lambda s: s.label())
def test_a_missing_surface_is_an_error_not_a_pass(surface_tree: Path, surface):
    (surface_tree / surface.path).unlink()
    with pytest.raises(drift.CheckError, match=r"is missing"):
        drift.check_tree(surface_tree)


def test_unparsable_json_is_an_error(surface_tree: Path):
    (surface_tree / "plugins/kinocut/plugin.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(drift.CheckError, match="not valid JSON"):
        drift.check_tree(surface_tree)


def test_a_pins_surface_with_no_pin_is_an_error(surface_tree: Path):
    path = surface_tree / "plugins/kinocut/mcp.json"
    path.write_text(_ANY_PIN.sub("kinocut", path.read_text(encoding="utf-8")), encoding="utf-8")
    with pytest.raises(drift.CheckError, match="carries no kinocut pin"):
        drift.check_tree(surface_tree)


def test_a_missing_packaged_root_is_an_error(surface_tree: Path):
    shutil.rmtree(surface_tree / "kinocut_sound")
    with pytest.raises(drift.CheckError, match="kinocut_sound is missing"):
        drift.check_tree(surface_tree)


def test_an_unknown_reader_is_an_error(surface_tree: Path):
    with pytest.raises(drift.CheckError, match="unknown reader kind"):
        drift._surface_versions(surface_tree, drift.Surface("pyproject.toml", "telepathy", drift.CANDIDATE))


def test_a_missing_anchor_is_an_error(surface_tree: Path):
    (surface_tree / "pyproject.toml").unlink()
    with pytest.raises(drift.CheckError, match=r"pyproject\.toml is missing"):
        drift.check_tree(surface_tree)


# -- the tag gate: --expect-version ------------------------------------------


def test_expect_version_passes_when_the_tree_is_that_release():
    version = drift._anchor(_ROOT, drift.CANDIDATE)
    assert drift.check_tree(_ROOT, expect_version=version) == []


def test_expect_version_sweeps_candidate_and_artifact_surfaces_only(surface_tree: Path):
    found = drift.check_tree(surface_tree, expect_version="9.9.9")

    labels = {d.surface for d in found}
    assert "pyproject.toml:project.version" in labels
    moving = {s.label() for s in drift.SURFACES if s.expected_class == drift.CANDIDATE}
    moving |= {s.path + ":kinocut==" for s in drift.artifact_surfaces(surface_tree)}
    assert moving <= labels
    # Published surfaces name what a reader can install today; the gate on
    # the release being cut has no opinion about them.
    published = {s.label() for s in drift.SURFACES if s.expected_class == drift.PUBLISHED}
    assert not (published & labels)
    reason = next(d for d in found if d.surface == "pyproject.toml:project.version")
    assert reason.reason == "the tree is not the release being cut"


# -- the command line ---------------------------------------------------------


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(_SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=_ROOT,
        check=False,
    )


def test_cli_exits_zero_on_the_tree():
    done = _run("--root", str(_ROOT))
    assert done.returncode == 0, done.stderr
    assert "no version drift" in done.stdout


def test_cli_exits_one_on_drift(surface_tree: Path):
    path = surface_tree / "kinocut/__init__.py"
    path.write_text(
        re.sub(
            r'(^__version__\s*=\s*")[^"]+(")',
            rf"\g<1>{WRONG}\2",
            path.read_text(encoding="utf-8"),
            count=1,
            flags=re.MULTILINE,
        ),
        encoding="utf-8",
    )

    done = _run("--root", str(surface_tree))

    assert done.returncode == 1
    assert "version drift: 1 surface(s)" in done.stderr
    assert "kinocut/__init__.py:__version__ names " in done.stderr


def test_cli_exits_one_when_the_tree_is_not_the_expected_release(surface_tree: Path):
    done = _run("--root", str(surface_tree), "--expect-version", "9.9.9")
    assert done.returncode == 1
    assert "the tree is not the release being cut" in done.stderr


def test_cli_exits_two_when_it_cannot_complete(surface_tree: Path):
    (surface_tree / "mcpb/manifest.json").unlink()
    done = _run("--root", str(surface_tree))
    assert done.returncode == 2
    assert "could not complete" in done.stderr
    assert "mcpb/manifest.json is missing" in done.stderr


# -- the gate is wired into CI -------------------------------------------------


def _steps_run(job: dict) -> list[str]:
    return [str(step.get("run", "")) for step in job["steps"]]


def test_ci_runs_the_drift_check_on_every_pull_request_and_master_push():
    workflow = yaml.safe_load((_ROOT / ".github/workflows/ci.yml").read_text())
    job = workflow["jobs"]["version-drift"]
    assert job["needs"] == "changes"
    assert job["if"] == "${{ !cancelled() && needs.changes.outputs.tested != 'true' }}"
    assert any("scripts/check_version_drift.py" in run for run in _steps_run(job))


def test_publish_runs_the_drift_check_on_the_tagged_tree_before_building():
    """Security R-1 (t_faf3ecdf): the check must gate the tag, not the commit
    before it. Every tagged tree from v2.0.0 to v2.2.0 shipped runtime pins
    naming the previous release; this step is what stops the next one."""
    workflow = yaml.safe_load((_ROOT / ".github/workflows/publish.yml").read_text())
    build = workflow["jobs"]["build"]
    runs = _steps_run(build)
    gate = [i for i, run in enumerate(runs) if "check_version_drift.py --expect-version" in run]
    build_step = [i for i, step in enumerate(build["steps"]) if step.get("name") == "Build Python distributions"]
    assert gate, "publish.yml does not run the version-drift check"
    assert build_step, "publish.yml has no 'Build Python distributions' step to gate"
    assert gate[0] < build_step[0]
    # The expected version is the tag itself, so the check reads the release
    # the tag claims rather than whatever the manifests happen to say.
    assert "RELEASE_TAG" in build["steps"][gate[0]]["env"]
    assert build["steps"][gate[0]]["env"]["RELEASE_TAG"] == "${{ github.event.release.tag_name }}"


def test_config_pin_discovery_keeps_shipped_dotdirs_and_skips_nested_worktrees(tmp_path: Path):
    pin_json = '{"package": "kinocut==2.5.0"}\n'
    for rel in (
        ".agents/plugins/marketplace.json",
        ".claude-plugin/marketplace.json",
        ".cursor-plugin/marketplace.json",
        ".claude/worktrees/other/manifest.json",
        ".omx/context/extract/manifest.json",
        "nested-wt/manifest.json",
    ):
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(pin_json, encoding="utf-8")
    (tmp_path / "nested-wt" / ".git").write_text("gitdir: ../.git/worktrees/nested-wt\n", encoding="utf-8")

    found = _config_files_that_pin_kinocut(tmp_path)
    assert found == {
        ".agents/plugins/marketplace.json",
        ".claude-plugin/marketplace.json",
        ".cursor-plugin/marketplace.json",
    }
