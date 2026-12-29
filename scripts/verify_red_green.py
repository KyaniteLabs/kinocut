#!/usr/bin/env python3
"""Prove new or modified regression tests fail on the base commit and pass on HEAD.

Eliminates 'theater tests' — tests that already pass without the fix they claim to
guard (like round 9/10's mid-file preroll test or round 8's merged-window overlap test).

How it works (read-only on the current worktree):
1. Finds test files added or modified in ``<base>..HEAD`` (or explicitly passed via ``--tests``).
2. Checks out ``<base>`` into a temporary detached worktree (``git archive`` would leave out
   what ``.gitattributes`` marks ``export-ignore`` -- ``tests/`` and ``scripts/`` among it -- and
   a base without its conftest fails every test for the wrong reason).
3. Copies ONLY the candidate's changed test files on top of that base tree.
4. Runs pytest on the new/changed test functions against the base code:
   - Every new regression test MUST FAIL on base, and fail as a test: its JUnit report says
     ``failure``. A test that errors in its setup exits pytest the same way a failing one does and
     proves nothing; one that is skipped exits 0 and proves nothing either.
   - A test that pins an edge an earlier draft of the same change got wrong passes on base.
     ``--also-red-on`` names such drafts: the test must then fail on one of them.
   - A test that passes on the base and on every draft named covers behaviour the base already
     had. It is reported as coverage-only, and fails the check unless ``--allow-coverage-only``
     says that was meant.
5. Runs the exact same test selection against HEAD:
   - Every test MUST PASS on HEAD, and be run: a skipped test is not a pass.
6. Also scans changed tests for ``sys._getframe`` frame-hooking theater.

Usage:
  python scripts/verify_red_green.py --base origin/master
  python scripts/verify_red_green.py --base origin/master --tests tests/test_frame_cut_bound_sweeps.py
  python scripts/verify_red_green.py --base origin/master --also-red-on <a draft commit>
"""

from __future__ import annotations

import argparse
import ast
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ElementTree
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _git(*args: str, cwd: Path = ROOT) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True, timeout=30).stdout


def _default_base_ref(cwd: Path = ROOT) -> str:
    if env_ref := os.environ.get("KINOCUT_BASE_REF"):
        return env_ref
    probe = subprocess.run(
        ["git", "show-ref", "--verify", "--quiet", "refs/remotes/github/master"],
        cwd=cwd,
        check=False,
        timeout=10,
    )
    return "github/master" if probe.returncode == 0 else "origin/master"


def changed_test_files(base: str, cwd: Path = ROOT) -> list[str]:
    out = _git("diff", "--name-only", "--diff-filter=AM", f"{base}...HEAD", "--", "tests/", cwd=cwd)
    return [line for line in out.splitlines() if line.endswith(".py") and Path(line).name.startswith("test_")]


def changed_conftest_files(base: str, cwd: Path = ROOT) -> list[str]:
    out = _git("diff", "--name-only", "--diff-filter=AM", f"{base}...HEAD", "--", "tests/", cwd=cwd)
    return [line for line in out.splitlines() if line.endswith(".py") and Path(line).name.startswith("conftest")]


def added_test_names(base: str, rel_path: str, cwd: Path = ROOT) -> list[str]:
    """Return top-level/class ``test_*`` functions newly added or changed vs ``base``."""
    head_src = (cwd / rel_path).read_text(encoding="utf-8")
    head_funcs = _test_function_sources(head_src)
    base_probe = subprocess.run(
        ["git", "show", f"{base}:{rel_path}"], cwd=cwd, capture_output=True, text=True, check=False, timeout=20
    )
    base_funcs = _test_function_sources(base_probe.stdout) if base_probe.returncode == 0 else {}
    return [name for name, body in head_funcs.items() if base_funcs.get(name) != body]


def _test_function_sources(source: str) -> dict[str, str]:
    tree = ast.parse(source)
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            out[node.name] = ast.dump(node)
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name.startswith("test_"):
                    out[f"{node.name}::{child.name}"] = ast.dump(child)
    return out


def scan_for_frame_hooks(rel_paths: list[str], cwd: Path = ROOT) -> list[str]:
    """Flag tests using ``sys._getframe`` to reach into internal stack frames."""
    offenders: list[str] = []
    for rel in rel_paths:
        text = (cwd / rel).read_text(encoding="utf-8")
        if "_getframe" in text:
            offenders.append(f"{rel}: uses sys._getframe (internal call-stack hook; test public behavior instead)")
    return offenders


def _git_dir(cwd: Path = ROOT) -> Path:
    """The repository every worktree of it shares: where ``git worktree add`` registers a new one."""
    common = _git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=cwd).strip()
    return Path(common)


def _export_ref(ref: str, destination: Path, cwd: Path = ROOT) -> None:
    subprocess.run(
        ["git", "worktree", "add", "--detach", "--quiet", str(destination), ref],
        cwd=_git_dir(cwd),
        capture_output=True,
        check=True,
        timeout=180,
    )


def _drop_export(destination: Path, cwd: Path = ROOT) -> None:
    """Remove the temporary worktree and its registration; a leftover is named, never ignored."""
    result = subprocess.run(
        ["git", "worktree", "remove", "--force", str(destination)],
        cwd=_git_dir(cwd),
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    if result.returncode != 0:
        shutil.rmtree(destination, ignore_errors=True)
        print(f"WARNING: could not unregister {destination}: {result.stderr.strip()}", file=sys.stderr)


def report_outcome(report: Path) -> str:
    """A pytest JUnit report's outcome: ``failed``, ``error``, ``skipped``, ``passed``, or ``none``.

    pytest exits 1 for a test that fails and for one that errors in its setup, and 0 for one that
    is skipped; the report tells them apart. The outcome is the worst case in the report, a
    failure before an error before a skip before a pass, and ``none`` when nothing was collected.
    """
    rank = {"failure": 0, "error": 1, "skipped": 2}
    outcome = "none"
    for case in ElementTree.parse(report).getroot().iter("testcase"):  # noqa: S314 -- pytest wrote this private temp file
        kind = next((child.tag for child in case if child.tag in rank), "passed")
        if outcome == "none" or rank.get(kind, 3) < rank.get(outcome, 3):
            outcome = kind
    return "failed" if outcome == "failure" else outcome


def _run_pytest(
    tree: Path, node_ids: list[str], extra_env: dict[str, str], report: Path
) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        **extra_env,
        "PYTHONPATH": str(tree),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-q",
            "--tb=short",
            f"--junitxml={report}",
            *node_ids,
        ],
        cwd=tree,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--base",
        default=None,
        help="Base git ref to prove RED against (auto-detects github/master or origin/master, or KINOCUT_BASE_REF)",
    )
    parser.add_argument(
        "--also-red-on",
        nargs="*",
        default=[],
        metavar="REF",
        help="Earlier drafts of the same change: a test that passes on --base must fail on one of these",
    )
    parser.add_argument("--tests", nargs="*", help="Specific test files (defaults to tests/ changed vs --base)")
    parser.add_argument("--allow-frame-hook", action="store_true")
    parser.add_argument(
        "--allow-coverage-only",
        action="store_true",
        help="Report, instead of failing, a test that passes on the base and on every draft named: it covers "
        "behaviour the base already had, and nothing shows it can fail",
    )
    args = parser.parse_args(argv)
    base = args.base or _default_base_ref()

    files = args.tests or changed_test_files(base)
    if not files:
        print("OK: no test files added or modified vs base.")
        return 0

    if not args.allow_frame_hook:
        hooks = scan_for_frame_hooks(files)
        if hooks:
            for item in hooks:
                print(f"FAIL: {item}", file=sys.stderr)
            return 1

    node_ids: list[str] = []
    for rel in files:
        for fn in added_test_names(base, rel):
            node_ids.append(f"{rel}::{fn}")
    if not node_ids:
        print("OK: no new or modified test functions detected.")
        return 0

    conftest_files = [] if args.tests else changed_conftest_files(base)
    before = [base, *args.also_red_on]
    with tempfile.TemporaryDirectory(prefix="kinocut-red-green-") as tmp:
        tmp_path = Path(tmp)
        iso_env = {"KINOCUT_DATA_DIR": str(tmp_path / "data"), "KINOCUT_STATE_DIR": str(tmp_path / "state")}
        verdict: dict[str, str] = {}  # per test: where it was proven red, or why not
        try:
            for number, ref in enumerate(before):
                tree = tmp_path / f"before-{number}"
                _export_ref(ref, tree)
                for rel in [*conftest_files, *files]:
                    target = tree / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(ROOT / rel, target)
                role = "base" if number == 0 else "draft"
                print(f"\nChecking RED on {role} {ref} for the test(s) not yet proven red...")
                for node in node_ids:
                    if verdict.get(node, "").startswith("red on"):
                        continue
                    res = _run_pytest(tree, [node], iso_env, tmp_path / "report.xml")
                    outcome = report_outcome(tmp_path / "report.xml") if (tmp_path / "report.xml").exists() else "none"
                    if outcome == "failed":
                        verdict[node] = f"red on {role} {ref}"
                        print(f"  RED on {role} {ref}: {node}")
                    elif outcome in ("passed", "skipped"):
                        verdict.setdefault(node, f"{outcome} on {role} {ref}")
                        print(f"  {outcome} on {role} {ref}: {node}")
                    else:
                        verdict[node] = (
                            f"ERROR on {role} {ref} (pytest exit {res.returncode}, report says {outcome}: not a failing test)"
                        )
                        print(
                            f"  ERROR on {role} {ref} (pytest exit {res.returncode}, report says {outcome}): {node}",
                            file=sys.stderr,
                        )
        finally:
            for number in range(len(before)):
                candidate = tmp_path / f"before-{number}"
                if candidate.exists():
                    _drop_export(candidate)

        # a test that passed or was skipped on every tree before the change proves nothing is red there;
        # one that errored, or left no report, did not run as a test at all
        unproven = [node for node in node_ids if not verdict[node].startswith("red on")]
        broken = [node for node in unproven if not verdict[node].startswith(("passed on", "skipped on"))]
        if broken:
            print("\nFAIL: these did not run as tests before the change:", file=sys.stderr)
            for node in broken:
                print(f"  {node}: {verdict[node]}", file=sys.stderr)
            return 1
        if unproven and not args.allow_coverage_only:
            print(
                f"\nFAIL: {len(unproven)} test(s) pass or are skipped on the base and on every draft named, so "
                "nothing shows they can fail (name a draft with --also-red-on, or accept them with "
                "--allow-coverage-only):",
                file=sys.stderr,
            )
            for node in unproven:
                print(f"  {node}: {verdict[node]}", file=sys.stderr)
            return 1
        proven = [node for node in node_ids if verdict[node].startswith("red on")]
        print(f"\n{len(proven)} test(s) proven red before the change.", file=sys.stderr)
        if unproven:
            print(
                f"COVERAGE-ONLY: {len(unproven)} test(s) pass or are skipped on the base and on every draft named:",
                file=sys.stderr,
            )
            for node in unproven:
                print(f"  {node}", file=sys.stderr)
        print(f"\nChecking GREEN on HEAD for {len(node_ids)} test(s)...")
        green_report = tmp_path / "report.xml"
        green = _run_pytest(ROOT, node_ids, iso_env, green_report)
        green_outcome = report_outcome(green_report) if green_report.exists() else "none"
    if green.returncode != 0 or green_outcome != "passed":
        print(green.stdout, file=sys.stderr)
        print(green.stderr, file=sys.stderr)
        print(f"\nFAIL: tests did not all run and pass on HEAD (report says {green_outcome}).", file=sys.stderr)
        return 1
    print(
        f"{'PASS' if not unproven else 'PASS with coverage-only tests'}: {len(proven)} of {len(node_ids)} test(s) proven red "
        "before the change; all GREEN on HEAD."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
