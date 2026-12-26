"""A successful pytest exit must not hide unexecuted Hyperframes integration."""

from pathlib import Path
import os
import runpy
import subprocess
import sys

import pytest

CHECKER = Path(__file__).resolve().parents[1] / ".github/scripts/check-hyperframes-results.py"
check_results = runpy.run_path(str(CHECKER))["check_results"]


@pytest.mark.parametrize(
    "source,pytest_status,accepted",
    [
        ("def test_one(): pass\ndef test_two(): pass\n", 0, True),
        (
            "import pytest\npytestmark=pytest.mark.skip(reason='CLI unavailable')\ndef test_one(): pass\ndef test_two(): pass\n",
            0,
            False,
        ),
        ("def test_one(): pass\n", 0, False),
    ],
)
def test_real_pytest_junit_requires_executed_success(tmp_path, source, pytest_status, accepted):
    fixture = tmp_path / "test_fixture.py"
    fixture.write_text(source)
    report = tmp_path / "results.xml"
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-c", os.devnull, "-q", str(fixture), f"--junitxml={report}"],
        cwd=tmp_path,
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == pytest_status, result.stderr
    if accepted:
        assert check_results(report) == 2
    else:
        with pytest.raises(SystemExit, match="Hyperframes integration report rejected"):
            check_results(report)


@pytest.mark.parametrize(
    "payload",
    [b"", b"<!DOCTYPE testsuites [<!ENTITY cases 'anything'>]><testsuites />", b"x" * (64 * 1024 + 1)],
)
def test_invalid_or_contradictory_reports_fail_closed(tmp_path, payload):
    report = tmp_path / "results.xml"
    report.write_bytes(payload)
    with pytest.raises(SystemExit, match="Hyperframes integration report rejected"):
        check_results(report)


def test_missing_report_fails_closed(tmp_path):
    with pytest.raises(SystemExit, match="report is unavailable"):
        check_results(tmp_path / "missing.xml")


def test_exact_byte_boundary_and_additional_executed_cases_are_supported(tmp_path):
    report = tmp_path / "results.xml"
    payload = (
        b'<testsuite tests="3" skipped="0" failures="0" errors="0"><testcase /><testcase /><testcase /></testsuite>'
    )
    report.write_bytes(payload + b" " * (64 * 1024 - len(payload)))
    assert check_results(report) == 3
