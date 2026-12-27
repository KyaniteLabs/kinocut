"""A test lane cannot report success without having run the tests its budget names."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "assert_lane_executed.py"
SPEC = importlib.util.spec_from_file_location("assert_lane_executed", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _report(tmp_path, tests, skipped, failures=0, errors=0, name="runtime-tests.xml"):
    path = tmp_path / name
    path.write_text(
        f'<testsuites><testsuite name="pytest" errors="{errors}" failures="{failures}" skipped="{skipped}" '
        f'tests="{tests}" time="71.67"><testcase classname="tests.test_a" name="test_one" time="0.1"/></testsuite></testsuites>'
    )
    return path


def test_a_lane_inside_its_budget_passes(tmp_path):
    assert (
        MODULE.main([str(_report(tmp_path, tests=241, skipped=4)), "--min-executed", "230", "--max-skipped", "8"]) == 0
    )


@pytest.mark.parametrize(
    "tests,skipped,expected",
    [
        (241, 4, "fewer than the 240"),  # budget above what ran
        (241, 160, "160 tests skipped"),  # a whole class silently skipped
        (0, 0, "0 tests executed"),  # nothing collected
    ],
    ids=["too-few-executed", "too-many-skipped", "nothing-ran"],
)
def test_a_lane_outside_its_budget_fails(tmp_path, capsys, tests, skipped, expected):
    assert (
        MODULE.main(
            [str(_report(tmp_path, tests=tests, skipped=skipped)), "--min-executed", "240", "--max-skipped", "8"]
        )
        == 1
    )
    assert expected in capsys.readouterr().err


def test_a_missing_report_fails(tmp_path):
    assert MODULE.main([str(tmp_path / "absent.xml"), "--min-executed", "1", "--max-skipped", "0"]) == 1


def test_failures_and_errors_are_never_overridden_by_the_budget(tmp_path, capsys):
    path = _report(tmp_path, tests=300, skipped=0, failures=2, errors=1)
    assert MODULE.main([str(path), "--min-executed", "10", "--max-skipped", "0"]) == 1
    assert "2 failures and 1 errors" in capsys.readouterr().err


def test_the_per_os_lane_declares_a_budget_for_each_system():
    """The budget is only worth having where the lane reports its result."""
    text = (ROOT / ".github" / "workflows" / "mcpb.yml").read_text()
    assert text.count("assert_lane_executed.py") == 1
    for key in ("min_executed", "max_skipped"):
        assert text.count(f"{key}: ") == 3, f"one {key} per operating system"
