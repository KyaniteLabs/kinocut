"""Unit tests for .githooks shift-left guards."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRE_COMMIT = ROOT / ".githooks" / "pre-commit"
PRE_PUSH = ROOT / ".githooks" / "pre-push"


def test_githooks_bash_syntax_is_valid() -> None:
    bash = shutil.which("bash")
    assert bash is not None
    for hook in (PRE_COMMIT, PRE_PUSH):
        res = subprocess.run([bash, "-n", str(hook)], capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"{hook.name}: {res.stderr}"


def test_pre_commit_rejects_local_email_and_disabled_signing() -> None:
    bash = shutil.which("bash")
    assert bash is not None

    bad_email = subprocess.run(
        [bash, str(PRE_COMMIT)],
        cwd=ROOT,
        env={
            **os.environ,
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "user.email",
            "GIT_CONFIG_VALUE_0": "dev@host.local",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_email.returncode == 1
    assert ".local" in bad_email.stderr

    bad_sign = subprocess.run(
        [bash, str(PRE_COMMIT)],
        cwd=ROOT,
        env={
            **os.environ,
            "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "user.email",
            "GIT_CONFIG_VALUE_0": "dev@example.com",
            "GIT_CONFIG_KEY_1": "commit.gpgsign",
            "GIT_CONFIG_VALUE_1": "false",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_sign.returncode == 1
    assert "gpgsign" in bad_sign.stderr

    good = subprocess.run(
        [bash, str(PRE_COMMIT)],
        cwd=ROOT,
        env={
            **os.environ,
            "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "user.email",
            "GIT_CONFIG_VALUE_0": "dev@example.com",
            "GIT_CONFIG_KEY_1": "commit.gpgsign",
            "GIT_CONFIG_VALUE_1": "true",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert good.returncode == 0, good.stderr


def test_zero_extra_core_import_probe_succeeds() -> None:
    code = (
        "import sys\n"
        "for mod in ('numpy', 'PIL', 'yaml'):\n"
        "    sys.modules[mod] = None\n"
        "import kinocut, kinocut_sound\n"
        "assert kinocut.__name__ == 'kinocut' and kinocut_sound.__name__ == 'kinocut_sound'\n"
    )
    res = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr


def test_pre_push_includes_github_scripts_lint_and_contract_tests() -> None:
    text = PRE_PUSH.read_text(encoding="utf-8")
    assert ".github/scripts/" in text
    assert "tests/test_check_built_artifacts.py" in text
    assert "tests/test_distribution_packaging.py" in text
    assert "tests/test_sound_ci_coverage.py" in text
    assert "tests/test_mcpb_staged_artifact.py" in text
    assert "tests/test_docs_drift.py" in text
    assert "process_timing" in text
    assert "KINOCUT_DATA_DIR" in text
