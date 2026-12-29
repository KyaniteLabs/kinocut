"""The red-before-green verifier reads each test's outcome from its JUnit report, not from pytest's exit code.

The final astra audit of the 2.5.1 candidate (6.3) found the first version of the verifier accepting a
test that errors in its setup as red, because pytest exits 1 for that too, and a skipped test as green,
because pytest exits 0 for it.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts import verify_red_green
from scripts.verify_red_green import report_outcome

CASES = {
    "passed": '<testcase classname="tests.test_x" name="test_a"/>',
    "failed": '<testcase classname="tests.test_x" name="test_a"><failure message="assert 1 == 2"/></testcase>',
    "error": '<testcase classname="tests.test_x" name="test_a"><error message="fixture failed"/></testcase>',
    "skipped": '<testcase classname="tests.test_x" name="test_a"><skipped type="pytest.skip" message="needs Linux"/></testcase>',
}


def _report(tmp_path: Path, *cases: str) -> Path:
    path = tmp_path / "report.xml"
    path.write_text("<testsuites><testsuite>" + "".join(cases) + "</testsuite></testsuites>", encoding="utf-8")
    return path


@pytest.mark.parametrize("outcome", sorted(CASES))
def test_each_outcome_of_a_single_case_is_read_as_itself(tmp_path: Path, outcome: str) -> None:
    assert report_outcome(_report(tmp_path, CASES[outcome])) == outcome


def test_an_empty_report_says_nothing_was_collected(tmp_path: Path) -> None:
    assert report_outcome(_report(tmp_path)) == "none"


@pytest.mark.parametrize(
    "cases, outcome",
    [
        ([CASES["passed"], CASES["skipped"]], "skipped"),
        ([CASES["passed"], CASES["error"]], "error"),
        ([CASES["passed"], CASES["skipped"], CASES["error"]], "error"),
        ([CASES["error"], CASES["failed"]], "failed"),
        ([CASES["skipped"], CASES["failed"]], "failed"),
        ([CASES["passed"], CASES["passed"].replace("test_a", "test_b")], "passed"),
    ],
    ids=[
        "skip-over-pass",
        "error-over-pass",
        "error-over-skip-and-pass",
        "failure-over-error",
        "failure-over-skip",
        "all-pass",
    ],
)
def test_the_worst_case_in_a_report_decides(tmp_path: Path, cases: list[str], outcome: str) -> None:
    assert report_outcome(_report(tmp_path, *cases)) == outcome


def _stands_in(monkeypatch: pytest.MonkeyPatch, on_base: str, on_head: str = "passed") -> list[str]:
    """Replace the verifier's worktrees and pytest runs with one test, ``test_a``, that answers ``on_base``
    on the base and ``on_head`` on the head. Returns where each run was made, in order."""
    runs: list[str] = []

    def run(
        tree: Path, node_ids: list[str], extra_env: dict[str, str], report: Path
    ) -> subprocess.CompletedProcess[str]:
        where = "head" if tree == verify_red_green.ROOT else "base"
        runs.append(where)
        outcome = on_head if where == "head" else on_base
        report.write_text(f"<testsuites><testsuite>{CASES[outcome]}</testsuite></testsuites>", encoding="utf-8")
        return subprocess.CompletedProcess(("pytest",), 0 if outcome == "passed" else 1, "", "")

    monkeypatch.setattr(verify_red_green, "changed_test_files", lambda base: ["tests/test_x.py"])
    monkeypatch.setattr(verify_red_green, "changed_conftest_files", lambda base: [])
    monkeypatch.setattr(verify_red_green, "scan_for_frame_hooks", lambda rel_paths: [])
    monkeypatch.setattr(verify_red_green, "added_test_names", lambda base, rel_path: ["test_a"])
    monkeypatch.setattr(verify_red_green.shutil, "copy2", lambda src, dst: None)
    monkeypatch.setattr(
        verify_red_green, "_export_ref", lambda ref, destination: destination.mkdir(parents=True, exist_ok=True)
    )
    monkeypatch.setattr(
        verify_red_green, "_drop_export", lambda destination: verify_red_green.shutil.rmtree(destination)
    )
    monkeypatch.setattr(verify_red_green, "_run_pytest", run)
    return runs


def test_a_test_that_passes_on_the_base_is_reported_and_the_head_is_still_checked_when_coverage_only_is_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A test that passes on the base ran there as a test. With --allow-coverage-only it is reported, and
    the verifier goes on to the head. Red on the first version of the verifier, which read "passed on"
    as a test that did not run and stopped."""
    runs = _stands_in(monkeypatch, on_base="passed")
    assert verify_red_green.main(["--base", "base", "--allow-coverage-only"]) == 0
    assert runs == ["base", "head"]


def test_a_test_that_passes_on_the_base_fails_the_check_unless_coverage_only_is_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runs = _stands_in(monkeypatch, on_base="passed")
    assert verify_red_green.main(["--base", "base"]) == 1
    assert runs == ["base"]


def test_a_test_that_errors_on_the_base_is_not_coverage_even_when_coverage_only_is_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A setup error exits pytest 1 like a failure and proves nothing: it is never reported as coverage."""
    runs = _stands_in(monkeypatch, on_base="error")
    assert verify_red_green.main(["--base", "base", "--allow-coverage-only"]) == 1
    assert runs == ["base"]


def test_a_test_skipped_on_the_base_is_coverage_only_when_that_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    runs = _stands_in(monkeypatch, on_base="skipped")
    assert verify_red_green.main(["--base", "base", "--allow-coverage-only"]) == 0
    assert runs == ["base", "head"]
